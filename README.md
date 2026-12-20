# MoaWee

Un petit serveur qui réunit quatre modèles d'IA sur une seule machine légère :

| Rôle | Service | Port | Modèle par défaut |
|---|---|---|---|
| Écouter (voix → texte) | `transcription` | 8882 | Cohere Transcribe 2.0 Nano |
| Traduire | `plamo` | 8881 (local) | PLaMo 3 Translate 0.8B |
| Discuter | `chat` | 8883 (local) | LFM3 1.7B |
| Parler (texte → voix) | `voix` | 8880 | Piper, voix `jessica` |

S'y ajoutent `pipeline` (8884), la passerelle qui donne accès à tout par une
seule adresse, et `panneau` (8890), l'interface web, en
`https://orangepizero3w.local:8890`.

MoaWee ne dépend d'aucun programme. Handy (version modifiée) est son premier
client ; tout programme qui sait parler à l'API d'OpenAI doit pouvoir devenir
le suivant. Le format d'échange est décrit dans [FORMAT.md](FORMAT.md).

Machine actuelle : Orange Pi Zero 3W (4 Go de RAM), sur le réseau local
seulement. Le réseau n'est pas chiffré et les services n'ont pas de mot de
passe : ne pas les exposer à Internet.

## Contenu

Les dossiers reprennent ceux du compte `orangepi` sur la machine.

| Dossier | Sur la machine |
|---|---|
| `transcription/`, `voix/`, `chat/`, `pipeline/`, `panneau/` | `~/` |
| `bin/` (`serviceictl`, `menu-pi`) | `~/.local/bin/` |
| `systemd/` | `~/.config/systemd/user/` |

Les modèles, les environnements Python, `llama.cpp` et les fichiers `.env` ne
sont pas dans le dépôt. `voixctl`, `plamoctl`, `chatctl` et `transcriptionctl`
sont des liens vers `serviceictl`.

## Un seul modèle de texte à la fois

La machine n'a pas la mémoire pour garder le traducteur et un modèle de
discussion ensemble. La passerelle charge celui qu'on lui demande et décharge
l'autre. La voix ne se charge qu'à sa première demande. Un gros modèle
(Ministral, Gemma) se charge seul : la transcription et
la voix s'arrêtent, puis reviennent à la première demande qui en a besoin. Le
choix du modèle de la vue Discussion du panneau passe par là aussi.

Avant chaque chargement, la passerelle lit la mémoire libre de la machine et la
fiche du modèle (`CATALOGUE` dans `pipeline/passerelle.py`, mémoire mesurée au
pic du chargement). Si le modèle ne tient pas avec la transcription et la voix,
elle les décharge d'abord ; s'il ne tient toujours pas, elle refuse avec
l'erreur `insufficient_memory` au lieu de figer la machine. En dernier recours,
les services de modèles ont un plafond de mémoire (`MemoryMax`) : celui qui
déborde est arrêté seul. Au démarrage, seul le traducteur est chargé ; `chat.service` n'a pas
de démarrage automatique, et allumer l'un à la main éteint l'autre.

## Brancher un programme

Dans un programme compatible avec l'API d'OpenAI : adresse
`http://orangepizero3w.local:8884/v1`, n'importe quelle clé, et un modèle parmi
`transcription`, `voix`, `plamo-3-translate`, `lfm3-1.7b`… ou un rôle comme
`traduction:en`.

## Tester

    python -m unittest discover tests

Les tests utilisent de faux services : ni modèle ni machine nécessaires.

## Installer la passerelle sur la machine

Pas encore fait. Copier `pipeline/passerelle.py`, `voix/server.py` (MP3),
`panneau/serveur.py`, `bin/serviceictl`, `systemd/pipeline.service` et
`systemd/chat.service` à leur place, puis :

    systemctl --user disable chat voix
    systemctl --user daemon-reload
    systemctl --user restart voix pipeline panneau

Pour revenir en arrière, remettre les trois anciens fichiers et relancer les
mêmes commandes.

## Panneau en HTTPS

Le micro du navigateur n'est permis que sur une page sécurisée : le panneau est
donc servi en HTTPS, avec un certificat signé par une autorité propre à ce PC.

- `outils/certificats.py` crée l'autorité une fois (`~/.moawee/ca`, sa clé ne
  quitte pas le PC) et le certificat du panneau. Elle ne peut signer que pour
  `orangepizero3w.local` et `192.168.1.40`.
- Le certificat et sa clé vont dans `~/panneau/tls/` sur la machine (hors dépôt).
- Sur chaque appareil qui ouvre le panneau, l'autorité est ajoutée aux
  certificats de confiance. Windows, pour le compte courant :
  `certutil -user -addstore Root %USERPROFILE%\.moawee\ca\ca.crt`.
- Le certificat du panneau expire le 24/03/2029 : relancer le script avec les
  mêmes noms, recopier les deux fichiers, puis redémarrer `panneau`.

## Points connus

- Le panneau n'a pas de mot de passe : tout appareil du réseau peut allumer
  ou éteindre les services.
- `systemd/transcription.service` annonce `127.0.0.1` dans sa description,
  alors que le service écoute sur tout le réseau local.
- `systemd/panneau.service` contient le chemin `/home/orangepi` en dur.

## Licences des modèles

PLaMo est sous licence PLaMo Community (usage personnel et non commercial
gratuit). À vérifier pour chaque modèle avant de rendre le projet public.
