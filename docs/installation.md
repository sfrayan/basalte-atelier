# Installer l'Atelier

## Ce qu'il faut
- La Ruche et Hermes sur le même PC ([basalte-lab](https://github.com/sfrayan/basalte-lab)).
- Python 3.11 ou plus (bibliothèque standard seulement).
- Le contrôleur ([basalte-cluster](https://github.com/sfrayan/basalte-cluster)) pour l'état des machines et le code.
- Pour écrire aux agents depuis l'Atelier : le serveur API de Hermes, allumé par `API_SERVER_KEY` (16 caractères ou plus) dans le `.env` de Hermes et de chaque profil.

## Étapes
1. Copie `atelier/` dans `C:\Users\<toi>\kit-atelier`.
2. Mets tes adresses dans `atelier.json` (liens vers Job Hunter et la page du cluster).
3. Lance `installer-atelier.ps1`. Il crée la tâche `Basalte_Atelier` (démarre seule, relancée 3 fois si elle s'arrête) et ouvre le port 11600 au réseau local seulement.
4. Ouvre `http://ADRESSE-DU-PC:11600/` depuis le portable ou le téléphone, tape le code du cluster et donne un nom à l'appareil.

## Vérifier
- `python atelier.py etat` affiche un état rapide.
- Le journal est dans `kit-atelier\journaux\atelier.log`.
- Redémarrer l'Atelier ne dérange ni les agents ni le relais.
