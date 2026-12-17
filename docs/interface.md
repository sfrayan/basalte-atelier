# L'interface

![L'Atelier](../assets/atelier.png)

L'Atelier reprend ce qui marche dans Discord (des salons, des messages directs, une liste de membres), et y ajoute ce que Discord ne sait pas montrer : ce que chaque agent fait **vraiment**, à la seconde près.

## Les quatre colonnes
1. **Le rail**, à gauche : Salons, Missions, Équipe, Suivi, Machines, les jauges des deux cartes graphiques (NVIDIA, AMD) et les notifications.
2. **La liste** de la section : les salons de la Ruche et des ateliers, les messages directs avec chaque agent, les missions.
3. **Le fil** : les messages, avec les outils utilisés par l'agent (dépliables) et les avis automatiques.
4. **L'équipe**, à droite : la colonnade, puis qui est au travail, qui attend, qui est libre.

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
- Rien n'est posté sur Discord au nom du fondateur.

## Les salons
`salons.py` tient un miroir en lecture du serveur Discord : salons écrits, fils du forum #projets, chat des salons vocaux. Il est relu toutes les quelques secondes avec le jeton du bot de Nestor, côté serveur seulement. Chaque salon d'atelier est relié à son agent (`salon` dans `equipe.json`).

## L'ancienne interface
La première version (missions, fils, graphe, validations) reste sur `/ancien` le temps de la transition. Son guide est dans `guide-des-vues.md`.
