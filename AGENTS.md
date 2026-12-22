# Consignes pour les agents

MoaWee est un serveur autonome. Handy n'est qu'un de ses clients : ne rien
mettre ici qui ne serve qu'à Handy.

- Lire `README.md`, puis `FORMAT.md`, qui fait foi pour tout échange. Le chantier en
  cours est décrit dans `docs/standardisation.md` ; la cible, dans `docs/spec-v2.md`.
- Un modèle se décrit à un seul endroit : `catalogue/models.json`.
- Répondre en français, simplement.
- La machine est en service. Lire son état est permis. Déployer, redémarrer ou
  éteindre un service, changer de modèle : seulement sur demande.
- Sur l'Orange Pi (4 Go), pas de cinquième modèle en mémoire. Ne rien écrire dans le
  code qui suppose cette carte : MoaWee doit tourner sur d'autres machines.
- Lancer `python -m unittest discover tests` après toute modification de la
  passerelle.
- Lancer `python tests/panel/run.py` après toute modification du panneau : la page
  dans un vrai navigateur, devant de fausses machines (demande Edge ou Chrome, et Node 22).
- Python : bibliothèque standard pour `pipeline` et `panneau` (Python 3.9 sur
  la machine).
- Jamais de mot de passe, clé, enregistrement vocal ni modèle dans le dépôt.
- Le dépôt est la référence. Après un déploiement, vérifier que les fichiers
  de la machine sont identiques.
- La maintenance de la carte (système, réseau, matériel) reste dans
  `K:\Projects\Maintenance_OrangePi_3W`, le client Handy dans
  `K:\Projects\Handy Moawee`.
