# MoaWee

Un petit serveur qui réunit quatre modèles d'IA sur une seule machine légère :

| Rôle | Service | Port | Modèle par défaut |
|---|---|---|---|
| Écouter (voix → texte) | `transcription` | 8882 | Cohere Transcribe 2.0 Nano |
| Traduire | `plamo` | 8881 (local) | PLaMo 3 Translate 0.8B |
| Discuter | `chat` | 8883 (local) | LFM3 1.7B |
| Parler (texte → voix) | `voix` | 8880 | Piper, voix `jessica` |

S'y ajoutent `pipeline` (8884), qui enchaîne plusieurs modèles en un seul appel,
et `panneau` (8890), l'interface web.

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

## Points connus

- Le panneau s'appelle encore « Quat'Pi » à l'écran.
- Le panneau n'a pas de mot de passe : tout appareil du réseau peut allumer
  ou éteindre les services.
- `systemd/transcription.service` annonce `127.0.0.1` dans sa description,
  alors que le service écoute sur tout le réseau local.
- `systemd/panneau.service` contient le chemin `/home/orangepi` en dur.

## Licences des modèles

PLaMo est sous licence PLaMo Community (usage personnel et non commercial
gratuit). À vérifier pour chaque modèle avant de rendre le projet public.
