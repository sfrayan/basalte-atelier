# Atelier Basalte : le poste de travail des agents

Une page web pour travailler avec les neuf agents de la Ruche comme avec une équipe : tu donnes une mission au chef de projet, et tu vois en direct ce que chaque agent fait vraiment.

## Les vues

| Vue | Ce qu'on y fait |
|---|---|
| **Espace** | Tes missions à gauche, la conversation avec Nestor au centre, les agents de la mission à droite avec leur état réel (réfléchit, utilise un outil, attend le modèle, attend une autre carte, bloqué), la machine et le modèle utilisés |
| **Fil d'un agent** | Un fil par carte et par essai : ses vrais messages, les outils appelés avec leurs arguments et résultats, la durée, les demandes faites au relais. Boutons : relancer, consigne, réassigner, priorité, annuler |
| **Graphe** | Qui a confié quoi à qui (trait plein) et qui attend qui (pointillé), avec la chronologie |
| **Validations** | Les actions sensibles attendent ton accord, avec le code |
| **Activité, Tâches, Cluster, Historique** | Le reste : le fil de tout ce qui bouge, les cartes, l'état des machines, les anciennes missions |

## Comment ça marche

```mermaid
flowchart LR
  N[Navigateur<br/>PC, portable, téléphone] -->|code une fois par appareil| A[atelier.py :11600]
  A -->|lecture seule| K[(kanban.db de Hermes)]
  A -->|lecture seule| S[(state.db de chaque profil)]
  A -->|hermes kanban create / block / ...| H[Hermes]
  A -->|état des machines| C[Contrôleur :11500]
  A --- B[(atelier.db : missions, appareils, validations)]
```

- Une **mission** est une carte racine « Mission : … » confiée à Nestor, avec son propre espace (`odm-xxxxxxxx`). Nestor la découpe en cartes pour les autres.
- L'Atelier ne touche jamais aux bases de Hermes : il lit, et il agit seulement par les commandes officielles (`hermes kanban …`).
- Il tourne à part du contrôleur : le redémarrer ne dérange ni les agents ni le relais.
- Python seul, rien à installer. Port 11600, réseau local seulement.

## Ce qu'il y a dedans

- `atelier.py` : le serveur. `atelier.html` : la page.
- `atelier.json` : les réglages (port, liens, durée de validité d'un appareil, durée max d'une carte). Mets tes adresses.
- `installer-atelier.ps1` : l'installe, ouvre le port au réseau local seulement, et la lance seule à l'ouverture de session.
- `LISEZMOI.md` : le détail de chaque vue.

## Pour l'essayer

Il faut la Ruche ([basalte-lab](https://github.com/sfrayan/basalte-lab)) et Hermes. Lance `installer-atelier.ps1` sur le PC de l'IA, puis ouvre `http://ADRESSE-DU-PC:11600/`. Le code est celui de la page du cluster ([basalte-cluster](https://github.com/sfrayan/basalte-cluster)).

## Pièges connus

- Ne teste pas les validations avec une carte bloquée deux fois : Hermes la met en tri, et son tri automatique la réécrit et la confie à Nestor dans la minute.
- Si Hermes ne lance plus aucune carte (« control-pipe timed out ») après un plantage pendant la fusion, il faut tuer le `ggml-rpc-server` resté en mémoire, puis relancer la passerelle de Hermes au calme.

Les adresses dans les fichiers sont des exemples : `192.168.1.10` = le PC de l'IA (PC-NVIDIA), `192.168.1.20` = le second PC (PC-AMD). Remplace-les par les tiennes.

## Les autres parties de Basalte

| Dépôt | Ce que c'est |
|---|---|
| [basalte](https://github.com/sfrayan/basalte) | La carte de tout le projet : schéma, historique, par où commencer |
| [basalte-lab](https://github.com/sfrayan/basalte-lab) | La Ruche : 9 agents Hermes, chacun son bot Discord |
| [basalte-salle](https://github.com/sfrayan/basalte-salle) | La Salle : réunions vocales avec les agents sur Discord |
| [basalte-cluster](https://github.com/sfrayan/basalte-cluster) | Le contrôleur d'IA : relais, page de contrôle, secours, mode jeu, fusion des 2 cartes |
| [basalte-atelier](https://github.com/sfrayan/basalte-atelier) | L'Atelier : le poste de travail pour suivre et piloter les agents |
| [basalte-outils](https://github.com/sfrayan/basalte-outils) | Les outils autour : accès à distance, installation, sauvegarde, déploiement |
| [jobhunter](https://github.com/sfrayan/jobhunter) | Job Hunter : l'appli de recherche d'emploi, projet à part |

## Licence

MIT
