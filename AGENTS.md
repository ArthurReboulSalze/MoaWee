# Consignes pour les agents

MoaWee est un serveur autonome. Handy n'est qu'un de ses clients : ne rien
mettre ici qui ne serve qu'à Handy.

- Lire `README.md`, puis `FORMAT.md`, qui fait foi pour tout échange.
- Répondre en français, simplement.
- La machine est en service. Lire son état est permis. Déployer, redémarrer ou
  éteindre un service, changer de modèle : seulement sur demande.
- Pas de cinquième modèle en mémoire : la machine n'a que 4 Go.
- Lancer `python -m unittest discover tests` après toute modification de la
  passerelle.
- Python : bibliothèque standard pour `pipeline` et `panneau` (Python 3.9 sur
  la machine).
- Jamais de mot de passe, clé, enregistrement vocal ni modèle dans le dépôt.
- Le dépôt est la référence. Après un déploiement, vérifier que les fichiers
  de la machine sont identiques.
- La maintenance de la carte (système, réseau, matériel) reste dans
  `K:\Projects\Maintenance_OrangePi_3W`, le client Handy dans
  `K:\Projects\OpCode_Handy\Handy`.
