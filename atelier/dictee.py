"""Dictée de l'Atelier Basalte : transforme ta voix en texte, sur PC-NVIDIA, sans rien envoyer dehors.

Lancé par l'Atelier avec le Python de la Salle (qui a faster-whisper et le modèle « small » déjà téléchargé).
Il lit sur l'entrée standard une ligne JSON {"fichier": chemin} et répond une ligne JSON {"texte": ...}
ou {"erreur": ...}. Le modèle reste chargé tant que l'Atelier garde le processus ouvert.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

SALLE = Path(r"C:\Users\AI\salle")
sys.path.insert(0, str(SALLE))

# Les noms propres de l'équipe aident Whisper à bien les écrire.
NOMS = ("Message au Basalte Lab pour Nestor, Mentor, Athéna, Héphaïstos, Argos, Talos, Dédale, Calliope, Tirésias. "
        "Job Hunter, Hermes, PC-NVIDIA, PC-AMD.")


def main() -> None:
    import numpy as np
    from faster_whisper import WhisperModel
    from outils_audio import resolve_ffmpeg_executable

    ffmpeg = resolve_ffmpeg_executable()
    modele = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=4,
                          download_root=str(SALLE / "modeles"))
    print(json.dumps({"pret": True}), flush=True)
    for ligne in sys.stdin:
        try:
            demande = json.loads(ligne)
            brut = subprocess.run([ffmpeg, "-loglevel", "error", "-i", demande["fichier"], "-f", "f32le", "-ar", "16000",
                                   "-ac", "1", "pipe:1"], capture_output=True, check=True, timeout=60,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
            audio = np.frombuffer(brut, dtype=np.float32)
            segments, _ = modele.transcribe(audio, language="fr", beam_size=3, vad_filter=True,
                                            initial_prompt=NOMS, condition_on_previous_text=False)
            texte = " ".join(s.text.strip() for s in segments).strip()
            print(json.dumps({"texte": texte}, ensure_ascii=False), flush=True)
        except Exception as err:  # une dictée ratée ne doit pas arrêter les suivantes
            print(json.dumps({"erreur": f"{type(err).__name__}: {err}"[:300]}, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
