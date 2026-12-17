# Dépannage de l'Atelier

| Ce que tu vois | La cause | Ce qu'il faut faire |
|---|---|---|
| Le code est refusé | Ce n'est pas le code du cluster, ou 5 essais faux | Attendre 5 minutes ; le code se choisit avec `choisir-code.cmd` du cluster |
| « Lecture seule pour l'instant » sous la saisie | Le serveur API de Hermes n'est pas allumé | Mettre `API_SERVER_KEY` dans les `.env` de Hermes, puis relancer la passerelle |
| Les salons sont vides | Le jeton du bot de Nestor est introuvable | Vérifier le `.env` du profil `default` |
| Un agent reste « attend le modèle » longtemps | La carte graphique est occupée | Voir la page du cluster ; prêter le second PC |
| Les demandes au relais affichées pendant un essai ne sont pas toutes à cet agent | Le relais ne sait pas encore quel agent appelle | Limite connue |
