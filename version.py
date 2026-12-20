"""Version de l'application myTeam — SOURCE UNIQUE du numéro de version.

Format MAJEUR.MINEUR.CORRECTIF (voir « Versionnement » dans CLAUDE.md) :
- CORRECTIF (3e chiffre) : correction de bug ;
- MINEUR (2e chiffre) : évolution (nouvelle fonction) ;
- MAJEUR (1er chiffre) : refonte complète du projet uniquement.
À chaque modification : mettre à jour VERSION ici et ajouter l'entrée correspondante en tête de CHANGELOG.md
(un test vérifie que les deux concordent).
"""
VERSION = "1.14.0"
REPO_URL = "https://github.com/jversace/myteam"
MANUAL_URL = REPO_URL + "/blob/main/docs/MANUEL.md"          # manuel utilisateur (lien du menu « À propos » ; valide une fois la version publiée sur main)
