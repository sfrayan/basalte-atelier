# L'interface

![L'Atelier](../assets/atelier.png)

L'Atelier reprend ce qui marche dans Discord (des salons, des messages directs, une liste de membres), et y ajoute ce que Discord ne sait pas montrer : ce que chaque agent fait **vraiment**, à la seconde près.

## Les quatre colonnes
1. **Le rail**, à gauche : Salons, Missions, Équipe, Suivi, Machines, les jauges des deux cartes graphiques (NVIDIA, AMD) et les notifications.
2. **La liste** de la section : les salons de la Ruche et des ateliers, les messages directs avec chaque agent, les missions.
3. **Le fil** : les messages, avec les outils utilisés par l'agent (dépliables) et les avis automatiques.
4. **Le panneau de droite**, en onglets : Agents (la colonnade, puis qui est au travail, qui attend, qui est libre), Missions, Machines, Événements (les faits importants, en direct).

## L'effet verre
Les panneaux sont translucides et flous, posés sur une chaussée de colonnes de basalte dessinée en SVG (`statique/fond.svg`, sans image extérieure). Le bouton du bas du rail rend les panneaux opaques ; le réglage « réduire la transparence » de Windows est aussi respecté.

## Une application à part
`installer-app.ps1` crée un raccourci « Basalte Lab » dans le menu Démarrer et sur le bureau. Il ouvre l'Atelier dans sa propre fenêtre Edge, sans barre d'adresse, avec son icône et un profil Edge dédié. Ce profil déclare l'adresse de l'Atelier comme sûre : sans cela, Edge refuse le micro sur une adresse `http://` du réseau local.

```powershell
.\\installer-app.ps1 -Adresse http://192.168.1.10:11600
```

Le manifeste (`statique/manifest.webmanifest`) et un petit service worker rendent aussi la page installable comme application web quand elle est servie en HTTPS ou sur `localhost`. Le service worker ne garde aucune donnée des agents : il affiche seulement une page claire quand le PC de l'IA ne répond pas.

## La colonnade
Une colonne de basalte par agent, en haut à droite. Sa hauteur suit ce qu'il fait : outil > recherche > réflexion > libre.
- vert olivine : au travail ;
- bleu glacier : attend (le modèle, une autre carte) ;
- magma : t'attend, toi.
Un clic ouvre son profil.

## Parler aux agents
- Écrire dans un salon ou un message direct envoie le texte à l'agent par le serveur API de Hermes. La réponse s'écrit en direct, avec les outils utilisés.
- **Préciser** ajoute une consigne pendant que l'agent travaille, **Arrêter** le stoppe.
- `@nom` dans la saisie choisit l'agent qui répond ; `Ctrl+K` va à un salon, un agent ou une mission.
- **Dicter** : le bouton micro de chaque zone de saisie (ou `Ctrl+M`) enregistre ta voix ; un deuxième clic l'arrête. `dictee.py` la transcrit avec Whisper « small » sur le processeur du PC de l'IA (le même que la Salle de réunion), puis le texte s'écrit dans la case pour que tu le relises avant d'envoyer. Rien ne sort du réseau local. Le modèle se charge à la première dictée et se décharge après 10 minutes sans dictée.
- Rien n'est posté sur Discord au nom du fondateur.

## Les salons
`salons.py` tient un miroir en lecture du serveur Discord : salons écrits, fils du forum #projets, chat des salons vocaux. Il reçoit chaque message en direct par la passerelle Discord (WebSocket), avec le jeton du bot de Nestor, côté serveur seulement ; une relecture complète ne sert qu'au rattrapage après une coupure. Chaque salon d'atelier est relié à son agent (`salon` dans `equipe.json`).

## L'ancienne interface
La première version (missions, fils, graphe, validations) reste sur `/ancien` le temps de la transition. Son guide est dans `guide-des-vues.md`.
