# Atelier Basalte

Le poste de travail multi-agents, au-dessus de Hermes. On y lance une mission à Nestor, on voit en direct
ce que chaque agent fait vraiment, on peut l'arrêter, le relancer, lui écrire, et on valide les actions sensibles.

**Adresse : http://192.168.1.10:11600/** (depuis n'importe quel appareil de la maison).
Le code demandé la première fois est **le code du cluster**. Il est demandé une fois par appareil
(30 jours), puis de nouveau à **chaque validation**.

## Ce qu'il fait

- **Espace** : à gauche les missions (recherche, projets), au centre la conversation avec Nestor,
  à droite les agents de la mission avec leur état réel (réfléchit, utilise un outil, attend le modèle,
  attend une autre carte, bloqué…), la machine et le modèle utilisés.
- Les **étapes de travail** (délégations, paroles des agents, outils appelés) sont regroupées entre deux messages ;
  la réflexion brute du modèle et les sorties des outils restent dans le fil de chaque agent.
- **Fil d'un agent** : un fil par carte et par essai, avec les vrais messages, outils (arguments et résultats),
  durée, demandes faites au relais pendant l'essai. Boutons : relancer, consigne, réassigner, priorité, annuler.
- **Graphe** : qui a confié quoi à qui (trait plein) et qui attend qui (pointillé), avec la chronologie.
- **Activité**, **Tâches**, **Validations**, **Cluster**, **Historique** : les autres vues.
- **Contrôles de mission** : pause (les agents sont arrêtés, les cartes attendent), reprise, annulation
  (cartes non finies archivées dans Hermes), message en cours de route (transmis aux agents qui travaillent),
  suite après la fin.

## Ce qu'il ne fait pas

- Il **n'invente rien** : tout vient de Hermes (kanban.db, state.db des profils) et du relais du cluster.
  S'il ne sait pas, il l'écrit.
- Il **ne modifie pas Hermes** : il lit ses bases en lecture seule et passe par la commande `hermes kanban`
  pour agir (créer, commenter, bloquer, débloquer, archiver, réassigner).
- Il ne touche ni au relais du cluster, ni à Job Hunter (les candidatures gardent leur propre code).
- Rien n'est ouvert sur Internet : pare-feu limité au réseau local.

## Validations

Une action sensible (e-mail, candidature, suppression, dépense, action externe) doit être bloquée par l'agent avec
une raison qui commence par `Validation :` et une ligne `Destinataires : …`. L'Atelier en fait une demande liée à
**l'empreinte exacte** du contenu et des destinataires. Si la carte change (autre contenu, plus bloquée), la demande
passe en « périmée » et il faut une nouvelle demande. Le code est redemandé à chaque décision.

À savoir : Hermes met de côté (« triage ») une carte bloquée deux fois de suite ; son tri (une IA de Hermes) la
réécrit puis la relance seul, en général dans la minute. L'Atelier l'affiche, mais ne la relance pas lui-même.

## Installation (déjà faite)

- Dossier sur PC-NVIDIA : `C:\Users\AI\kit-atelier` (atelier.py, salons.py, basalte.html, atelier.json, base atelier.db ; l'ancienne page reste sur /ancien).
- Tâche planifiée `Basalte_Atelier` (démarre seule, relancée 3 fois si elle s'arrête), pare-feu
  « Basalte - Atelier (reseau local) » sur le port 11600.
- Réinstaller : `powershell -ExecutionPolicy Bypass -File installer-atelier.ps1` dans le dossier.
- Journal : `kit-atelier\journaux\atelier.log`. État rapide : `python atelier.py etat`.
- Redémarrer l'Atelier ne dérange pas les agents (processus séparé du relais et de Hermes).

## Limites connues

- Les demandes au relais pendant un essai sont toutes celles du moment, pas seulement celles de cet agent
  (le relais ne sait pas encore quel agent appelle).
- Le texte « Réflexion brute du modèle » est celui que le modèle fournit, tel quel.

## La nouvelle interface (Atelier Basalte, 17/12/2026)

- Page `basalte.html`, servie sur `/` (l'ancienne `atelier.html` reste sur `/ancien` le temps de la transition).
- Quatre colonnes : le rail (Salons, Missions, Équipe, Suivi, Machines, jauges des deux cartes graphiques,
  notifications), la liste de la section, le fil principal, et l'équipe à droite.
- La colonnade : une colonne de basalte par agent ; sa hauteur suit ce qu'il fait (outil > recherche > réflexion > libre),
  vert olivine = au travail, bleu glacier = attend, magma = t'attend. Clic = son profil.
- Salons (`salons.py`) : miroir en lecture du serveur Discord (salons écrits, fils du forum projets, chat des salons vocaux),
  relu toutes les quelques secondes avec le jeton du bot de Nestor, côté serveur seulement. Chaque salon d'atelier est relié
  à son agent (champ `salon` de `equipe.json`).
- Parole directe : écrire dans un salon ou un message direct envoie le texte à l'agent par le serveur API de Hermes
  (127.0.0.1:8642, clé API_SERVER_KEY lue dans le .env de Hermes). La réponse s'écrit en direct, avec les outils utilisés,
  et les boutons Préciser (steer) et Arrêter (stop). Rien n'est posté sur Discord au nom du fondateur.
  Le serveur API s'allume quand API_SERVER_KEY (16 caractères ou plus) est dans le .env de Hermes, et dans le .env de chaque
  profil pour les adresses /p/<profil>/.
- Ctrl+K : aller à un salon, un agent ou une mission. @nom dans la saisie : choisir l'agent qui répond.
