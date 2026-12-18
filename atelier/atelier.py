"""Atelier Basalte : le poste de travail multi-agents, au-dessus de Hermes.

Ce programme n'invente rien : il lit ce que Hermes enregistre déjà
(le kanban : cartes, essais, événements, commentaires ; et les conversations
de chaque profil : messages, appels d'outils, résultats), le range par mission
et le diffuse en direct à la page. Les boutons passent par les vraies commandes
`hermes kanban ...`.

Il tourne à part du contrôleur du cluster (port 11600 au lieu de 11500) :
le redémarrer ne coupe jamais le relais d'IA dont Hermes dépend.

    python atelier.py            lance la page (http://<PC-NVIDIA>:11600/)
    python atelier.py etat       affiche ce que l'Atelier voit, une fois

Stdlib seulement (Python 3.11+). Données : atelier.db dans ce dossier.
"""
from __future__ import annotations

import hashlib
import hmac
import http.server
import ipaddress
import json
import os
import re
import secrets
import socketserver
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from salons import Salons  # noqa: E402

DOSSIER = Path(__file__).resolve().parent
FICHIER_REGLAGES = Path(os.environ.get("ATELIER_REGLAGES") or DOSSIER / "atelier.json")
CREATE_NO_WINDOW = 0x08000000

DEFAUTS = {
    "ecoute": {"hote": "0.0.0.0", "port": 11600},
    "hermes": r"%LOCALAPPDATA%\hermes",
    "hermes_exe": r"%LOCALAPPDATA%\hermes\bin\hermes.exe",
    "equipe": r"%USERPROFILE%\kit-lab\equipe.json",
    "portraits": r"%USERPROFILE%\kit-lab\da\portraits",
    "cluster": "http://127.0.0.1:11500",
    "reglages_cluster": r"%USERPROFILE%\kit-cluster\cluster.json",
    "liens": [],
    "duree_appareil_jours": 30,
    "duree_max_carte": "2h",
    "jours_relus_au_demarrage": 3,
}

# Statuts Hermes -> mots de la page
POURQUOI_ECHEC = {
    "crashed": "essai interrompu (le programme de l'agent s'est arrêté)",
    "gave_up": "abandon après plusieurs essais ratés",
    "timed_out": "essai arrêté : trop long",
    "worker_lost": "essai perdu (Hermes ne voyait plus l'agent)",
    "spawn_failed": "l'agent n'a pas pu démarrer",
    "rate_limited": "essai repoussé : le modèle était saturé",
    "respawn_guarded": "relance retenue par Hermes (trop d'échecs de suite)",
    "block_loop_detected": "carte mise de côté par Hermes : bloquée plusieurs fois de suite (son tri va la reprendre)",
}
FIN_ECHEC = {"crashed", "gave_up", "timed_out", "worker_lost", "spawn_failed"}
OUTILS_RECHERCHE = {"web_search", "web_extract", "browser_navigate", "browser_exec", "browser_snapshot",
                    "session_search", "search_files"}
CLES_SENSIBLES = re.compile(r"(token|secret|password|passwd|mot_de_passe|api[_-]?key|authorization|cookie|pin)", re.I)
RE_TACHE = re.compile(r"# Kanban task (t_[0-9a-f]+)")
PREFIXE_MISSION = "odm-"


def lire_json(chemin: Path, defaut):
    try:
        return json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return defaut


def reglages() -> dict:
    conf = dict(DEFAUTS)
    conf.update(lire_json(FICHIER_REGLAGES, {}))
    for cle in ("hermes", "hermes_exe", "equipe", "portraits", "reglages_cluster"):
        conf[cle] = os.path.expandvars(conf[cle])
    return conf


def maintenant() -> float:
    return time.time()


def tronquer(texte, n: int) -> str:
    texte = "" if texte is None else str(texte)
    return texte if len(texte) <= n else texte[:n] + f"… [{len(texte) - n} caractères de plus]"


def masquer(valeur, profondeur: int = 0):
    """Arguments d'outils sans secrets : clés sensibles masquées, longues chaînes coupées."""
    if profondeur > 4:
        return "…"
    if isinstance(valeur, dict):
        return {k: ("•••" if CLES_SENSIBLES.search(str(k)) else masquer(v, profondeur + 1)) for k, v in valeur.items()}
    if isinstance(valeur, list):
        return [masquer(v, profondeur + 1) for v in valeur[:30]]
    if isinstance(valeur, str):
        return tronquer(valeur, 1500)
    return valeur


def verifier_pin(pin: str, stocke: str | None) -> bool:
    """Même code que la page du cluster (empreinte PBKDF2 dans cluster.json)."""
    if not stocke or not pin or "$" not in stocke:
        return False
    sel, _ = stocke.split("$", 1)
    h = hashlib.pbkdf2_hmac("sha256", pin.encode(), bytes.fromhex(sel), 200_000).hex()
    return hmac.compare_digest(f"{sel}${h}", stocke)


# ======================================================================== base de l'Atelier

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
  id TEXT PRIMARY KEY, titre TEXT NOT NULL, projet TEXT, cree REAL NOT NULL, maj REAL NOT NULL);
CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT, conv_id TEXT NOT NULL, role TEXT NOT NULL, agent TEXT,
  texte TEXT NOT NULL, ts REAL NOT NULL, mission_id TEXT, tache_id TEXT, source_cle TEXT UNIQUE);
CREATE INDEX IF NOT EXISTS messages_conv ON messages(conv_id, id);
CREATE TABLE IF NOT EXISTS missions (
  id TEXT PRIMARY KEY, conv_id TEXT NOT NULL, racine TEXT, titre TEXT NOT NULL, etat TEXT NOT NULL,
  cree REAL NOT NULL, maj REAL NOT NULL, fin REAL, pause INTEGER NOT NULL DEFAULT 0, derniere_carte TEXT);
CREATE TABLE IF NOT EXISTS evenements (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, mission_id TEXT, conv_id TEXT,
  agent TEXT, agent_parent TEXT, tache_id TEXT, run_id INTEGER, session_id TEXT,
  type TEXT NOT NULL, statut TEXT, resume TEXT, details TEXT, machine TEXT, source_cle TEXT UNIQUE);
CREATE INDEX IF NOT EXISTS ev_mission ON evenements(mission_id, id);
CREATE INDEX IF NOT EXISTS ev_tache ON evenements(tache_id, id);
CREATE INDEX IF NOT EXISTS ev_agent ON evenements(agent, id);
CREATE TABLE IF NOT EXISTS notifications (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, type TEXT NOT NULL, titre TEXT NOT NULL,
  texte TEXT, mission_id TEXT, conv_id TEXT, tache_id TEXT, lue INTEGER NOT NULL DEFAULT 0, source_cle TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS validations (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, mission_id TEXT, conv_id TEXT, tache_id TEXT,
  agent TEXT, titre TEXT NOT NULL, contenu TEXT NOT NULL, destinataires TEXT, empreinte TEXT NOT NULL,
  etat TEXT NOT NULL, decide_ts REAL, decide_par TEXT, note TEXT, source_cle TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS appareils (
  jeton_hash TEXT PRIMARY KEY, nom TEXT, ip TEXT, cree REAL NOT NULL, vu REAL, expire REAL NOT NULL);
CREATE TABLE IF NOT EXISTS curseurs (cle TEXT PRIMARY KEY, valeur REAL NOT NULL);
"""


class Base:
    def __init__(self, chemin: Path):
        self.chemin = chemin
        self.verrou = threading.RLock()
        self.cnx = sqlite3.connect(str(chemin), check_same_thread=False, isolation_level=None)
        self.cnx.row_factory = sqlite3.Row
        self.cnx.execute("PRAGMA journal_mode=WAL")
        self.cnx.execute("PRAGMA synchronous=NORMAL")
        self.cnx.executescript(SCHEMA)

    def lire(self, sql: str, args=()) -> list[dict]:
        with self.verrou:
            return [dict(r) for r in self.cnx.execute(sql, args).fetchall()]

    def un(self, sql: str, args=()) -> dict | None:
        r = self.lire(sql, args)
        return r[0] if r else None

    def ecrire(self, sql: str, args=()) -> int:
        with self.verrou:
            cur = self.cnx.execute(sql, args)
            return cur.lastrowid

    def curseur(self, cle: str, defaut: float | None = None) -> float | None:
        r = self.un("SELECT valeur FROM curseurs WHERE cle=?", (cle,))
        return r["valeur"] if r else defaut

    def poser_curseur(self, cle: str, valeur: float) -> None:
        self.ecrire("INSERT INTO curseurs(cle, valeur) VALUES(?,?) ON CONFLICT(cle) DO UPDATE SET valeur=excluded.valeur",
                    (cle, valeur))


# ======================================================================== lecture de Hermes

def ouvrir_lecture(chemin: Path) -> sqlite3.Connection | None:
    if not chemin.exists():
        return None
    c = sqlite3.connect(f"file:{chemin.as_posix()}?mode=ro", uri=True, timeout=5, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


class Hermes:
    """Lecture seule des bases de Hermes ; écritures seulement par la commande `hermes`."""

    def __init__(self, conf: dict):
        self.conf = conf
        self.racine = Path(conf["hermes"])
        self.equipe = self._lire_equipe()
        self.profils = [a["profil"] for a in self.equipe["agents"]]
        self._sessions_taches: dict[tuple, str | None] = {}

    def _lire_equipe(self) -> dict:
        e = lire_json(Path(self.conf["equipe"]), {})
        agents = e.get("agents") or [{"profil": "default", "nom": "Nestor", "titre": "Chef de projet"}]
        return {"agents": [{"profil": a["profil"], "nom": a.get("nom", a["profil"]), "titre": a.get("titre", ""),
                            "groupe": a.get("groupe", ""), "accent": a.get("accent", "#8b9bb4"),
                            "casquettes": a.get("casquettes", []), "pseudo": a.get("pseudo", ""),
                            "salon": a.get("salon", "")} for a in agents]}

    def agent(self, profil: str | None) -> dict:
        for a in self.equipe["agents"]:
            if a["profil"] == profil:
                return a
        return {"profil": profil, "nom": profil or "?", "titre": "", "accent": "#8b9bb4"}

    def base_profil(self, profil: str) -> Path:
        return self.racine / "state.db" if profil == "default" else self.racine / "profiles" / profil / "state.db"

    def kanban(self) -> sqlite3.Connection | None:
        return ouvrir_lecture(self.racine / "kanban.db")

    def etat(self, profil: str) -> sqlite3.Connection | None:
        return ouvrir_lecture(self.base_profil(profil))

    def tache_de_session(self, profil: str, cnx: sqlite3.Connection, session_id: str) -> str | None:
        cle = (profil, session_id)
        if cle not in self._sessions_taches:
            r = cnx.execute("SELECT content FROM messages WHERE session_id=? AND role='user' ORDER BY id LIMIT 1",
                            (session_id,)).fetchone()
            m = RE_TACHE.search(r["content"] or "") if r else None
            if r is None:
                return None          # pas encore de message : on réessaiera
            self._sessions_taches[cle] = m.group(1) if m else None
        return self._sessions_taches[cle]

    # -- commandes (les seules écritures)
    def commande(self, *args: str, entree: str | None = None, delai: int = 90) -> tuple[bool, str]:
        env = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1", NO_COLOR="1")
        try:
            r = subprocess.run([self.conf["hermes_exe"], "kanban", *args], input=entree, capture_output=True,
                               text=True, encoding="utf-8", errors="replace", timeout=delai, env=env,
                               creationflags=CREATE_NO_WINDOW if os.name == "nt" else 0)
        except (OSError, subprocess.TimeoutExpired) as err:
            return False, f"{type(err).__name__}: {err}"
        sortie = (r.stdout or "") + (("\n" + r.stderr) if r.returncode and r.stderr else "")
        return r.returncode == 0, sortie.strip()


# ======================================================================== le collecteur

class Dictee:
    """Ta voix en texte, sur PC-NVIDIA : un processus dictee.py (Whisper de la Salle) chargé à la première dictée,
    arrêté après 10 minutes sans dictée pour rendre la mémoire."""
    PYTHON = Path(r"C:\Users\AI\salle\venv\Scripts\python.exe")

    def __init__(self):
        self.proc = None
        self.verrou = threading.Lock()
        self.derniere = 0.0
        threading.Thread(target=self._veiller, daemon=True, name="dictee").start()

    def _demarrer(self):
        if not self.PYTHON.exists():
            raise RuntimeError("le Python de la Salle est introuvable, la dictée ne peut pas démarrer")
        self.proc = subprocess.Popen([str(self.PYTHON), str(DOSSIER / "dictee.py")], stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if json.loads(self.proc.stdout.readline() or "{}").get("pret") is not True:
            self.proc = None
            raise RuntimeError("Whisper n'a pas pu se charger")

    def transcrire(self, audio: bytes) -> str:
        with self.verrou:
            if not self.proc or self.proc.poll() is not None:
                self._demarrer()
            fd, chemin = tempfile.mkstemp(suffix=".webm", prefix="dictee-")
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(audio)
                self.proc.stdin.write(json.dumps({"fichier": chemin}) + "\n")
                self.proc.stdin.flush()
                rep = json.loads(self.proc.stdout.readline() or '{"erreur": "la dictée s\'est arrêtée"}')
            finally:
                os.unlink(chemin)
            self.derniere = time.time()
            if "erreur" in rep:
                raise RuntimeError("dictée impossible : " + rep["erreur"])
            return rep["texte"]

    def _veiller(self):
        while True:
            time.sleep(60)
            with self.verrou:
                if self.proc and self.proc.poll() is None and time.time() - self.derniere > 600:
                    self.proc.terminate()
                    self.proc = None


class Atelier:
    def __init__(self, conf: dict):
        self.conf = conf
        self.base = Base(DOSSIER / "atelier.db")
        self.hermes = Hermes(conf)
        self.signal = threading.Condition()
        self.direct: dict[str, object] = {}      # état poussé tel quel aux pages (équipe, machines, salons)
        self.direct_ver: dict[str, int] = {}
        self.dernier_id = 0
        self.taches: dict[str, dict] = {}          # cartes du kanban (instantané)
        self.liens: list[tuple[str, str]] = []      # parent -> enfant
        self.createur: dict[str, str] = {}          # carte -> carte qui l'a créée (délégation réelle)
        self.runs: dict[str, list[dict]] = {}       # carte -> essais
        self.commentaires: dict[str, list[dict]] = {}
        self.sessions: dict[str, list[dict]] = {}   # carte -> sessions (profil, id, debut, fin)
        self.activite: dict[str, dict] = {}         # profil -> dernière activité hors kanban
        self.cluster: dict = {}
        self.machine_actuelle = "?"
        self.erreur_collecte = None
        self.vu_a = 0.0
        r = self.base.un("SELECT max(id) AS m FROM evenements")
        self.dernier_id = (r or {}).get("m") or 0
        self.salons = Salons(self)
        self.dictee = Dictee()

    # ------------------------------------------------------------ boucles
    def demarrer(self) -> None:
        threading.Thread(target=self._boucle, daemon=True, name="collecte").start()
        threading.Thread(target=self._boucle_cluster, daemon=True, name="cluster").start()
        self.salons.demarrer()

    def pousser(self, nom: str, donnees) -> None:
        """Envoie un état aux pages ouvertes s'il a changé (sans rien écrire en base)."""
        if self.direct.get(nom) == donnees:
            return
        self.direct[nom] = donnees
        self.direct_ver[nom] = self.direct_ver.get(nom, 0) + 1
        with self.signal:
            self.signal.notify_all()

    def _boucle(self) -> None:
        while True:
            try:
                self.collecter()
                self.pousser("equipe", self.statut_agents())
                self.erreur_collecte = None
            except Exception as err:  # on continue toujours
                self.erreur_collecte = f"{type(err).__name__}: {err}"
                print("collecte :", self.erreur_collecte, flush=True)
                traceback.print_exc()
            self.vu_a = maintenant()
            time.sleep(1)

    def _boucle_cluster(self) -> None:
        while True:
            try:
                with urllib.request.urlopen(self.conf["cluster"] + "/cluster/etat", timeout=4) as r:
                    self.cluster = json.loads(r.read())
                self.machine_actuelle = self.decrire_machine(self.cluster)
            except Exception as err:
                self.cluster = {"erreur": f"contrôleur du cluster injoignable ({type(err).__name__})"}
                self.machine_actuelle = "inconnu (contrôleur injoignable)"
            srv = {k: {"en_ligne": s.get("en_ligne"), "nom": s.get("nom"), "charge_gpu": (s.get("machine") or {}).get("charge_gpu")}
                   for k, s in (self.cluster.get("serveurs") or {}).items()}
            self.pousser("machines", {"serveurs": srv, "machine": self.machine_actuelle})
            time.sleep(2)

    @staticmethod
    def decrire_machine(c: dict) -> str:
        fz = c.get("fusion") or {}
        srv = c.get("serveurs") or {}
        nv, amd = srv.get("nvidia", {}), srv.get("amd", {})
        if fz.get("etat") == "active":
            return "Fusion des 2 cartes · qwen4 55B · llama.cpp RPC (PC-AMD + PC-NVIDIA)"
        if fz.get("etat") in ("demarrage", "arret"):
            return f"Bascule de la fusion en cours ({fz.get('etat')}) · PC-NVIDIA"
        if nv.get("en_ligne"):
            extra = " · débordement possible sur PC-AMD (qwen3.5 9B)" if c.get("mode") == "prete" and amd.get("en_ligne") else ""
            return "PC-NVIDIA seul · qwen4 · Ollama" + extra
        if amd.get("en_ligne"):
            return "Secours : PC-AMD · qwen3.5 9B · Ollama (PC-NVIDIA ne répond pas)"
        return "Aucune IA en ligne"

    # ------------------------------------------------------------ collecte
    def collecter(self) -> None:
        nouveaux = 0
        k = self.hermes.kanban()
        if k is None:
            raise RuntimeError("kanban.db introuvable : Hermes est-il installé ici ?")
        try:
            self._lire_cartes(k)
            nouveaux += self._lire_evenements_kanban(k)
        finally:
            k.close()
        for profil in self.hermes.profils:
            c = self.hermes.etat(profil)
            if c is None:
                continue
            try:
                nouveaux += self._lire_messages(profil, c)
                self._lire_activite(profil, c)
            finally:
                c.close()
        self._suivre_missions()
        if nouveaux:
            with self.signal:
                self.signal.notify_all()

    def _lire_cartes(self, k: sqlite3.Connection) -> None:
        taches = {}
        for r in k.execute("SELECT id,title,body,assignee,status,priority,created_by,created_at,started_at,completed_at,"
                           "tenant,current_run_id,block_kind,last_failure_error,consecutive_failures,result "
                           "FROM tasks"):
            taches[r["id"]] = dict(r)
        self.taches = taches
        self.liens = [(r["parent_id"], r["child_id"]) for r in k.execute("SELECT parent_id, child_id FROM task_links")]
        runs: dict[str, list] = {}
        for r in k.execute("SELECT id,task_id,profile,status,started_at,ended_at,outcome,summary,error,worker_pid "
                           "FROM task_runs ORDER BY id"):
            runs.setdefault(r["task_id"], []).append(dict(r))
        self.runs = runs
        com: dict[str, list] = {}
        for r in k.execute("SELECT id,task_id,author,body,created_at FROM task_comments ORDER BY id"):
            com.setdefault(r["task_id"], []).append(dict(r))
        self.commentaires = com
        if not self.createur:
            for r in k.execute("SELECT task_id, payload FROM task_events WHERE kind='created'"):
                p = _json(r["payload"])
                if p.get("creator_task_id"):
                    self.createur[r["task_id"]] = p["creator_task_id"]

    def mission_de(self, tache_id: str | None) -> str | None:
        t = self.taches.get(tache_id or "")
        if t and (t.get("tenant") or "").startswith(PREFIXE_MISSION):
            return t["tenant"]
        return None

    def run_de(self, tache_id: str | None, ts: float) -> int | None:
        for r in reversed(self.runs.get(tache_id or "", [])):
            if r["started_at"] <= ts + 2 and (r["ended_at"] is None or ts <= r["ended_at"] + 5):
                return r["id"]
        return None

    def ajouter_evenement(self, *, ts: float, type_: str, source_cle: str, tache_id: str | None = None,
                          agent: str | None = None, run_id=None, session_id=None, statut=None, resume="",
                          details=None, mission_id=None, machine=None) -> bool:
        mission_id = mission_id or self.mission_de(tache_id)
        conv = None
        if mission_id:
            m = self.base.un("SELECT conv_id FROM missions WHERE id=?", (mission_id,))
            conv = m and m["conv_id"]
        parent = self.createur.get(tache_id or "")
        agent_parent = self.taches.get(parent, {}).get("assignee") if parent else None
        try:
            i = self.base.ecrire(
                "INSERT INTO evenements(ts,mission_id,conv_id,agent,agent_parent,tache_id,run_id,session_id,type,statut,"
                "resume,details,machine,source_cle) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (ts, mission_id, conv, agent, agent_parent, tache_id, run_id, session_id, type_, statut,
                 tronquer(resume, 600), json.dumps(details or {}, ensure_ascii=False),
                 machine or (self.machine_actuelle if ts > maintenant() - 120 else None), source_cle))
        except sqlite3.IntegrityError:
            return False
        self.dernier_id = max(self.dernier_id, i)
        return True

    def _lire_evenements_kanban(self, k: sqlite3.Connection) -> int:
        dep = self.base.curseur("kanban_ev")
        if dep is None:
            debut = maintenant() - self.conf["jours_relus_au_demarrage"] * 86400
            r = k.execute("SELECT min(id) AS m FROM task_events WHERE created_at >= ?", (debut,)).fetchone()
            dep = (r["m"] or 10**12) - 1
            if r["m"] is None:
                dep = (k.execute("SELECT max(id) AS m FROM task_events").fetchone()["m"] or 0)
        n = 0
        dernier = dep
        for e in k.execute("SELECT id,task_id,run_id,kind,payload,created_at FROM task_events WHERE id>? ORDER BY id LIMIT 800",
                           (dep,)):
            dernier = e["id"]
            if self._traduire_evenement(dict(e)):
                n += 1
        if dernier != dep:
            self.base.poser_curseur("kanban_ev", dernier)
        return n

    def _traduire_evenement(self, e: dict) -> bool:
        kind, tid, p = e["kind"], e["task_id"], _json(e["payload"])
        t = self.taches.get(tid, {})
        agent = t.get("assignee")
        nom = lambda prof: self.hermes.agent(prof)["nom"]
        titre = t.get("title", tid)
        commun = dict(ts=float(e["created_at"]), source_cle=f"ke:{e['id']}", tache_id=tid, agent=agent,
                      run_id=e["run_id"])
        if kind in ("heartbeat", "claimed", "owner_admitted", "worker_bound", "tip_scratch_workspace",
                    "terminal_worker_reaped", "worker_result"):
            return False
        if kind == "created":
            createur = p.get("creator_task_id")
            if createur:
                self.createur[tid] = createur
                de = self.taches.get(createur, {}).get("assignee")
                return self.ajouter_evenement(**commun, type_="delegation", statut=p.get("status"),
                                              resume=f"{nom(de)} confie « {titre} » à {nom(agent)}",
                                              details={"de": de, "a": agent, "carte_parente": createur,
                                                       "parents": p.get("parents", []), "corps": tronquer(t.get("body"), 4000)})
            return self.ajouter_evenement(**commun, type_="carte_creee", statut=p.get("status"),
                                          resume=f"Carte créée pour {nom(agent)} : « {titre} »",
                                          details={"par": t.get("created_by"), "parents": p.get("parents", []),
                                                   "corps": tronquer(t.get("body"), 4000)})
        if kind == "spawned":
            return self.ajouter_evenement(**commun, type_="demarrage", statut="running",
                                          resume=f"{nom(agent)} commence « {titre} »", details={"pid": p.get("pid")})
        if kind == "completed":
            return self.ajouter_evenement(**commun, type_="terminee", statut="done",
                                          resume=f"{nom(agent)} a terminé « {titre} »",
                                          details={"resultat": tronquer(p.get("summary") or t.get("result"), 12000)})
        if kind == "blocked":
            return self.ajouter_evenement(**commun, type_="bloquee", statut="blocked",
                                          resume=f"{nom(agent)} est bloqué : {tronquer(p.get('reason'), 200)}",
                                          details={"raison": p.get("reason"), "genre": p.get("kind")})
        if kind in ("unblocked", "promoted"):
            return self.ajouter_evenement(**commun, type_="reprise", statut="ready",
                                          resume=f"« {titre} » repart", details=p)
        if kind == "dependency_wait":
            par = self.taches.get(p.get("parent"), {})
            return self.ajouter_evenement(**commun, type_="attente", statut="todo",
                                          resume=f"{nom(agent)} attend « {par.get('title', p.get('parent'))} »", details=p)
        if kind == "linked":
            return self.ajouter_evenement(**commun, type_="dependance",
                                          resume=f"Dépendance : {p.get('parent')} → {p.get('child')}", details=p)
        if kind in FIN_ECHEC or kind in ("crashed", "rate_limited", "block_loop_detected", "respawn_guarded"):
            raison = p.get("error") or p.get("reason") or p.get("attempt_note") or kind
            pourquoi = POURQUOI_ECHEC.get(kind, kind)
            return self.ajouter_evenement(**commun, type_="echec", statut=kind,
                                          resume=f"{nom(agent)} : {pourquoi}",
                                          details={"raison": tronquer(raison, 3000), "suite": p.get("retry_status")})
        if kind == "commented":
            proches = [c for c in self.commentaires.get(tid) or [] if c["created_at"] <= e["created_at"] + 1
                       and (not p.get("author") or c["author"] == p.get("author"))]
            dernier = proches[-1] if proches else {}
            auteur = p.get("author") or dernier.get("author")
            if re.match(r"\s*(BLOCKED|UNBLOCK\w*|Unblock\w*)\b", dernier.get("body") or ""):
                return 0   # note automatique de Hermes : l'événement bloquée / reprise le dit déjà
            commun["agent"] = auteur if auteur in self.hermes.profils else (auteur or agent)
            return self.ajouter_evenement(**commun, type_="commentaire",
                                          resume=f"Commentaire de {nom(auteur) if auteur in self.hermes.profils else auteur}",
                                          details={"auteur": auteur, "texte": tronquer(dernier.get("body"), 6000)})
        if kind == "archived":
            return self.ajouter_evenement(**commun, type_="archivee", statut="archived", resume=f"« {titre} » archivée")
        if kind == "specified":
            return self.ajouter_evenement(**commun, type_="controle",
                                          resume=f"Le tri de Hermes a réécrit la carte « {titre} » et l'a confiée à {nom(agent)}",
                                          details=p)
        if kind == "reclaimed":
            return self.ajouter_evenement(**commun, type_="controle", resume=f"Essai de {nom(agent)} arrêté et remis en file",
                                          details=p)
        return self.ajouter_evenement(**commun, type_="systeme", resume=f"{kind} · {titre}", details=p)

    def _lire_messages(self, profil: str, c: sqlite3.Connection) -> int:
        cle = f"msg:{profil}"
        dep = self.base.curseur(cle)
        if dep is None:
            debut = maintenant() - self.conf["jours_relus_au_demarrage"] * 86400
            r = c.execute("SELECT min(id) AS m FROM messages WHERE timestamp >= ?", (debut,)).fetchone()
            dep = (r["m"] - 1) if r["m"] else (c.execute("SELECT max(id) AS m FROM messages").fetchone()["m"] or 0)
        n = 0
        dernier = dep
        lignes = c.execute(
            "SELECT m.id,m.session_id,m.role,m.content,m.tool_calls,m.tool_name,m.tool_call_id,m.timestamp,"
            "m.reasoning,m.reasoning_content,s.source FROM messages m JOIN sessions s ON s.id=m.session_id "
            "WHERE m.id>? ORDER BY m.id LIMIT 600", (dep,)).fetchall()
        for m in lignes:
            if m["source"] != "kanban":
                dernier = m["id"]
                continue
            tid = self.hermes.tache_de_session(profil, c, m["session_id"])
            if tid is None and (profil, m["session_id"]) not in self.hermes._sessions_taches:
                break            # session sans premier message lisible : on reprendra au prochain tour
            dernier = m["id"]
            n += self._traduire_message(profil, tid, dict(m))
        if dernier != dep:
            self.base.poser_curseur(cle, dernier)
        return n

    def _traduire_message(self, profil: str, tid: str | None, m: dict) -> int:
        ts = float(m["timestamp"])
        commun = dict(tache_id=tid, agent=profil, session_id=m["session_id"], run_id=self.run_de(tid, ts))
        base_cle = f"m:{profil}:{m['id']}"
        n = 0
        role = m["role"]
        if role == "user":
            texte = m["content"] or ""
            premier = bool(RE_TACHE.search(texte))
            n += self.ajouter_evenement(ts=ts, source_cle=base_cle, type_="consigne_initiale" if premier else "consigne",
                                        resume="Consigne de départ reçue" if premier else "Nouvelle consigne reçue en cours de travail",
                                        details={"texte": tronquer(texte, 6000)}, **commun)
        elif role == "assistant":
            raison = m["reasoning"] or m["reasoning_content"]
            if raison:
                n += self.ajouter_evenement(ts=ts, source_cle=base_cle + ":r", type_="reflexion",
                                            resume="Réflexion brute du modèle (texte fourni par le modèle)",
                                            details={"texte": tronquer(raison, 4000)}, **commun)
            if (m["content"] or "").strip():
                n += self.ajouter_evenement(ts=ts, source_cle=base_cle + ":c", type_="message",
                                            resume=tronquer(m["content"].strip().splitlines()[0], 240),
                                            details={"texte": tronquer(m["content"], 12000)}, **commun)
            for i, appel in enumerate(_json(m["tool_calls"], [])):
                f = appel.get("function", {})
                nom_outil = f.get("name", "?")
                args = _json(f.get("arguments"), f.get("arguments"))
                n += self.ajouter_evenement(ts=ts, source_cle=f"{base_cle}:t{i}", type_="outil", statut="en_cours",
                                            resume=f"{self.hermes.agent(profil)['nom']} utilise {nom_outil}",
                                            details={"outil": nom_outil, "appel": appel.get("call_id") or appel.get("id"),
                                                     "arguments": masquer(args)}, **commun)
        elif role == "tool":
            contenu = m["content"] or ""
            erreur = bool(re.match(r'\s*(\{"error"|error|erreur|traceback)', contenu, re.I)) or '"success": false' in contenu
            n += self.ajouter_evenement(ts=ts, source_cle=base_cle, type_="resultat", statut="erreur" if erreur else "ok",
                                        resume=f"Résultat de {m['tool_name'] or 'outil'}" + (" (erreur)" if erreur else ""),
                                        details={"outil": m["tool_name"], "appel": m["tool_call_id"],
                                                 "texte": tronquer(contenu, 5000), "taille": len(contenu)}, **commun)
        return n

    def _lire_activite(self, profil: str, c: sqlite3.Connection) -> None:
        """Ce que fait l'agent hors des cartes (Discord, tâches planifiées) : la dernière session vivante."""
        r = c.execute("SELECT id,source,title,last_activity_at,last_activity_description,ended_at,model "
                      "FROM sessions ORDER BY coalesce(last_activity_at, started_at) DESC LIMIT 1").fetchone()
        self.activite[profil] = dict(r) if r else {}
        # sessions de cartes, pour savoir quel fil ouvrir
        for s in c.execute("SELECT id,started_at,ended_at,end_reason,message_count,tool_call_count,model,"
                           "last_activity_at,last_activity_description FROM sessions WHERE source='kanban' "
                           "AND started_at > ?", (maintenant() - 30 * 86400,)):
            tid = self.hermes.tache_de_session(profil, c, s["id"])
            if not tid:
                continue
            lst = self.sessions.setdefault(tid, [])
            d = dict(s, profil=profil)
            for i, x in enumerate(lst):
                if x["id"] == s["id"]:
                    lst[i] = d
                    break
            else:
                lst.append(d)
                lst.sort(key=lambda x: x["started_at"])

    # ------------------------------------------------------------ missions
    def cartes_mission(self, mid: str, archivees: bool = False) -> list[dict]:
        return sorted((t for t in self.taches.values() if t.get("tenant") == mid
                       and (archivees or t["status"] != "archived")), key=lambda t: t["created_at"])

    def _suivre_missions(self) -> None:
        for m in self.base.lire("SELECT * FROM missions WHERE etat NOT IN ('terminee','annulee') OR maj > ?",
                                (maintenant() - 600,)):
            # un événement lu avant que la mission soit enregistrée n'a pas encore sa conversation
            self.base.ecrire("UPDATE evenements SET conv_id=? WHERE mission_id=? AND conv_id IS NULL", (m["conv_id"], m["id"]))
            cartes = self.cartes_mission(m["id"])
            toutes = self.cartes_mission(m["id"], archivees=True)
            if not toutes:
                continue
            statuts = [t["status"] for t in cartes]
            if m["etat"] == "annulee":
                continue
            if not cartes:
                etat = "annulee"
            elif m["pause"]:
                etat = "pause"
            elif any(s in ("running", "ready", "todo", "review", "scheduled") for s in statuts):
                etat = "attente" if any(s == "blocked" for s in statuts) else "en_cours"
            elif any(s in ("blocked", "triage") for s in statuts):
                etat = "attente"
            else:
                etat = "terminee"
            if any((self.runs.get(t["id"]) or [{}])[-1].get("outcome") == "gave_up" or t["status"] == "triage"
                   for t in cartes) and etat != "terminee":
                etat = "erreur"
            self._annoncer_resultats(m, cartes)
            if etat != m["etat"]:
                fin = maintenant() if etat in ("terminee", "annulee") else None
                self.base.ecrire("UPDATE missions SET etat=?, maj=?, fin=? WHERE id=?", (etat, maintenant(), fin, m["id"]))
                self.ajouter_evenement(ts=maintenant(), type_="mission", statut=etat, mission_id=m["id"],
                                       source_cle=f"mi:{m['id']}:{etat}:{int(maintenant())}",
                                       resume=f"Mission « {m['titre']} » : {MOTS_ETAT.get(etat, etat)}")
                if etat in ("terminee", "erreur", "attente"):
                    self.notifier(type_=etat, mission=m, cle=f"etat:{m['id']}:{etat}:{len(statuts)}",
                                  titre={"terminee": "Mission terminée", "erreur": "Mission en erreur",
                                         "attente": "Un agent attend ta réponse"}[etat], texte=m["titre"])
                self.base.ecrire("UPDATE conversations SET maj=? WHERE id=?", (maintenant(), m["conv_id"]))

    def _perimer_validations(self, m: dict) -> None:
        """Une demande en attente n'est plus valable si la carte n'attend plus, ou attend autre chose."""
        for v in self.base.lire("SELECT * FROM validations WHERE mission_id=? AND etat='attente'", (m["id"],)):
            t = self.taches.get(v["tache_id"]) or {}
            raison = ""
            for e in self.base.lire("SELECT details FROM evenements WHERE tache_id=? AND type='bloquee' "
                                    "ORDER BY id DESC LIMIT 1", (v["tache_id"],)):
                raison = _json(e["details"]).get("raison") or ""
            if t.get("status") != "blocked" or raison != v["contenu"]:
                self.base.ecrire("UPDATE validations SET etat='perimee', note=? WHERE id=?",
                                 ("la carte a changé depuis (contenu ou état) : à redemander", v["id"]))

    def _annoncer_resultats(self, m: dict, cartes: list[dict]) -> None:
        """Les vrais résultats et les vraies questions des agents remontent dans la conversation principale."""
        self._perimer_validations(m)
        for t in cartes:
            runs = self.runs.get(t["id"]) or []
            dernier = runs[-1] if runs else {}
            if t["status"] == "done" and dernier.get("summary"):
                role = "nestor" if t["assignee"] == "default" else "agent"
                self.message(m["conv_id"], role, dernier["summary"], agent=t["assignee"], mission=m["id"],
                             tache=t["id"], cle=f"res:{t['id']}:{dernier['id']}")
            if t["status"] == "triage" and dernier:
                # Hermes a mis la carte de côté (trop de blocages ou d'échecs) : c'est à la personne de trancher
                raison = dernier.get("summary") or dernier.get("error") or ""
                self.message(m["conv_id"], "question",
                             "Hermes a mis cette carte de côté (bloquée plusieurs fois de suite). D'habitude son tri "
                             "la réécrit et la relance seul dans la minute ; regarde son fil, ou annule-la si tu n'en veux plus." + (f"\nDernière demande de l'agent : {raison}" if raison else ""),
                             agent=t["assignee"], mission=m["id"], tache=t["id"], cle=f"triage:{t['id']}:{dernier.get('id')}")
            if t["status"] == "blocked":
                raison = ""
                for e in reversed(self.base.lire("SELECT details FROM evenements WHERE tache_id=? AND type='bloquee' "
                                                 "ORDER BY id DESC LIMIT 1", (t["id"],))):
                    raison = _json(e["details"]).get("raison") or ""
                if raison.startswith("Pause demandée par le fondateur"):
                    continue   # c'est notre propre pause, pas une question de l'agent
                cle = f"bloq:{t['id']}:{dernier.get('id')}:{hashlib.sha1(raison.encode()).hexdigest()[:8]}"
                self.message(m["conv_id"], "question", raison or "Carte bloquée sans raison écrite.",
                             agent=t["assignee"], mission=m["id"], tache=t["id"], cle=cle)
                if re.match(r"\s*(validation|approbation|à valider|a valider)", raison, re.I):
                    self.creer_validation(m, t, raison, cle)

    def creer_validation(self, m: dict, t: dict, contenu: str, cle: str) -> None:
        dest = ""
        md = re.search(r"(destinataires?|à|pour)\s*:\s*(.+)", contenu, re.I)
        if md:
            dest = md.group(2).strip()[:300]
        empreinte = hashlib.sha256((contenu + "\n--\n" + dest).encode()).hexdigest()
        # Une ancienne demande pour la même carte, au contenu différent, n'est plus valable.
        self.base.ecrire("UPDATE validations SET etat='perimee', note='contenu modifié depuis' "
                         "WHERE tache_id=? AND etat='attente' AND empreinte<>?", (t["id"], empreinte))
        try:
            self.base.ecrire("INSERT INTO validations(ts,mission_id,conv_id,tache_id,agent,titre,contenu,destinataires,"
                             "empreinte,etat,source_cle) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                             (maintenant(), m["id"], m["conv_id"], t["id"], t["assignee"], t["title"], contenu, dest,
                              empreinte, "attente", "val:" + cle))
            self.notifier(type_="validation", mission=m, cle="val:" + cle, titre="Validation demandée",
                          texte=f"{self.hermes.agent(t['assignee'])['nom']} : {t['title']}", tache=t["id"])
        except sqlite3.IntegrityError:
            pass

    def message(self, conv: str, role: str, texte: str, agent=None, mission=None, tache=None, cle=None) -> None:
        try:
            self.base.ecrire("INSERT INTO messages(conv_id,role,agent,texte,ts,mission_id,tache_id,source_cle) "
                             "VALUES(?,?,?,?,?,?,?,?)", (conv, role, agent, texte, maintenant(), mission, tache, cle))
            self.base.ecrire("UPDATE conversations SET maj=? WHERE id=?", (maintenant(), conv))
            self.ajouter_evenement(ts=maintenant(), type_="fil_principal", mission_id=mission, agent=agent,
                                   tache_id=tache, source_cle=f"fp:{cle or secrets.token_hex(6)}",
                                   resume=f"Nouveau message dans la conversation ({role})")
        except sqlite3.IntegrityError:
            pass

    def notifier(self, *, type_: str, titre: str, texte: str = "", mission: dict | None = None, cle: str,
                 tache: str | None = None) -> None:
        try:
            self.base.ecrire("INSERT INTO notifications(ts,type,titre,texte,mission_id,conv_id,tache_id,source_cle) "
                             "VALUES(?,?,?,?,?,?,?,?)", (maintenant(), type_, titre, texte, mission and mission["id"],
                                                         mission and mission["conv_id"], tache, cle))
            self.ajouter_evenement(ts=maintenant(), type_="notification", mission_id=mission and mission["id"],
                                   source_cle="no:" + cle, resume=f"{titre} : {texte}")
        except sqlite3.IntegrityError:
            pass

    # ------------------------------------------------------------ statut des agents (déduit des données réelles)
    def statut_agents(self) -> list[dict]:
        res = []
        maint = maintenant()
        for a in self.hermes.equipe["agents"]:
            p = a["profil"]
            cartes = [t for t in self.taches.values() if t.get("assignee") == p and t["status"] != "archived"]
            en_cours = [t for t in cartes if t["status"] == "running"]
            statut, detail, carte = "libre", "", None
            if en_cours:
                carte = en_cours[0]
                statut, detail = self._statut_carte(p, carte)
            elif any(t["status"] == "blocked" for t in cartes):
                carte = next(t for t in cartes if t["status"] == "blocked")
                statut, detail = "bloque", "attend une réponse ou une validation"
            elif any(t["status"] == "ready" for t in cartes):
                carte = next(t for t in cartes if t["status"] == "ready")
                statut, detail = "en_file", "carte prête : le répartiteur de Hermes va la lancer"
            elif any(t["status"] == "todo" for t in cartes):
                carte = next(t for t in cartes if t["status"] == "todo")
                parents = [x for x, y in self.liens if y == carte["id"] and self.taches.get(x, {}).get("status") != "done"]
                statut = "attend"
                detail = "attend que " + ", ".join(f"« {self.taches.get(x, {}).get('title', x)} »" for x in parents) + " soit fini" \
                    if parents else "en attente"
            else:
                act = self.activite.get(p) or {}
                if act.get("last_activity_at") and maint - act["last_activity_at"] < 180 and not act.get("ended_at"):
                    statut = "discute" if act.get("source") == "discord" else "travaille"
                    detail = {"discord": "répond sur Discord", "cron": "tâche planifiée",
                              "kanban": "finit une carte"}.get(act.get("source"), act.get("source") or "")
                    if act.get("title"):
                        detail += f" · {tronquer(act['title'], 80)}"
            faites = sum(1 for t in cartes if t["status"] == "done")
            run = (self.runs.get(carte["id"]) or [{}])[-1] if carte else {}
            sess = (self.sessions.get(carte["id"]) or [{}])[-1] if carte else {}
            outils = self._outils_recents(p, carte["id"]) if carte else []
            res.append(dict(a, statut=statut, detail=detail, carte=carte and _carte_publique(carte),
                            mission=carte and self.mission_de(carte["id"]), debut=run.get("started_at"),
                            modele=sess.get("model") or (self.activite.get(p) or {}).get("model"),
                            machine=self.machine_actuelle if statut not in ("libre",) else None,
                            outils=outils, cartes_faites=faites,
                            erreur=(carte or {}).get("last_failure_error"),
                            role_mission=("coordinateur" if p == "default" else "sous-agent") if carte else None))
        return res

    def _statut_carte(self, profil: str, carte: dict) -> tuple[str, str]:
        e = self.base.un("SELECT type, details, ts FROM evenements WHERE tache_id=? AND agent=? AND type IN "
                         "('outil','resultat','message','reflexion','consigne','consigne_initiale','demarrage') "
                         "ORDER BY id DESC LIMIT 1", (carte["id"], profil))
        sess = (self.sessions.get(carte["id"]) or [{}])[-1]
        desc = sess.get("last_activity_description") or ""
        if not e:
            return "demarre", "le travailleur Hermes démarre"
        d = _json(e["details"])
        if e["type"] == "outil":
            o = d.get("outil", "?")
            if o == "kanban_create":
                return "delegue", "crée une carte pour un collègue"
            if o in OUTILS_RECHERCHE:
                return "cherche", f"outil {o}"
            return "outil", f"outil {o} en cours"
        attente = "attend la réponse du modèle"
        if "waiting" in desc:
            attente += f" ({desc})"
        file = (self.cluster or {}).get("en_attente") or []
        if file:
            attente += f" · {len(file)} demande(s) en file au relais"
        if carte.get("assignee") == "securite" or re.search(r"v[ée]rif|relecture|relire|contr[ôo]le", carte["title"], re.I):
            return "relit", attente
        if e["type"] in ("consigne_initiale", "demarrage"):
            return "planifie" if profil == "default" else "reflechit", attente
        return "reflechit", attente

    def _outils_recents(self, profil: str, tid: str) -> list[str]:
        vus = []
        for r in self.base.lire("SELECT details FROM evenements WHERE tache_id=? AND agent=? AND type='outil' "
                                "ORDER BY id DESC LIMIT 40", (tid, profil)):
            o = _json(r["details"]).get("outil")
            if o and o not in vus:
                vus.append(o)
        return vus[:8]

    # ------------------------------------------------------------ actions (vraies commandes Hermes)
    def lancer_mission(self, texte: str, titre: str | None, projet: str | None, conv_id: str | None = None) -> dict:
        texte = texte.strip()
        if not texte:
            raise ValueError("écris d'abord ta demande")
        mid = PREFIXE_MISSION + secrets.token_hex(4)
        titre = (titre or "").strip() or tronquer(re.sub(r"\s+", " ", texte), 70).split("…")[0]
        corps = CONSIGNE_NESTOR.format(mission=mid, demande=texte)
        ok, sortie = self.hermes.commande(
            "create", "--assignee", "default", "--tenant", mid, "--created-by", "fondateur",
            "--max-runtime", self.conf["duree_max_carte"], "--body-file", "-", "--json",
            f"Mission : {titre}", entree=corps)
        if not ok:
            raise RuntimeError("Hermes a refusé la carte : " + tronquer(sortie, 400))
        racine = _id_carte(sortie)
        nouveau = conv_id is None
        if nouveau:
            conv_id = "c-" + secrets.token_hex(5)
            self.base.ecrire("INSERT INTO conversations(id,titre,projet,cree,maj) VALUES(?,?,?,?,?)",
                             (conv_id, titre, projet, maintenant(), maintenant()))
        self.base.ecrire("INSERT INTO missions(id,conv_id,racine,titre,etat,cree,maj,derniere_carte) VALUES(?,?,?,?,?,?,?,?)",
                         (mid, conv_id, racine, titre, "en_cours", maintenant(), maintenant(), racine))
        self.message(conv_id, "fondateur", texte, mission=mid, tache=racine, cle=f"fo:{mid}")
        self.message(conv_id, "systeme", f"Mission confiée à Nestor (carte {racine}).", mission=mid, tache=racine,
                     cle=f"sy:{mid}")
        self.journal_controle(mid, racine, "Mission lancée", {"carte": racine, "sortie": tronquer(sortie, 500)})
        return {"conversation": conv_id, "mission": mid, "carte": racine}

    def message_fondateur(self, conv_id: str, texte: str) -> dict:
        texte = texte.strip()
        if not texte:
            raise ValueError("message vide")
        m = self.base.un("SELECT * FROM missions WHERE conv_id=? ORDER BY cree DESC LIMIT 1", (conv_id,))
        if not m or m["etat"] == "annulee":
            return self.lancer_mission(texte, None, None, conv_id=conv_id)
        cartes = self.cartes_mission(m["id"])
        ouvertes = [t for t in cartes if t["status"] in ("running", "ready", "todo", "blocked", "review", "scheduled")]
        cle = f"fo:{m['id']}:{secrets.token_hex(4)}"
        if ouvertes:
            # Hermes injecte les nouveaux commentaires dans le travail en cours (inject_new_comments).
            faits = []
            for t in ouvertes:
                ok, sortie = self.hermes.commande("comment", "--author", "fondateur", t["id"],
                                                  "Nouvelle consigne du fondateur : " + texte)
                if ok:
                    faits.append(t["id"])
            self.message(conv_id, "fondateur", texte, mission=m["id"], cle=cle)
            self.message(conv_id, "systeme", f"Consigne transmise à {len(faits)} carte(s) en cours : les agents "
                                             f"la reçoivent à leur prochaine étape.", mission=m["id"], cle=cle + ":s")
            self.journal_controle(m["id"], None, "Nouvelle consigne", {"cartes": faits, "texte": texte})
            return {"mission": m["id"], "cartes": faits}
        # Mission finie : une nouvelle carte pour Nestor, qui reçoit le résultat précédent par la dépendance.
        derniere = max(cartes, key=lambda t: t.get("completed_at") or 0) if cartes else None
        args = ["create", "--assignee", "default", "--tenant", m["id"], "--created-by", "fondateur",
                "--max-runtime", self.conf["duree_max_carte"], "--body-file", "-", "--json"]
        if derniere:
            args += ["--parent", derniere["id"]]
        ok, sortie = self.hermes.commande(*args, f"Suite : {tronquer(texte, 60)}",
                                          entree=CONSIGNE_SUITE.format(mission=m["id"], demande=texte))
        if not ok:
            raise RuntimeError("Hermes a refusé la carte : " + tronquer(sortie, 400))
        carte = _id_carte(sortie)
        self.base.ecrire("UPDATE missions SET etat='en_cours', fin=NULL, maj=?, derniere_carte=? WHERE id=?",
                         (maintenant(), carte, m["id"]))
        self.message(conv_id, "fondateur", texte, mission=m["id"], tache=carte, cle=cle)
        self.message(conv_id, "systeme", f"Suite confiée à Nestor (carte {carte}).", mission=m["id"], tache=carte,
                     cle=cle + ":s")
        self.journal_controle(m["id"], carte, "Suite de mission", {"carte": carte})
        return {"mission": m["id"], "carte": carte}

    def controle_mission(self, mid: str, action: str) -> str:
        m = self.base.un("SELECT * FROM missions WHERE id=?", (mid,))
        if not m:
            raise LookupError("mission inconnue")
        cartes = self.cartes_mission(mid)
        rapport = []
        if action == "pause":
            for t in cartes:
                if t["status"] == "running":
                    rapport.append(self.hermes.commande("reclaim", t["id"], "--reason", "Pause demandée par le fondateur"))
            for t in self.cartes_mission(mid):
                if t["status"] in ("running", "ready", "todo"):
                    rapport.append(self.hermes.commande("block", "--kind", "needs_input", t["id"],
                                                        "Pause demandée par le fondateur depuis l'Atelier"))
            self.base.ecrire("UPDATE missions SET pause=1, etat='pause', maj=? WHERE id=?", (maintenant(), mid))
        elif action == "reprendre":
            bloquees = [t["id"] for t in cartes if t["status"] == "blocked"]
            if bloquees:
                rapport.append(self.hermes.commande("unblock", "--reason", "Reprise demandée par le fondateur", *bloquees))
            self.base.ecrire("UPDATE missions SET pause=0, etat='en_cours', maj=? WHERE id=?", (maintenant(), mid))
        elif action == "annuler":
            for t in cartes:
                if t["status"] == "running":
                    rapport.append(self.hermes.commande("reclaim", t["id"], "--reason", "Mission annulée par le fondateur"))
            ouvertes = [t["id"] for t in cartes if t["status"] != "done"]
            if ouvertes:
                rapport.append(self.hermes.commande("archive", *ouvertes))
            self.base.ecrire("UPDATE missions SET etat='annulee', pause=0, fin=?, maj=? WHERE id=?",
                             (maintenant(), maintenant(), mid))
        else:
            raise ValueError("action inconnue")
        erreurs = [s for ok, s in rapport if not ok]
        self.journal_controle(mid, None, f"Mission : {action}", {"retours": [tronquer(s, 300) for _, s in rapport]})
        self.message(m["conv_id"], "systeme", {"pause": "Mission mise en pause : les essais en cours sont arrêtés, "
                                                         "les cartes attendent ta reprise.",
                                               "reprendre": "Mission reprise : les cartes repartent.",
                                               "annuler": "Mission annulée : les cartes non finies sont archivées."}[action]
                     + (f" ({len(erreurs)} commande(s) refusée(s) par Hermes)" if erreurs else ""),
                     mission=mid, cle=f"ctl:{mid}:{action}:{int(maintenant())}")
        self.collecter()
        return f"{action} : {len(rapport) - len(erreurs)} commande(s) faite(s), {len(erreurs)} refusée(s)" + \
            (" — " + tronquer(erreurs[0], 300) if erreurs else "")

    def controle_carte(self, tid: str, action: str, d: dict) -> str:
        t = self.taches.get(tid)
        if not t:
            raise LookupError("carte inconnue")
        if action == "relancer":
            if t["status"] == "running":
                ok, s = self.hermes.commande("reclaim", tid, "--reason", "Relance demandée par le fondateur")
            elif t["status"] == "blocked":
                ok, s = self.hermes.commande("unblock", "--reason", "Relance demandée par le fondateur", tid)
            elif t["status"] == "triage":
                # Son « tri » (une IA de Hermes) réécrit la carte puis la relance tout seul : une copie ferait doublon.
                raise ValueError("Hermes reprend lui-même cette carte (son tri la réécrit puis la relance). "
                                 "Tu peux attendre, ou l'annuler.")
            elif t["status"] in ("todo",):
                ok, s = self.hermes.commande("promote", tid, "Relance demandée par le fondateur")
            elif t["status"] in ("done", "archived"):
                raise ValueError("carte déjà finie : écris plutôt une suite dans la conversation")
            else:
                ok, s = True, "déjà en file"
        elif action == "reassigner":
            profil = d.get("profil")
            if profil not in self.hermes.profils:
                raise ValueError("agent inconnu")
            ok, s = self.hermes.commande("reassign", "--reclaim", "--reason", "Réassignée par le fondateur", tid, profil)
        elif action == "priorite":
            ok, s = self.hermes.commande("edit", tid, "--priority", str(int(d.get("priorite", 0))))
        elif action in ("repondre", "consigne"):
            texte = (d.get("texte") or "").strip()
            if not texte:
                raise ValueError("message vide")
            ok, s = self.hermes.commande("comment", "--author", "fondateur", tid,
                                         ("Réponse du fondateur : " if action == "repondre" else "Consigne du fondateur : ") + texte)
            if ok and action == "repondre" and t["status"] == "blocked":
                ok, s = self.hermes.commande("unblock", "--reason", "Le fondateur a répondu", tid)
            m = self.mission_de(tid)
            mi = m and self.base.un("SELECT conv_id FROM missions WHERE id=?", (m,))
            if mi:
                self.message(mi["conv_id"], "fondateur", f"→ {self.hermes.agent(t['assignee'])['nom']} : {texte}",
                             mission=m, tache=tid, cle=f"rep:{tid}:{secrets.token_hex(4)}")
        elif action == "annuler":
            if t["status"] == "running":
                self.hermes.commande("reclaim", tid, "--reason", "Carte annulée par le fondateur")
            ok, s = self.hermes.commande("archive", tid)
        else:
            raise ValueError("action inconnue")
        self.journal_controle(self.mission_de(tid), tid, f"Carte : {action}", {"ok": ok, "retour": tronquer(s, 400), **d})
        self.collecter()
        if not ok:
            raise RuntimeError("Hermes a refusé : " + tronquer(s, 400))
        return tronquer(s, 300) or "fait"

    def decider_validation(self, vid: int, decision: str, note: str, par: str) -> str:
        v = self.base.un("SELECT * FROM validations WHERE id=?", (vid,))
        if not v:
            raise LookupError("validation inconnue")
        if v["etat"] != "attente":
            raise ValueError(f"déjà traitée ({v['etat']})")
        t = self.taches.get(v["tache_id"]) or {}
        # Le contenu doit être encore exactement celui qui a été montré.
        dernier = self.base.un("SELECT details FROM evenements WHERE tache_id=? AND type='bloquee' ORDER BY id DESC LIMIT 1",
                               (v["tache_id"],))
        actuel = _json(dernier["details"]).get("raison") if dernier else None
        if actuel is not None and hashlib.sha256((actuel + "\n--\n" + (v["destinataires"] or "")).encode()).hexdigest() != v["empreinte"]:
            self.base.ecrire("UPDATE validations SET etat='perimee', note='contenu modifié' WHERE id=?", (vid,))
            raise ValueError("le contenu a changé depuis la demande : une nouvelle validation est nécessaire")
        etat = "approuvee" if decision == "approuver" else "refusee"
        self.base.ecrire("UPDATE validations SET etat=?, decide_ts=?, decide_par=?, note=? WHERE id=?",
                         (etat, maintenant(), par, note, vid))
        texte = (f"VALIDÉ par le fondateur (empreinte {v['empreinte'][:12]}). Seul ce contenu exact est approuvé ; "
                 f"tout changement demande une nouvelle validation." if etat == "approuvee"
                 else "REFUSÉ par le fondateur. Ne fais pas cette action.") + (f" Note : {note}" if note else "")
        ok, s = self.hermes.commande("comment", "--author", "fondateur", v["tache_id"], texte)
        if t.get("status") == "blocked":
            self.hermes.commande("unblock", "--reason", "Décision du fondateur : " + etat, v["tache_id"])
        self.journal_controle(v["mission_id"], v["tache_id"], f"Validation {etat}", {"empreinte": v["empreinte"], "par": par})
        if v["conv_id"]:
            self.message(v["conv_id"], "systeme", f"Validation {('approuvée' if etat == 'approuvee' else 'refusée')} : "
                                                  f"{v['titre']} (empreinte {v['empreinte'][:12]}).",
                         mission=v["mission_id"], tache=v["tache_id"], cle=f"vd:{vid}")
        self.collecter()
        return etat

    def journal_controle(self, mid, tid, quoi: str, details: dict) -> None:
        self.ajouter_evenement(ts=maintenant(), type_="controle", mission_id=mid, tache_id=tid, agent="fondateur",
                               source_cle=f"ctl:{secrets.token_hex(8)}", resume=quoi, details=details)
        with self.signal:
            self.signal.notify_all()

    # ------------------------------------------------------------ vues
    def graphe(self, mid: str) -> dict:
        cartes = self.cartes_mission(mid, archivees=True)
        ids = {t["id"] for t in cartes}
        noeuds = []
        for t in cartes:
            runs = self.runs.get(t["id"]) or []
            noeuds.append(dict(_carte_publique(t), agent=self.hermes.agent(t["assignee"]),
                               createur=self.createur.get(t["id"]), essais=len(runs),
                               dernier_essai=runs[-1] if runs else None,
                               sessions=[s["id"] for s in self.sessions.get(t["id"], [])],
                               attend=[x for x, y in self.liens if y == t["id"] and
                                       self.taches.get(x, {}).get("status") not in ("done", "archived")]))
        return {"noeuds": noeuds,
                "delegations": [{"de": self.createur[t], "a": t} for t in ids if self.createur.get(t) in ids],
                "dependances": [{"de": x, "a": y} for x, y in self.liens if x in ids and y in ids]}

    def fil(self, tid: str | None = None, profil: str | None = None, session: str | None = None) -> dict:
        """Le fil complet d'une carte : chaque essai (session Hermes) avec tous ses messages, tels qu'enregistrés."""
        t = self.taches.get(tid or "")
        sessions = list(self.sessions.get(tid, [])) if tid else []
        if session and profil:
            sessions = [{"id": session, "profil": profil}]
        sortie = []
        for s in sessions:
            c = self.hermes.etat(s["profil"])
            if c is None:
                continue
            try:
                info = c.execute("SELECT id,source,title,model,started_at,ended_at,end_reason,message_count,tool_call_count,"
                                 "input_tokens,output_tokens,last_activity_description FROM sessions WHERE id=?",
                                 (s["id"],)).fetchone()
                msgs = []
                for m in c.execute("SELECT id,role,content,tool_calls,tool_name,tool_call_id,timestamp,reasoning,"
                                   "reasoning_content,finish_reason FROM messages WHERE session_id=? ORDER BY id",
                                   (s["id"],)):
                    appels = []
                    for a in _json(m["tool_calls"], []):
                        f = a.get("function", {})
                        appels.append({"id": a.get("call_id") or a.get("id"), "outil": f.get("name"),
                                       "arguments": masquer(_json(f.get("arguments"), f.get("arguments")))})
                    msgs.append({"id": m["id"], "role": m["role"], "texte": tronquer(m["content"], 30000),
                                 "appels": appels, "outil": m["tool_name"], "appel": m["tool_call_id"],
                                 "ts": m["timestamp"], "reflexion": tronquer(m["reasoning"] or m["reasoning_content"], 8000),
                                 "fin": m["finish_reason"]})
            finally:
                c.close()
            sortie.append({"session": dict(info) if info else {"id": s["id"]}, "profil": s["profil"],
                           "agent": self.hermes.agent(s["profil"]), "run": self.run_de(tid, (info or {"started_at": 0})["started_at"]) if info else None,
                           "messages": msgs})
        return {"carte": t and dict(_carte_publique(t), corps=t.get("body"), resultat=((self.runs.get(tid) or [{}])[-1]).get("summary"),
                                     agent=self.hermes.agent(t["assignee"]), createur=self.createur.get(tid),
                                     parents=[x for x, y in self.liens if y == tid],
                                     enfants=[y for x, y in self.liens if x == tid]),
                "essais": self.runs.get(tid or "", []), "commentaires": self.commentaires.get(tid or "", []),
                "sessions": sortie, "mission": self.mission_de(tid)}

    def ressources_run(self, run: dict) -> dict:
        """Demandes d'IA passées par le relais pendant l'essai (journal du contrôleur)."""
        if not run:
            return {}
        debut, fin = run["started_at"], run.get("ended_at") or maintenant()
        jour = time.strftime("%Y-%m", time.localtime(debut))
        chemin = Path(self.conf["reglages_cluster"]).parent / "journaux" / f"demandes-{jour}.jsonl"
        lignes = []
        try:
            for l in chemin.read_text(encoding="utf-8", errors="replace").splitlines()[-3000:]:
                d = _json(l)
                try:
                    ts = time.mktime(time.strptime(f"{d['jour']} {d['heure']}", "%Y-%m-%d %H:%M:%S"))
                except (KeyError, ValueError):
                    continue
                if debut <= ts <= fin + 5:
                    lignes.append(d)
        except OSError:
            pass
        par_serveur: dict[str, int] = {}
        for d in lignes:
            par_serveur[d.get("serveur", "?")] = par_serveur.get(d.get("serveur", "?"), 0) + 1
        return {"demandes_relais": len(lignes), "par_serveur": par_serveur,
                "duree_ia_s": round(sum(d.get("duree_s") or 0 for d in lignes), 1),
                "attente_s": round(sum(d.get("attente_s") or 0 for d in lignes), 1),
                "note": "toutes les demandes du relais pendant cet essai (tous agents confondus)"}


MOTS_ETAT = {"en_cours": "en cours", "pause": "en pause", "terminee": "terminée", "erreur": "en erreur",
             "attente": "en attente de toi", "annulee": "annulée"}

CONSIGNE_NESTOR = """Mission du fondateur, lancée depuis l'Atelier Basalte (mission {mission}).

Sa demande :
{demande}

Comment tu travailles sur cette carte (tu es le coordinateur) :
1. Lis la demande. Écris ton plan court (étapes, qui fait quoi) avec kanban_comment sur cette carte : le fondateur le lit en direct.
2. Si la demande est simple et ne demande aucun collègue, fais-la toi-même, puis termine cette carte avec ta réponse finale (kanban_complete, résumé = la réponse au fondateur, en français simple). C'est tout.
3. Sinon, confie chaque partie au bon collègue avec kanban_create (assignee = profil). Le corps de chaque carte dit l'objectif, ce qu'il faut livrer et comment savoir que c'est fini. Profils : chercheur (Tirésias : recherche web, données, offres d'emploi), redacteur (Calliope : rédaction, lettres), designer (Dédale : design), developpeur (Héphaïstos : code), architecte (Athéna : architecture), securite (Argos : vérification, qualité), mentor (Mentor), ecran (Talos : seulement pour une action à l'écran). Pas plus de 4 cartes.
4. Si le travail produit un résultat à contrôler, crée une carte pour Argos (assignee securite, titre « Vérification : ... ») avec parents = les cartes à vérifier.
5. Crée enfin une carte pour toi (assignee default, titre « Synthèse : ... ») avec parents = toutes les cartes précédentes. Quand elle tourne, tu rassembles les résultats reçus et tu écris la réponse finale au fondateur.
6. Termine cette carte-ci (kanban_complete) avec un résumé de ton plan en deux ou trois phrases.

Règles : rien d'extérieur ni d'irréversible (envoi de candidature, e-mail, message à quelqu'un d'autre que le fondateur, suppression, achat, réglage du système). Pour ça, prépare le contenu exact, puis bloque la carte (kanban_block) avec une raison qui commence par « Validation : », suivie du contenu exact et d'une ligne « Destinataires : ... ». Le fondateur valide dans l'Atelier ; sans sa validation, tu ne fais rien.
Si le fondateur ajoute une consigne en cours de route, elle arrive en commentaire : tiens-en compte sans tout recommencer."""

CONSIGNE_SUITE = """Suite d'une mission de l'Atelier Basalte (mission {mission}). Le travail précédent est dans le résultat de la carte parente.

Nouveau message du fondateur :
{demande}

Réponds-lui ou continue le travail, avec les mêmes règles que la mission (plan en commentaire si tu délègues, carte « Synthèse : ... » pour toi si tu confies des cartes, rien d'extérieur sans « Validation : »). Termine cette carte avec ta réponse au fondateur en français simple."""


def _json(texte, defaut=None):
    if defaut is None:
        defaut = {}
    if texte is None or texte == "":
        return defaut
    if isinstance(texte, (dict, list)):
        return texte
    try:
        return json.loads(texte)
    except (ValueError, TypeError):
        return defaut


def _id_carte(sortie: str) -> str:
    d = _json(sortie.strip().splitlines()[-1] if sortie.strip() else "", None) or _json(sortie, None)
    if isinstance(d, dict):
        for cle in ("id", "task_id"):
            if str(d.get(cle, "")).startswith("t_"):
                return d[cle]
        if isinstance(d.get("task"), dict):
            return d["task"].get("id")
    m = re.search(r"\bt_[0-9a-f]{6,}\b", sortie)
    if not m:
        raise RuntimeError("identifiant de carte introuvable dans la réponse de Hermes : " + tronquer(sortie, 300))
    return m.group(0)


def _carte_publique(t: dict) -> dict:
    return {k: t.get(k) for k in ("id", "title", "assignee", "status", "priority", "created_by", "created_at",
                                  "started_at", "completed_at", "tenant", "block_kind", "last_failure_error",
                                  "consecutive_failures")}


# ======================================================================== serveur web

class Serveur(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def fabriquer(atelier: Atelier):
    conf = atelier.conf
    echecs = {"n": 0, "bloque_jusqua": 0.0}

    class G(http.server.BaseHTTPRequestHandler):
        server_version = "AtelierBasalte/1"
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        # -- utilitaires
        def ip(self):
            return ipaddress.ip_address(self.client_address[0])

        def envoyer(self, code: int, corps: bytes, type_="application/json; charset=utf-8", extra=None):
            self.send_response(code)
            self.send_header("Content-Type", type_)
            self.send_header("Content-Length", str(len(corps)))
            if "Cache-Control" not in (extra or {}):
                self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(corps)

        def json(self, code: int, donnees, extra=None):
            self.envoyer(code, json.dumps(donnees, ensure_ascii=False, default=str).encode(), extra=extra)

        def corps(self) -> dict:
            n = int(self.headers.get("Content-Length") or 0)
            if n > 200_000:
                raise ValueError("demande trop grosse")
            try:
                return json.loads(self.rfile.read(n) or b"{}") if n else {}
            except ValueError:
                raise ValueError("demande illisible")

        def jeton(self) -> str | None:
            for morceau in (self.headers.get("Cookie") or "").split(";"):
                k, _, v = morceau.strip().partition("=")
                if k == "atelier":
                    return v
            return None

        def appareil(self) -> dict | None:
            if self.ip().is_loopback:
                return {"nom": "PC-NVIDIA (local)"}
            j = self.jeton()
            if not j:
                return None
            h = hashlib.sha256(j.encode()).hexdigest()
            a = atelier.base.un("SELECT * FROM appareils WHERE jeton_hash=? AND expire>?", (h, maintenant()))
            if a and (not a["vu"] or maintenant() - a["vu"] > 300):
                atelier.base.ecrire("UPDATE appareils SET vu=?, ip=? WHERE jeton_hash=?", (maintenant(), self.client_address[0], h))
            return a

        def code_ok(self, pin: str) -> tuple[bool, str]:
            if self.ip().is_loopback and not pin:
                return True, ""
            if time.time() < echecs["bloque_jusqua"]:
                return False, "trop d'essais : réessaie dans quelques minutes"
            stocke = lire_json(Path(conf["reglages_cluster"]), {}).get("pin_hash")
            if not stocke:
                return False, "aucun code choisi : lance choisir-code.cmd sur PC-AMD"
            if not verifier_pin(str(pin or ""), stocke):
                echecs["n"] += 1
                if echecs["n"] >= 5:
                    echecs.update(n=0, bloque_jusqua=time.time() + 300)
                return False, "code faux"
            echecs["n"] = 0
            return True, ""

        # -- aiguillage
        def traiter(self):
            ip = self.ip()
            if not (ip.is_loopback or ip.is_private):
                return self.json(403, {"erreur": "réservé au réseau local"})
            u = urllib.parse.urlsplit(self.path)
            chemin, q = u.path, {k: v[-1] for k, v in urllib.parse.parse_qs(u.query).items()}
            try:
                if chemin in ("/", "/atelier", "/ancien") and self.command in ("GET", "HEAD"):
                    page = "atelier.html" if chemin == "/ancien" else "basalte.html"
                    return self.envoyer(200, (DOSSIER / page).read_bytes(), "text/html; charset=utf-8",
                                        {"Content-Security-Policy": "default-src 'self'; img-src 'self' data:; "
                                                                    "style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; "
                                                                    "connect-src 'self'; frame-ancestors 'none'"})
                if chemin == "/favicon.ico":
                    return self.envoyer(204, b"")
                if chemin.startswith("/portrait/"):
                    return self.portrait(chemin.rsplit("/", 1)[-1])
                m_stat = re.fullmatch(r"/statique/([a-z0-9-]+\.(svg|png|ico|webmanifest|ps1))", chemin)
                if m_stat and (DOSSIER / "statique" / m_stat.group(1)).is_file():
                    types = {"svg": "image/svg+xml", "png": "image/png", "ico": "image/x-icon", "webmanifest": "application/manifest+json", "ps1": "text/plain; charset=utf-8"}
                    return self.envoyer(200, (DOSSIER / "statique" / m_stat.group(1)).read_bytes(), types[m_stat.group(2)],
                                        {"Cache-Control": "max-age=3600"})
                if chemin == "/sw.js":
                    return self.envoyer(200, (DOSSIER / "statique" / "sw.js").read_bytes(), "text/javascript; charset=utf-8",
                                        {"Service-Worker-Allowed": "/"})
                if chemin == "/api/connexion" and self.command == "POST":
                    return self.connexion()
                if chemin == "/api/moi":
                    a = self.appareil()
                    return self.json(200, {"connecte": bool(a), "appareil": a and a.get("nom")})
                if not self.appareil():
                    return self.json(401, {"erreur": "code demandé", "connexion": True})
                if self.command == "POST" and self.headers.get("X-Atelier") != "1":
                    return self.json(403, {"erreur": "en-tête manquant"})
                return self.api(chemin, q)
            except LookupError as err:
                return self.json(404, {"erreur": str(err)})
            except ValueError as err:
                return self.json(400, {"erreur": str(err)})
            except Exception as err:
                traceback.print_exc()
                return self.json(500, {"erreur": f"{type(err).__name__}: {tronquer(str(err), 400)}"})

        do_GET = do_POST = do_HEAD = traiter

        def portrait(self, nom: str):
            profil = re.sub(r"[^a-z]", "", nom.replace(".png", ""))
            f = Path(conf["portraits"]) / f"avatar-{profil}.png"
            if profil not in atelier.hermes.profils or not f.exists():
                return self.envoyer(404, b"")
            return self.envoyer(200, f.read_bytes(), "image/png", {"Cache-Control": "max-age=86400"})

        def connexion(self):
            d = self.corps()
            ok, err = self.code_ok(str(d.get("pin", "")))
            if not ok:
                return self.json(403, {"erreur": err})
            j = secrets.token_urlsafe(32)
            duree = int(conf["duree_appareil_jours"]) * 86400
            atelier.base.ecrire("INSERT INTO appareils(jeton_hash,nom,ip,cree,vu,expire) VALUES(?,?,?,?,?,?)",
                                (hashlib.sha256(j.encode()).hexdigest(), tronquer(d.get("nom") or "appareil", 60),
                                 self.client_address[0], maintenant(), maintenant(), maintenant() + duree))
            atelier.journal_controle(None, None, "Appareil connecté", {"ip": self.client_address[0], "nom": d.get("nom")})
            return self.json(200, {"ok": True}, {"Set-Cookie": f"atelier={j}; Max-Age={duree}; Path=/; HttpOnly; SameSite=Strict"})

        def api(self, chemin: str, q: dict):
            a = atelier
            P = self.command == "POST"
            morceaux = chemin.strip("/").split("/")
            if chemin == "/api/flux":
                return self.flux(q)
            if morceaux[:2] == ["api", "salons"]:
                return a.salons.api(self, morceaux, q, P)
            if chemin == "/api/dicter" and P:
                n = int(self.headers.get("Content-Length") or 0)
                if not 0 < n <= 25_000_000:
                    raise ValueError("enregistrement vide ou trop long")
                return self.json(200, {"texte": a.dictee.transcrire(self.rfile.read(n))})
            if chemin == "/api/etat":
                return self.json(200, {"collecte": a.erreur_collecte or "ok", "vu_a": a.vu_a, "machine": a.machine_actuelle,
                                       "dernier_evenement": a.dernier_id, "liens": conf.get("liens", []),
                                       "non_lues": a.base.un("SELECT count(*) AS n FROM notifications WHERE lue=0")["n"],
                                       "validations": a.base.un("SELECT count(*) AS n FROM validations WHERE etat='attente'")["n"]})
            if chemin == "/api/equipe":
                return self.json(200, a.statut_agents())
            if chemin == "/api/conversations" and not P:
                sql = ("SELECT c.*, (SELECT etat FROM missions m WHERE m.conv_id=c.id ORDER BY cree DESC LIMIT 1) AS etat, "
                       "(SELECT id FROM missions m WHERE m.conv_id=c.id ORDER BY cree DESC LIMIT 1) AS mission "
                       "FROM conversations c")
                args: tuple = ()
                if q.get("q"):
                    sql += (" WHERE c.titre LIKE ? OR c.projet LIKE ? OR c.id IN (SELECT conv_id FROM messages WHERE texte LIKE ?)")
                    args = (f"%{q['q']}%",) * 3
                return self.json(200, a.base.lire(sql + " ORDER BY c.maj DESC LIMIT 300", args))
            if chemin == "/api/conversations" and P:
                d = self.corps()
                return self.json(200, a.lancer_mission(d.get("texte", ""), d.get("titre"), d.get("projet")))
            if morceaux[:2] == ["api", "conversations"] and len(morceaux) >= 3:
                cid = morceaux[2]
                c = a.base.un("SELECT * FROM conversations WHERE id=?", (cid,))
                if not c:
                    raise LookupError("conversation inconnue")
                if len(morceaux) == 3 and not P:
                    missions = a.base.lire("SELECT * FROM missions WHERE conv_id=? ORDER BY cree", (cid,))
                    for m in missions:
                        m["graphe"] = a.graphe(m["id"])
                    return self.json(200, {"conversation": c, "missions": missions,
                                           "messages": a.base.lire("SELECT * FROM messages WHERE conv_id=? ORDER BY id", (cid,))})
                action = morceaux[3] if len(morceaux) > 3 else ""
                d = self.corps() if P else {}
                if action == "message" and P:
                    return self.json(200, a.message_fondateur(cid, d.get("texte", "")))
                if action == "modifier" and P:
                    a.base.ecrire("UPDATE conversations SET titre=coalesce(?,titre), projet=?, maj=? WHERE id=?",
                                  ((d.get("titre") or "").strip() or None, (d.get("projet") or "").strip() or None, maintenant(), cid))
                    return self.json(200, {"ok": True})
                if action == "supprimer" and P:
                    if d.get("confirmation") != c["titre"] and d.get("confirmation") is not True:
                        raise ValueError("confirmation manquante")
                    ouvertes = [m for m in a.base.lire("SELECT * FROM missions WHERE conv_id=?", (cid,))
                                if m["etat"] in ("en_cours", "attente", "pause")]
                    if ouvertes:
                        raise ValueError("une mission tourne encore : annule-la d'abord")
                    for table in ("messages", "missions", "notifications", "validations"):
                        a.base.ecrire(f"DELETE FROM {table} WHERE conv_id=?", (cid,))
                    a.base.ecrire("DELETE FROM conversations WHERE id=?", (cid,))
                    a.journal_controle(None, None, "Conversation supprimée", {"titre": c["titre"]})
                    return self.json(200, {"ok": True})
            if morceaux[:2] == ["api", "missions"] and len(morceaux) >= 3:
                mid = morceaux[2]
                if len(morceaux) == 3 and not P:
                    m = a.base.un("SELECT * FROM missions WHERE id=?", (mid,))
                    if not m:
                        raise LookupError("mission inconnue")
                    return self.json(200, dict(m, graphe=a.graphe(mid)))
                if P and len(morceaux) == 4:
                    return self.json(200, {"message": a.controle_mission(mid, morceaux[3])})
            if morceaux[:2] == ["api", "taches"]:
                if len(morceaux) == 2:
                    lst = []
                    for t in sorted(a.taches.values(), key=lambda t: -t["created_at"]):
                        if t["status"] == "archived" and q.get("archivees") != "1":
                            continue
                        mid = a.mission_de(t["id"])
                        m = mid and a.base.un("SELECT conv_id, titre FROM missions WHERE id=?", (mid,))
                        parents = [x for x, y in a.liens if y == t["id"] and a.taches.get(x, {}).get("status") != "done"]
                        lst.append(dict(_carte_publique(t), agent=a.hermes.agent(t["assignee"]), mission=mid,
                                        conv_id=m and m["conv_id"], mission_titre=m and m["titre"],
                                        attend=[a.taches.get(p, {}).get("title", p) for p in parents],
                                        essais=len(a.runs.get(t["id"], []))))
                    return self.json(200, lst)
                tid = morceaux[2]
                if len(morceaux) == 3:
                    f = a.fil(tid)
                    for e in f["essais"]:
                        e["ressources"] = a.ressources_run(e)
                    return self.json(200, f)
                if P:
                    return self.json(200, {"message": a.controle_carte(tid, morceaux[3], self.corps())})
            if chemin == "/api/session":
                return self.json(200, a.fil(None, q.get("profil"), q.get("id")))
            if chemin == "/api/agents":
                profil = q.get("profil")
                if profil not in a.hermes.profils:
                    raise LookupError("agent inconnu")
                cartes = [dict(_carte_publique(t), mission=a.mission_de(t["id"]),
                               sessions=len(a.sessions.get(t["id"], [])))
                          for t in sorted(a.taches.values(), key=lambda t: -t["created_at"]) if t.get("assignee") == profil]
                autres = []
                c = a.hermes.etat(profil)
                if c:
                    try:
                        autres = [dict(r) for r in c.execute(
                            "SELECT id,source,title,started_at,ended_at,message_count,tool_call_count,model "
                            "FROM sessions WHERE source<>'kanban' ORDER BY started_at DESC LIMIT 15")]
                    finally:
                        c.close()
                return self.json(200, {"agent": a.hermes.agent(profil), "cartes": cartes, "sessions": autres,
                                       "statut": next((x for x in a.statut_agents() if x["profil"] == profil), None)})
            if chemin == "/api/evenements":
                cond, args = [], []
                for cle, col in (("mission", "mission_id"), ("tache", "tache_id"), ("agent", "agent"), ("type", "type")):
                    if q.get(cle):
                        cond.append(f"{col}=?")
                        args.append(q[cle])
                if q.get("avant"):
                    cond.append("id<?")
                    args.append(int(q["avant"]))
                if q.get("type") != "salon":
                    cond.append("type!='salon'")   # les messages des salons ont leur propre vue
                if q.get("importants") == "1":
                    cond.append("type NOT IN ('resultat','reflexion','outil','message','consigne','fil_principal','salon')")
                elif q.get("importants") == "conv":   # fil principal : paroles et outils, sans réflexion ni sorties brutes
                    cond.append("type NOT IN ('resultat','reflexion','consigne','fil_principal','salon')")
                sql = "SELECT * FROM evenements" + (" WHERE " + " AND ".join(cond) if cond else "") + \
                      f" ORDER BY id DESC LIMIT {min(int(q.get('limite', 200)), 1000)}"
                return self.json(200, a.base.lire(sql, tuple(args))[::-1])
            if chemin == "/api/validations" and not P:
                return self.json(200, a.base.lire("SELECT * FROM validations ORDER BY (etat='attente') DESC, id DESC LIMIT 200"))
            if morceaux[:2] == ["api", "validations"] and P and len(morceaux) == 4:
                d = self.corps()
                ok, err = self.code_ok(str(d.get("pin", "")))     # code redemandé à chaque validation
                if not ok:
                    return self.json(403, {"erreur": err})
                par = (self.appareil() or {}).get("nom") or self.client_address[0]
                return self.json(200, {"etat": a.decider_validation(int(morceaux[2]), morceaux[3], d.get("note", ""), par)})
            if chemin == "/api/notifications":
                if P:
                    a.base.ecrire("UPDATE notifications SET lue=1")
                    return self.json(200, {"ok": True})
                return self.json(200, a.base.lire("SELECT * FROM notifications ORDER BY id DESC LIMIT 100"))
            if chemin == "/api/cluster":
                return self.json(200, {"etat": a.cluster, "machine": a.machine_actuelle})
            if chemin == "/api/recherche":
                t = f"%{q.get('q', '')}%"
                return self.json(200, {
                    "conversations": a.base.lire("SELECT id,titre,projet,maj FROM conversations WHERE titre LIKE ? OR projet LIKE ? "
                                                 "ORDER BY maj DESC LIMIT 30", (t, t)),
                    "messages": a.base.lire("SELECT id,conv_id,role,agent,substr(texte,1,300) AS texte,ts FROM messages "
                                            "WHERE texte LIKE ? ORDER BY id DESC LIMIT 40", (t,)),
                    "evenements": a.base.lire("SELECT id,ts,mission_id,conv_id,agent,tache_id,type,resume FROM evenements "
                                              "WHERE (resume LIKE ? OR details LIKE ?) AND type NOT IN ('fil_principal') "
                                              "ORDER BY id DESC LIMIT 60", (t, t))})
            raise LookupError("adresse inconnue")

        def flux(self, q: dict):
            """Événements en direct (Server-Sent Events). Reprend où le navigateur s'était arrêté."""
            try:
                depuis = int(self.headers.get("Last-Event-ID") or q.get("depuis") or atelier.dernier_id)
            except ValueError:
                depuis = atelier.dernier_id
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            self.close_connection = True
            try:
                self.wfile.write(b"retry: 3000\n\n")
                vers: dict[str, int] = {}
                while True:
                    for nom, v in list(atelier.direct_ver.items()):
                        if vers.get(nom) != v:
                            vers[nom] = v
                            self.wfile.write(f"event: {nom}\ndata: {json.dumps(atelier.direct.get(nom), ensure_ascii=False)}\n\n".encode())
                    lignes = atelier.base.lire("SELECT * FROM evenements WHERE id>? ORDER BY id LIMIT 300", (depuis,))
                    for e in lignes:
                        depuis = e["id"]
                        self.wfile.write(f"id: {e['id']}\nevent: ev\ndata: {json.dumps(e, ensure_ascii=False)}\n\n".encode())
                    self.wfile.write(f": {int(maintenant())}\n\n".encode())
                    self.wfile.flush()
                    if len(lignes) == 300:
                        continue
                    with atelier.signal:
                        atelier.signal.wait(15)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
                return

    return G


def afficher_etat(conf: dict) -> None:
    a = Atelier(conf)
    a.collecter()
    print("Événements enregistrés :", a.dernier_id)
    for s in a.statut_agents():
        print(f"  {s['nom']:<12} {s['statut']:<10} {s['detail'][:90]}")
    print("Missions :", a.base.lire("SELECT id, titre, etat FROM missions ORDER BY cree DESC LIMIT 5"))


def main() -> None:
    if sys.stdout is None:   # pythonw (tâche planifiée) : la sortie va au journal
        (DOSSIER / "journaux").mkdir(exist_ok=True)
        sys.stdout = sys.stderr = open(DOSSIER / "journaux" / "atelier.log", "a", encoding="utf-8", buffering=1)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    conf = reglages()
    if sys.argv[1:2] == ["etat"]:
        return afficher_etat(conf)
    atelier = Atelier(conf)
    atelier.demarrer()
    hote, port = conf["ecoute"]["hote"], conf["ecoute"]["port"]
    httpd = Serveur((hote, port), fabriquer(atelier))
    print(time.strftime("%d/%m %H:%M:%S"), f"Atelier en marche sur le port {port}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
