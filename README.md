# MoaWee

**Un petit serveur d'IA à la maison : il écoute, traduit, discute et parle, sur une machine de 4 Go.**

*In English: MoaWee is a small self-hosted model server (speech-to-text, translation, chat, text-to-speech)
behind a single OpenAI-compatible address, built to run on a 4 GB Orange Pi Zero 3W. Its first client is
[this fork of Handy](https://github.com/ArthurReboulSalze/Handy).*

## Les quatre rôles

| Rôle | Service | Port | Modèle par défaut |
|---|---|---|---|
| Écouter (voix → texte) | `transcription` | 8882 | Cohere Transcribe 2.0 Nano |
| Traduire | `plamo` | 8881 (local) | PLaMo 3 Translate 0.8B |
| Discuter | `chat` | 8883 (local) | LFM3 1.7B |
| Parler (texte → voix) | `voix` | 8880 | Piper, voix `jessica` |

S'y ajoutent `pipeline` (8884), la passerelle qui donne accès à tout par une
seule adresse, et `panneau` (8890), l'interface web, en
`https://orangepizero3w.local:8890`.

MoaWee ne dépend d'aucun programme : tout ce qui sait parler à l'API d'OpenAI
peut s'y brancher. Le format d'échange est décrit dans [FORMAT.md](FORMAT.md).

## Avec Handy

[Notre version de Handy](https://github.com/ArthurReboulSalze/Handy), l'application
de dictée de [cjpais](https://github.com/cjpais/Handy), est le premier client de MoaWee :

- la dictée est transcrite par le serveur, en streaming pendant qu'on parle ;
- le texte peut ensuite être traduit par PLaMo ou reformulé par un modèle de discussion ;
- quand la mémoire ne suffit pas, Handy l'explique dans la langue de l'utilisateur.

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

## Cœurs et vitesse

Mesuré sur l'Orange Pi Zero 3W (8 cœurs Cortex-A55), modèles déchargés :

| Service | Cœurs | Pourquoi |
|---|---|---|
| Transcription | tous | 17,9 s d'audio en 5,3 s (7,0 s avec 4 cœurs) |
| Voix | tous | 11 s de parole en 1,7 s |
| PLaMo | 2 | limité par la mémoire ; avec plus, il gêne la transcription |
| Discussion, lire la demande | tous | plus de cœurs, plus vite |
| Discussion, écrire la réponse | 2 (Ministral : 6) | plus de cœurs, plus lent |

`TRANSCRIBE_THREADS`, `VOIX_THREADS` et `CHAT_THREADS` (écriture) changent ces
réglages sur une autre machine : les bons chiffres dépendent d'elle.

## Brancher un programme

Dans un programme compatible avec l'API d'OpenAI : adresse
`http://orangepizero3w.local:8884/v1`, n'importe quelle clé, et un modèle parmi
`transcription`, `voix`, `plamo-3-translate`, `lfm3-1.7b`… ou un rôle comme
`traduction:en`.

## Tester

    python -m unittest discover tests

Les tests utilisent de faux services : ni modèle ni machine nécessaires.

## Installer sur une machine

Le dépôt contient le code et les services, pas le reste. À préparer d'abord :

- `llama.cpp` compilé dans `~/llama.cpp` ;
- un environnement Python dans `~/transcription/venv` (`transcribe-cpp`, `numpy`,
  `soundfile`, `soxr`) et un autre dans `~/piper/venv` pour la voix (Piper,
  `onnxruntime`, `numpy`, `soundfile`, `soxr`) ;
- les modèles dans `~/transcription/models`, `~/plamo/models`, `~/chat/models`
  et `~/piper/voix`.

Puis copier les dossiers à leur place (tableau ci-dessus) et lancer :

    systemctl --user daemon-reload
    systemctl --user enable --now transcription plamo pipeline

`voix` et `chat` restent désactivés : la passerelle les charge à la demande.
`systemd/panneau.service` est à adapter (voir Points connus).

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
gratuit). Aucun modèle n'est distribué ici : chacun garde sa licence, à lire avant
de l'utiliser.
