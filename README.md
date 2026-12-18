![Atelier Basalte](assets/banniere.png)

<p align="center"><img alt="Licence MIT" src="https://img.shields.io/badge/licence-MIT-386BFF"> <img alt="Windows" src="https://img.shields.io/badge/Windows-10%20%7C%2011-00D9FF"> <img alt="Python" src="https://img.shields.io/badge/Python-3.11%2B-925CFF"> <img alt="Sans dépendance" src="https://img.shields.io/badge/d%C3%A9pendances-aucune-111B2B"></p>

<p align="center"><b>Le poste de travail de l'équipe d'IA : des salons comme sur Discord, et en plus ce que chaque agent fait vraiment, à la seconde près.</b></p>

---

## Sommaire
- [En image](#en-image)
- [Ce qu'il sait faire](#ce-quil-sait-faire)
- [Comment ça marche](#comment-ça-marche)
- [Ce qu'il y a dans le dépôt](#ce-quil-y-a-dans-le-dépôt)
- [Démarrage rapide](#démarrage-rapide)
- [Documentation](#documentation)
- [Limites](#limites)

## En image

![L'Atelier](assets/atelier.png)

## Ce qu'il sait faire

- 💬 **Salons et messages directs** : le miroir du serveur Discord de la Ruche, et une conversation directe avec chaque agent.
- 🏛️ **La colonnade** : une colonne de basalte par agent, dont la hauteur et la couleur disent ce qu'il fait (au travail, attend, t'attend).
- 🔎 **Le vrai travail** : les outils utilisés, les cartes en cours, ce qui bloque, en direct.
- 🎯 **Missions** : tu confies un travail à Nestor, il le découpe en cartes ; tu suis, tu mets en pause, tu annules.
- ✋ **Préciser ou arrêter** un agent pendant qu'il travaille.
- 🔐 **Validations** : ce qui sort de la maison attend ton accord, avec ton code.
- 🖥️ **Machines** : les deux cartes graphiques et la file d'attente du contrôleur.
- 🎙️ **Dictée** : tu parles au lieu de taper ; ta voix est transcrite sur le PC de l'IA (Whisper), rien ne sort.
- 🪟 **Une vraie application** : un raccourci « Basalte Lab » qui s'ouvre dans sa propre fenêtre, et des panneaux en verre dépoli.
- ⌨️ `Ctrl+K` pour aller partout, `@nom` pour choisir qui répond.

Pensé pour le **portable posé à côté** : on le laisse ouvert comme un écran de suivi.

## Comment ça marche

```mermaid
flowchart LR
  N[Navigateur<br/>portable, téléphone] -- code une fois par appareil --> A[atelier.py :11600]
  A -- lecture seule --> B[(Bases de Hermes<br/>conversations, kanban)]
  A -- parole directe --> API[Serveur API de Hermes<br/>127.0.0.1:8642]
  A -- miroir des salons --> S[salons.py]
  S --> D[(Discord)]
  A -- état, code --> C[Contrôleur :11500]
  A -- missions, validations --> K[hermes kanban]
```

L'Atelier ne lance aucun agent lui-même et ne poste jamais sur Discord au nom du fondateur. Le redémarrer ne dérange personne.

## Ce qu'il y a dans le dépôt

```
basalte-atelier/
├── atelier/
│   ├── atelier.py            le serveur : lecture des bases, missions, validations, parole directe
│   ├── basalte.html          la nouvelle interface (salons, colonnade, Ctrl+K)
│   ├── atelier.html          l'ancienne interface, sur /ancien
│   ├── salons.py             le miroir en lecture du serveur Discord
│   ├── dictee.py             la dictée : ta voix en texte avec Whisper, sur le PC de l'IA
│   ├── installer-app.ps1     installe l'application « Basalte Lab » (fenêtre à part, icône)
│   ├── statique/             icônes, fond, manifeste de l'application
│   ├── atelier.json          réglages (liens, adresses)
│   └── installer-atelier.ps1 tâche planifiée + pare-feu (réseau local seulement)
├── docs/                     la documentation
└── assets/                   les images du README
```

## Démarrage rapide

```powershell
# sur le PC de l'IA, à côté de Hermes
cd atelier
python atelier.py etat        # vérifie qu'il trouve Hermes et le contrôleur
.\installer-atelier.ps1      # démarrage automatique + port 11600
```

Puis ouvre `http://ADRESSE-DU-PC:11600/` depuis le portable.

## Documentation

| Page | Contenu |
|---|---|
| [Installation](docs/installation.md) | Ce qu'il faut, les étapes, vérifier |
| [L'interface](docs/interface.md) | Les colonnes, la colonnade, parler aux agents, les salons |
| [Les validations](docs/validations.md) | Comment une action sensible attend ton accord |
| [Guide des vues](docs/guide-des-vues.md) | Le guide détaillé de toutes les vues |
| [Dépannage](docs/depannage.md) | Code refusé, lecture seule, salons vides |

## Limites

- Il doit tourner sur le même PC que Hermes (il lit ses bases).
- La parole directe demande le serveur API de Hermes (`API_SERVER_KEY`).
- Le relais ne sait pas encore quel agent a envoyé chaque demande d'IA.

> Les adresses dans les fichiers sont des exemples : `192.168.1.10` = le PC de l'IA (PC-NVIDIA), `192.168.1.20` = le second PC (PC-AMD). Aucun token, code, identifiant Discord ni donnée personnelle n'est dans ce dépôt.

## Les autres parties de Basalte

| | Dépôt | Ce que c'est |
|---|---|---|
| 🗺️ | [basalte](https://github.com/sfrayan/basalte) | La carte du projet : architecture, matériel, historique |
| 🐝 | [basalte-lab](https://github.com/sfrayan/basalte-lab) | La Ruche : 9 agents Hermes sur Discord |
| 🎙️ | [basalte-salle](https://github.com/sfrayan/basalte-salle) | Les réunions vocales avec les agents |
| ⚡ | [basalte-cluster](https://github.com/sfrayan/basalte-cluster) | Le contrôleur d'IA à deux PC |
| 🛠️ | [basalte-atelier](https://github.com/sfrayan/basalte-atelier) | Le poste de travail pour suivre et piloter les agents |
| 🧰 | [basalte-outils](https://github.com/sfrayan/basalte-outils) | Installation, accès, sauvegarde, déploiement |
| 💼 | [jobhunter](https://github.com/sfrayan/jobhunter) | Job Hunter, l'appli de recherche d'emploi (projet à part) |

## Licence

[MIT](LICENSE)
