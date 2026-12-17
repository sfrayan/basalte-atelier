"""Salons de l'Atelier Basalte : le serveur Discord de la Ruche, plus la parole directe à chaque agent.

- Miroir Discord (lecture) : les salons écrits du serveur, les fils du forum « projets » et le chat des salons
  vocaux (la Salle y écrit chaque réplique) sont relus avec le bot de Nestor. Le jeton reste ici, jamais
  envoyé au navigateur.
- Parole directe (écriture) : un message tapé dans l'Atelier part au bon agent par le serveur API de Hermes
  (/p/<profil>/v1/runs, 127.0.0.1 seulement) ; sa réponse arrive en direct, outils compris. On peut l'arrêter
  ou lui glisser une précision pendant qu'il travaille. Rien n'est posté sur Discord au nom du fondateur.
"""
from __future__ import annotations

import base64
import json
import os
import socket
import ssl
import struct
import re
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DISCORD = "https://discord.com/api/v10"
SCHEMA = """
CREATE TABLE IF NOT EXISTS salons (
  id TEXT PRIMARY KEY, nom TEXT NOT NULL, type TEXT NOT NULL, categorie TEXT, position INTEGER DEFAULT 0,
  parent TEXT, discord_id TEXT, profil TEXT, sujet TEXT, maj REAL, actif INTEGER DEFAULT 1);
CREATE TABLE IF NOT EXISTS salon_msgs (
  id INTEGER PRIMARY KEY AUTOINCREMENT, salon TEXT NOT NULL, source TEXT NOT NULL, ext_id TEXT UNIQUE,
  auteur TEXT, auteur_nom TEXT, texte TEXT NOT NULL DEFAULT '', ts REAL NOT NULL, etat TEXT DEFAULT 'fini',
  run_id TEXT, profil TEXT, details TEXT, maj REAL);
CREATE INDEX IF NOT EXISTS salon_msgs_salon ON salon_msgs(salon, ts);
"""
EVITER = {"general", "General"}     # salons d'origine de Discord, vides


class WebSocket:
    """Client websocket minimal (RFC 6455) sur TLS, pour la passerelle Discord. Bibliothèque standard seulement."""

    def __init__(self, hote: str, chemin: str):
        brut = socket.create_connection((hote, 443), timeout=30)
        self.s = ssl.create_default_context().wrap_socket(brut, server_hostname=hote)
        cle = base64.b64encode(os.urandom(16)).decode()
        self.s.sendall((f"GET {chemin} HTTP/1.1\r\nHost: {hote}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Key: {cle}\r\nSec-WebSocket-Version: 13\r\nUser-Agent: atelier-basalte\r\n\r\n").encode())
        rep = b""
        while b"\r\n\r\n" not in rep:
            bout = self.s.recv(4096)
            if not bout:
                raise ConnectionError("pas de réponse")
            rep += bout
        tete, self.tampon = rep.split(b"\r\n\r\n", 1)
        if b" 101" not in tete.split(b"\r\n")[0]:
            raise ConnectionError(tete.split(b"\r\n")[0].decode(errors="replace"))
        self.s.settimeout(180)
        self.verrou = threading.Lock()

    def _lire(self, n: int) -> bytes:
        while len(self.tampon) < n:
            bout = self.s.recv(65536)
            if not bout:
                raise ConnectionError("connexion fermée")
            self.tampon += bout
        d, self.tampon = self.tampon[:n], self.tampon[n:]
        return d

    def envoyer(self, donnees, op: int = 1) -> None:
        data = donnees.encode() if isinstance(donnees, str) else donnees
        n, masque = len(data), os.urandom(4)
        tete = bytes([0x80 | op])
        if n < 126:
            tete += bytes([0x80 | n])
        elif n < 65536:
            tete += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            tete += bytes([0x80 | 127]) + struct.pack(">Q", n)
        corps = bytes(b ^ masque[i % 4] for i, b in enumerate(data))
        with self.verrou:
            self.s.sendall(tete + masque + corps)

    def recevoir(self) -> str:
        morceaux = b""
        while True:
            b0, b1 = self._lire(2)
            op, n = b0 & 0x0F, b1 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._lire(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._lire(8))[0]
            if b1 & 0x80:
                m = self._lire(4)
                d = bytes(x ^ m[i % 4] for i, x in enumerate(self._lire(n)))
            else:
                d = self._lire(n)
            if op == 9:
                self.envoyer(d, 10)
                continue
            if op == 10:
                continue
            if op == 8:
                code = struct.unpack(">H", d[:2])[0] if len(d) >= 2 else 0
                raise ConnectionError(f"fermée par Discord (code {code})")
            morceaux += d
            if b0 & 0x80:
                return morceaux.decode("utf-8")

    def fermer(self) -> None:
        try:
            self.s.close()
        except OSError:
            pass


def norm(t: str) -> str:
    t = unicodedata.normalize("NFKD", t or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", t)


def lire_env(chemin: Path) -> dict:
    env = {}
    try:
        for ligne in chemin.read_text(encoding="utf-8").splitlines():
            if "=" in ligne and not ligne.lstrip().startswith("#"):
                k, v = ligne.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return env


def ts_discord(snowflake: str) -> float:
    return ((int(snowflake) >> 22) + 1420070400000) / 1000


class Salons:
    def __init__(self, atelier):
        self.a = atelier
        self.base = atelier.base
        self.base.cnx.executescript(SCHEMA)
        self.env_chemin = Path(atelier.conf["hermes"]) / ".env"
        self.erreur_discord = None
        self.erreur_api = None
        self.utilisateurs: dict[str, str] = {}      # id Discord -> nom lisible
        self.runs: dict[str, dict] = {}             # run en cours -> infos
        self.verrou = threading.Lock()
        self.guilde = None
        self.en_direct = False          # passerelle Discord connectée (les messages arrivent poussés)
        self.rattraper = True
        self.dernier_rattrapage = 0.0
        self.relister = False
        self._salons_dm()

    # ------------------------------------------------------------------ outils
    def profil_par_nom(self, nom: str) -> str | None:
        n = norm(nom)
        for ag in self._agents():
            if n and n in (norm(ag.get("nom")), norm(ag.get("pseudo")), norm(ag.get("profil"))):
                return ag["profil"]
        return None

    def _agents(self) -> list[dict]:
        return list(self.a.hermes.equipe["agents"])

    def signaler(self, salon: str, mid: int | None, quoi: str = "message") -> None:
        self.a.ajouter_evenement(ts=time.time(), type_="salon", source_cle=f"salon:{salon}:{mid}:{quoi}:{time.time()}",
                                 resume=f"{quoi} dans {salon}", details={"salon": salon, "msg": mid, "quoi": quoi})
        with self.a.signal:
            self.a.signal.notify_all()

    def _salons_dm(self) -> None:
        for i, ag in enumerate(self._agents()):
            self.base.ecrire("INSERT INTO salons(id,nom,type,categorie,position,profil) VALUES(?,?,?,?,?,?) "
                             "ON CONFLICT(id) DO UPDATE SET nom=excluded.nom, position=excluded.position",
                             (f"dm:{ag['profil']}", ag.get("nom") or ag["profil"], "dm", "Messages directs", i, ag["profil"]))

    # ------------------------------------------------------------------ Discord (lecture)
    def _get(self, chemin: str, jeton: str):
        req = urllib.request.Request(DISCORD + chemin, headers={"Authorization": "Bot " + jeton,
                                                                 "User-Agent": "DiscordBot (atelier-basalte, 1)"})
        for _ in range(3):
            try:
                with urllib.request.urlopen(req, timeout=15) as r:
                    return json.load(r)
            except urllib.error.HTTPError as err:
                if err.code == 429:
                    attente = float(json.loads(err.read() or b"{}").get("retry_after", 2))
                    time.sleep(min(attente, 30))
                    continue
                raise
        raise RuntimeError("Discord limite les demandes")

    def _lister(self, jeton: str) -> None:
        guildes = self._get("/users/@me/guilds", jeton)
        if not guildes:
            raise RuntimeError("le bot de Nestor n'est sur aucun serveur")
        g = guildes[0]
        self.guilde = {"id": g["id"], "nom": g["name"]}
        canaux = self._get(f"/guilds/{g['id']}/channels", jeton)
        cats = {c["id"]: c["name"] for c in canaux if c["type"] == 4}
        vus = set()
        for c in canaux:
            if c["type"] not in (0, 2, 5, 15) or c["name"] in EVITER and cats.get(c.get("parent_id")) in ("Text Channels", "Voice Channels"):
                continue
            typ = {0: "texte", 5: "texte", 2: "vocal", 15: "forum"}[c["type"]]
            sid = f"d:{c['id']}"
            vus.add(sid)
            self.base.ecrire("INSERT INTO salons(id,nom,type,categorie,position,discord_id,sujet,actif) VALUES(?,?,?,?,?,?,?,1) "
                             "ON CONFLICT(id) DO UPDATE SET nom=excluded.nom, type=excluded.type, categorie=excluded.categorie, "
                             "position=excluded.position, sujet=excluded.sujet, actif=1",
                             (sid, c["name"], typ, cats.get(c.get("parent_id"), ""), c.get("position", 0), c["id"], c.get("topic")))
        for t in self._get(f"/guilds/{g['id']}/threads/active", jeton).get("threads", []):
            sid = f"d:{t['id']}"
            vus.add(sid)
            parent = f"d:{t.get('parent_id')}"
            self.base.ecrire("INSERT INTO salons(id,nom,type,categorie,position,discord_id,parent,actif) VALUES(?,?,?,?,?,?,?,1) "
                             "ON CONFLICT(id) DO UPDATE SET nom=excluded.nom, parent=excluded.parent, actif=1",
                             (sid, t["name"], "fil", "", 0, t["id"], parent))
        for s in self.base.lire("SELECT id FROM salons WHERE id LIKE 'd:%' AND actif=1"):
            if s["id"] not in vus:
                self.base.ecrire("UPDATE salons SET actif=0 WHERE id=?", (s["id"],))
        # le salon propre à chaque agent (equipe.json « salon ») : on y parle à cet agent par défaut
        for ag in self._agents():
            if ag.get("salon"):
                self.base.ecrire("UPDATE salons SET profil=? WHERE id LIKE 'd:%' AND type='texte' AND nom=? "
                                 "AND (categorie LIKE '%RUCHE%' OR categorie LIKE '%ATELIER%' OR categorie LIKE '%SYST%')",
                                 (ag["profil"], ag["salon"]))
        self.a.pousser("salons", [s["id"] for s in self.base.lire("SELECT id FROM salons WHERE actif=1 ORDER BY id")])

    def _auteur(self, m: dict, fondateurs: set[str]) -> tuple[str, str]:
        u = m.get("author") or {}
        nom = u.get("global_name") or u.get("username") or "?"
        self.utilisateurs[u.get("id", "")] = nom
        if u.get("bot"):      # les bots des agents sont aussi dans DISCORD_ALLOWED_USERS : on les reconnaît d abord
            p = self.profil_par_nom(u.get("username", "")) or self.profil_par_nom(nom)
            return (p, nom) if p else ("autre", nom)
        if u.get("id") in fondateurs:
            return "fondateur", nom
        return "autre", nom

    def _texte(self, m: dict) -> str:
        t = m.get("content") or ""
        for u in m.get("mentions") or []:
            nom = u.get("global_name") or u.get("username")
            t = t.replace(f"<@{u['id']}>", "@" + nom).replace(f"<@!{u['id']}>", "@" + nom)
        t = re.sub(r"<#(\d+)>", lambda x: "#" + ((self.base.un("SELECT nom FROM salons WHERE discord_id=?", (x.group(1),)) or {}).get("nom") or "salon"), t)
        t = t.replace("@everyone", "@tous").replace("@here", "@ici")
        for e in m.get("embeds") or []:
            morceaux = [e.get("title"), e.get("description")] + [f"**{f.get('name')}** {f.get('value')}" for f in e.get("fields") or []]
            t += ("\n\n" if t else "") + "\n".join(x for x in morceaux if x)
        return t.strip()

    def _relire(self, salon: dict, jeton: str, fondateurs: set[str]) -> int:
        dernier = self.base.un("SELECT ext_id FROM salon_msgs WHERE salon=? AND source='discord' ORDER BY CAST(substr(ext_id,3) AS INTEGER) DESC LIMIT 1",
                               (salon["id"],))
        q = f"?limit=100&after={dernier['ext_id'][2:]}" if dernier else "?limit=60"
        msgs = self._get(f"/channels/{salon['discord_id']}/messages{q}", jeton)
        n = 0
        for m in sorted(msgs, key=lambda m: int(m["id"])):
            n += self._enregistrer(salon["id"], m, fondateurs, signal=bool(dernier))   # pas de signal au premier remplissage
        return n

    def _enregistrer(self, sid: str, m: dict, fondateurs: set[str], signal: bool = True, modif: bool = False) -> int:
        """Range un message Discord (nouveau, ou modifié : Hermes réécrit ses messages pendant qu'il répond)."""
        texte = self._texte(m)
        pieces = [{"nom": p.get("filename"), "taille": p.get("size")} for p in m.get("attachments") or []]
        if modif:
            ligne = self.base.un("SELECT id, texte FROM salon_msgs WHERE ext_id=?", ("d:" + m["id"],))
            if ligne and texte and texte != ligne["texte"]:
                self.base.ecrire("UPDATE salon_msgs SET texte=?, maj=? WHERE id=?", (texte, time.time(), ligne["id"]))
                self.signaler(sid, ligne["id"], "suite")
                return 0
            if ligne or not m.get("author"):
                return 0
        if not texte and not pieces:
            return 0
        auteur, nom = self._auteur(m, fondateurs)
        ref = (m.get("message_reference") or {}).get("message_id")
        try:
            mid = self.base.ecrire("INSERT INTO salon_msgs(salon,source,ext_id,auteur,auteur_nom,texte,ts,profil,details,maj) "
                                   "VALUES(?,?,?,?,?,?,?,?,?,?)",
                                   (sid, "discord", "d:" + m["id"], auteur, nom, texte, ts_discord(m["id"]),
                                    auteur if auteur not in ("fondateur", "autre") else None,
                                    json.dumps({"pieces": pieces, "reponse_a": ref and "d:" + ref}, ensure_ascii=False), time.time()))
        except Exception:
            return 0      # déjà enregistré
        self.base.ecrire("UPDATE salons SET maj=? WHERE id=?", (time.time(), sid))
        if signal:
            self.signaler(sid, mid)
        return 1

    def boucle_discord(self) -> None:
        dernier_listage = 0.0
        while True:
            env = lire_env(self.env_chemin)
            jeton = env.get("DISCORD_BOT_TOKEN")
            fondateurs = {x.strip() for x in env.get("DISCORD_ALLOWED_USERS", "").split(",") if x.strip()}
            if not jeton:
                self.erreur_discord = "pas de bot Discord configuré dans Hermes"
                time.sleep(60)
                continue
            try:
                if time.time() - dernier_listage > 300 or self.relister:
                    self.relister = False
                    self._lister(jeton)
                    dernier_listage = time.time()
                if self.en_direct and not self.rattraper and time.time() - self.dernier_rattrapage < 600:
                    time.sleep(1)       # la passerelle Discord pousse chaque message : rien à relire
                    continue
                self.rattraper = False
                self.dernier_rattrapage = time.time()
                # les salons actifs récemment sont relus plus souvent
                salons = self.base.lire("SELECT * FROM salons WHERE id LIKE 'd:%' AND actif=1 AND type!='forum' "
                                        "ORDER BY COALESCE(maj,0) DESC")
                for i, s in enumerate(salons):
                    if i > 6 and int(time.time()) % 3 and not self.en_direct:     # les salons calmes : un passage sur trois
                        continue
                    self._relire(s, jeton, fondateurs)
                    time.sleep(0.35)
                self.erreur_discord = None
            except Exception as err:
                self.erreur_discord = f"{type(err).__name__}: {err}"[:300]
                time.sleep(20)
            time.sleep(2)

    # ------------------------------------------------------------------ parole directe (Hermes API)
    def api_hermes(self) -> tuple[str, str]:
        env = lire_env(self.env_chemin)
        cle = env.get("API_SERVER_KEY", "")
        port = env.get("API_SERVER_PORT", "8642")
        return f"http://127.0.0.1:{port}", cle

    def disponible(self) -> bool:
        base, cle = self.api_hermes()
        try:
            with urllib.request.urlopen(urllib.request.Request(base + "/v1/health", headers={"Authorization": "Bearer " + cle}), timeout=3) as r:
                ok = r.status == 200
            self.erreur_api = None if ok else "le serveur API de Hermes ne répond pas"
            return ok
        except Exception:
            self.erreur_api = "le serveur API de Hermes n'est pas encore allumé (parole directe indisponible)"
            return False

    def destinataire(self, salon: dict, texte: str) -> str:
        """@Nom dans le message > agent du salon > Mentor (bras droit) dans les salons généraux."""
        for m in re.finditer(r"@([\wÀ-ÿ'-]+)", texte):
            p = self.profil_par_nom(m.group(1))
            if p:
                return p
        if salon.get("profil"):
            return salon["profil"]
        return "default" if "réunion" in (salon.get("nom") or "") or "projet" in (salon.get("nom") or "") else "mentor"

    def envoyer(self, sid: str, texte: str, par: str) -> dict:
        texte = (texte or "").strip()
        if not texte:
            raise ValueError("message vide")
        salon = self.base.un("SELECT * FROM salons WHERE id=?", (sid,))
        if not salon:
            raise LookupError("salon inconnu")
        if salon["type"] == "vocal":
            raise ValueError("la Salle se rejoint sur Discord ; ici on lit ce qui s'y dit")
        if not self.disponible():
            raise RuntimeError(self.erreur_api)
        profil = self.destinataire(salon, texte)
        t = time.time()
        mid_f = self.base.ecrire("INSERT INTO salon_msgs(salon,source,auteur,auteur_nom,texte,ts,details,maj) VALUES(?,?,?,?,?,?,?,?)",
                                 (sid, "atelier", "fondateur", "Fondateur", texte, t, json.dumps({"vers": profil, "appareil": par}), t))
        mid = self.base.ecrire("INSERT INTO salon_msgs(salon,source,auteur,auteur_nom,texte,ts,etat,profil,details,maj) "
                               "VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (sid, "atelier", profil, self.a.hermes.agent(profil)["nom"], "", t + 0.001, "en_cours", profil,
                                json.dumps({"outils": [], "reponse_a": mid_f}), t))
        self.signaler(sid, mid_f)
        cadre = (f"[Message du fondateur (Fondateur) depuis l'Atelier Basalte, salon "
                 f"{'privé avec toi' if salon['type'] == 'dm' else '#' + salon['nom']}. Réponds-lui directement, "
                 f"en français, comme dans une discussion.]\n\n{texte}")
        threading.Thread(target=self._executer, args=(sid, mid, profil, cadre), daemon=True).start()
        return {"message": mid_f, "reponse": mid, "agent": profil}

    def _maj(self, mid: int, **champs) -> None:
        sets = ", ".join(f"{k}=?" for k in champs)
        self.base.ecrire(f"UPDATE salon_msgs SET {sets}, maj=? WHERE id=?", (*champs.values(), time.time(), mid))

    def _executer(self, sid: str, mid: int, profil: str, texte: str) -> None:
        base, cle = self.api_hermes()
        prefixe = "" if profil == "default" else f"/p/{profil}"
        entetes = {"Authorization": "Bearer " + cle, "Content-Type": "application/json",
                   "X-Hermes-Session-Key": f"atelier-basalte:{sid}:{profil}"}
        details = {"outils": [], "reponse_a": None}
        try:
            req = urllib.request.Request(base + prefixe + "/v1/runs", data=json.dumps({"input": texte}).encode(),
                                         headers=entetes, method="POST")
            with urllib.request.urlopen(req, timeout=30) as r:
                run = json.load(r)
            run_id = run.get("run_id") or run.get("id")
            self.runs[run_id] = {"profil": profil, "msg": mid, "salon": sid, "debut": time.time()}
            self._maj(mid, run_id=run_id)
            self.signaler(sid, mid, "debut")
            texte_rep, derniere = "", 0.0
            req = urllib.request.Request(base + prefixe + f"/v1/runs/{run_id}/events", headers=entetes)
            with urllib.request.urlopen(req, timeout=1800) as flux:
                evenement, donnees = "", []
                for brut in flux:
                    ligne = brut.decode("utf-8", "replace").rstrip("\r\n")
                    if ligne.startswith("event:"):
                        evenement = ligne[6:].strip()
                    elif ligne.startswith("data:"):
                        donnees.append(ligne[5:].lstrip())
                    elif ligne == "" and donnees:
                        try:
                            d = json.loads("\n".join(donnees))
                        except ValueError:
                            d = {"texte": "\n".join(donnees)}
                        donnees = []
                        nom = d.get("event") or d.get("type") or evenement
                        fin, texte_rep = self._traiter(nom, d, details, texte_rep)
                        if time.time() - derniere > 0.6 or fin:
                            self._maj(mid, texte=texte_rep, details=json.dumps(details, ensure_ascii=False),
                                      etat="fini" if fin == "ok" else ("erreur" if fin else "en_cours"))
                            self.signaler(sid, mid, "suite")
                            derniere = time.time()
                        if fin:
                            break
            if not texte_rep:
                texte_rep = self._resultat(base, prefixe, run_id, entetes) or "(pas de réponse écrite)"
            ligne = self.base.un("SELECT etat FROM salon_msgs WHERE id=?", (mid,))
            self._maj(mid, texte=texte_rep, details=json.dumps(details, ensure_ascii=False),
                      etat="fini" if ligne and ligne["etat"] == "en_cours" else ligne["etat"])
        except Exception as err:
            self._maj(mid, etat="erreur", texte=f"Pas de réponse : {type(err).__name__} {str(err)[:300]}")
        finally:
            for k in [k for k, v in self.runs.items() if v["msg"] == mid]:
                self.runs.pop(k, None)
            self.signaler(sid, mid, "fin")

    @staticmethod
    def _traiter(nom: str, d: dict, details: dict, texte: str) -> tuple[str | None, str]:
        """Un événement du run : texte qui s'écrit, outil qui démarre ou finit, fin du run."""
        nom = (nom or "").lower()
        if "delta" in nom or nom in ("message", "assistant.message", "output_text"):
            morceau = d.get("delta") or d.get("text") or d.get("content") or ""
            if isinstance(morceau, dict):
                morceau = morceau.get("text") or morceau.get("content") or ""
            if "delta" in nom:
                texte += str(morceau)
            elif morceau:
                texte = str(morceau)
        elif nom.startswith("tool."):
            outil = d.get("tool") or d.get("name") or d.get("tool_name") or "outil"
            appel = d.get("tool_call_id") or d.get("call_id")
            if nom.endswith("started"):
                details["outils"].append({"outil": outil, "apercu": str(d.get("preview") or "")[:300],
                                          "appel": appel, "debut": time.time(), "etat": "en_cours"})
            else:
                for o in reversed(details["outils"]):
                    if (appel and o.get("appel") == appel) or (not appel and o["outil"] == outil and o["etat"] == "en_cours"):
                        o.update(etat="erreur" if d.get("is_error") else "ok", fin=time.time())
                        break
        elif nom in ("reasoning.delta", "thinking.delta"):
            details["reflexion"] = (details.get("reflexion", "") + str(d.get("delta", "")))[-4000:]
        elif nom in ("approval.request",):
            details["validation"] = d
        if nom in ("run.completed", "run.succeeded", "done", "response.completed"):
            final = d.get("output") or d.get("final_response") or d.get("result")
            if isinstance(final, str) and final.strip():
                texte = final
            return "ok", texte
        if nom in ("run.failed", "run.error", "error", "run.interrupted", "run.cancelled", "run.stopped"):
            details["fin"] = nom
            return "erreur", texte or f"(arrêté : {nom})"
        return None, texte

    def _resultat(self, base: str, prefixe: str, run_id: str, entetes: dict) -> str:
        try:
            with urllib.request.urlopen(urllib.request.Request(base + prefixe + f"/v1/runs/{run_id}", headers=entetes), timeout=10) as r:
                d = json.load(r)
            return d.get("output") or d.get("final_response") or ""
        except Exception:
            return ""

    def controle(self, mid: int, action: str, texte: str = "") -> str:
        m = self.base.un("SELECT * FROM salon_msgs WHERE id=?", (mid,))
        if not m or not m["run_id"] or m["etat"] != "en_cours":
            raise ValueError("cet agent ne travaille plus sur ce message")
        base, cle = self.api_hermes()
        prefixe = "" if m["profil"] == "default" else f"/p/{m['profil']}"
        corps = {"input": texte} if action == "steer" else {}
        if action == "steer" and not texte.strip():
            raise ValueError("précision vide")
        req = urllib.request.Request(base + prefixe + f"/v1/runs/{m['run_id']}/{'steer' if action == 'steer' else 'stop'}",
                                     data=json.dumps(corps).encode(), method="POST",
                                     headers={"Authorization": "Bearer " + cle, "Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=15):
            pass
        if action == "steer":
            t = time.time()
            self.base.ecrire("INSERT INTO salon_msgs(salon,source,auteur,auteur_nom,texte,ts,details,maj) VALUES(?,?,?,?,?,?,?,?)",
                             (m["salon"], "atelier", "fondateur", "Fondateur", texte, t, json.dumps({"precision_pour": mid}), t))
            self.signaler(m["salon"], mid, "precision")
            return "précision transmise"
        return "arrêt demandé"

    # ------------------------------------------------------------------ lecture pour la page
    def liste(self) -> dict:
        salons = self.base.lire("SELECT s.*, (SELECT max(ts) FROM salon_msgs m WHERE m.salon=s.id) AS dernier, "
                                "(SELECT count(*) FROM salon_msgs m WHERE m.salon=s.id) AS nb FROM salons s "
                                "WHERE actif=1 ORDER BY categorie, position")
        return {"salons": salons, "serveur": self.guilde, "discord": self.erreur_discord or ("en direct" if self.en_direct else "relu toutes les quelques secondes"),
                "parole_directe": self.disponible() and "ok" or self.erreur_api,
                "en_cours": [dict(v, run=k) for k, v in self.runs.items()]}

    def messages(self, sid: str, avant: float | None = None, limite: int = 120) -> list[dict]:
        sql = "SELECT * FROM salon_msgs WHERE salon=?" + (" AND ts<?" if avant else "") + " ORDER BY ts DESC LIMIT ?"
        args = (sid, avant, limite) if avant else (sid, limite)
        return self.base.lire(sql, args)[::-1]

    def api(self, handler, morceaux: list[str], q: dict, post: bool):
        # /api/salons ; /api/salons/<id> ; /api/salons/<id>/envoyer ; /api/salons/msg/<mid>/<stop|steer>
        if len(morceaux) == 2 and not post:
            return handler.json(200, self.liste())
        if len(morceaux) == 5 and morceaux[2] == "msg" and post:
            d = handler.corps()
            return handler.json(200, {"message": self.controle(int(morceaux[3]), morceaux[4], d.get("texte", ""))})
        sid = urllib.parse.unquote(morceaux[2])
        if len(morceaux) == 3 and not post:
            s = self.base.un("SELECT * FROM salons WHERE id=?", (sid,))
            if not s:
                raise LookupError("salon inconnu")
            return handler.json(200, {"salon": s, "messages": self.messages(sid, float(q["avant"]) if q.get("avant") else None)})
        if len(morceaux) == 4 and morceaux[3] == "envoyer" and post:
            d = handler.corps()
            par = (handler.appareil() or {}).get("nom") or handler.client_address[0]
            return handler.json(200, self.envoyer(sid, d.get("texte", ""), par))
        raise LookupError("adresse inconnue")

    def boucle_passerelle(self) -> None:
        """Connexion en direct à Discord : chaque message arrive dès qu'il est écrit, sans relire les salons."""
        pause = 5
        while True:
            env = lire_env(self.env_chemin)
            jeton = env.get("DISCORD_BOT_TOKEN")
            if not jeton or not self.guilde:
                time.sleep(10)
                continue
            fondateurs = {x.strip() for x in env.get("DISCORD_ALLOWED_USERS", "").split(",") if x.strip()}
            ws, vivant = None, [True]
            try:
                ws = WebSocket("gateway.discord.gg", "/?v=10&encoding=json")
                bonjour = json.loads(ws.recevoir())
                intervalle = bonjour["d"]["heartbeat_interval"] / 1000
                seq = [None]

                def battre():
                    time.sleep(intervalle * 0.5)
                    while vivant[0]:
                        try:
                            ws.envoyer(json.dumps({"op": 1, "d": seq[0]}))
                        except Exception:
                            return
                        time.sleep(intervalle)
                threading.Thread(target=battre, daemon=True, name="discord-coeur").start()
                # intents : GUILDS (1) + GUILD_MESSAGES (512) + MESSAGE_CONTENT (32768) ; aucune présence envoyée
                ws.envoyer(json.dumps({"op": 2, "d": {"token": jeton, "intents": 33281,
                                                      "properties": {"os": "windows", "browser": "atelier-basalte",
                                                                     "device": "atelier-basalte"}}}))
                while True:
                    p = json.loads(ws.recevoir())
                    if p.get("s") is not None:
                        seq[0] = p["s"]
                    op = p.get("op")
                    if op == 1:
                        ws.envoyer(json.dumps({"op": 1, "d": seq[0]}))
                    elif op in (7, 9):
                        raise ConnectionError("Discord demande une reconnexion")
                    elif op == 0:
                        if p["t"] == "READY":
                            self.en_direct, self.rattraper, pause = True, True, 5
                        else:
                            self._evenement(p["t"], p.get("d") or {}, fondateurs)
            except Exception as err:
                print("passerelle Discord :", type(err).__name__, err, flush=True)
            finally:
                vivant[0] = False
                self.en_direct = False
                if ws:
                    ws.fermer()
            time.sleep(pause)
            pause = min(pause * 2, 300)

    def _evenement(self, t: str, d: dict, fondateurs: set[str]) -> None:
        if self.guilde and d.get("guild_id") not in (None, self.guilde["id"]):
            return
        if t in ("MESSAGE_CREATE", "MESSAGE_UPDATE"):
            sid = "d:" + d.get("channel_id", "")
            if not self.base.un("SELECT 1 AS x FROM salons WHERE id=?", (sid,)):
                self.relister = self.rattraper = True       # nouveau fil ou salon : on relit la liste
                return
            self._enregistrer(sid, d, fondateurs, modif=(t == "MESSAGE_UPDATE"))
        elif t in ("CHANNEL_CREATE", "CHANNEL_UPDATE", "CHANNEL_DELETE", "THREAD_CREATE", "THREAD_UPDATE", "THREAD_DELETE"):
            self.relister = True

    def demarrer(self) -> None:
        threading.Thread(target=self.boucle_discord, daemon=True, name="discord").start()
        threading.Thread(target=self.boucle_passerelle, daemon=True, name="discord-direct").start()
