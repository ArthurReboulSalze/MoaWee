# Format d'échange de MoaWee

**Version 0, proposition.** La colonne « Aujourd'hui » dit ce qui existe ; le
reste est à construire.

## Principe

1. **Une seule adresse** : `http://<machine>:8884/v1`. Le programme client ne
   connaît ni les autres ports, ni les modèles.
2. **Le format d'OpenAI quand il existe.** Beaucoup de programmes le parlent
   déjà : il suffit d'y entrer l'adresse de MoaWee.
3. **Une seule route en plus**, `/v1/pipeline`, pour ce que ce format ne
   prévoit pas : enchaîner plusieurs modèles en un seul appel.
4. **Deux modes partout** : en une fois (défaut), ou en flux.

## Les routes

| Route | Rôle | En une fois | En flux | Aujourd'hui |
|---|---|---|---|---|
| `GET /v1/models` | lister les modèles | JSON | – | par service, pas de liste commune |
| `POST /v1/audio/transcriptions` | voix → texte | JSON `{"text"}` | `stream=true` | 8882, sans flux |
| `POST /v1/chat/completions` | discuter, traduire | JSON | `stream: true` | 8883 et 8881, local seulement |
| `POST /v1/audio/speech` | texte → voix | fichier audio | `stream_format: "sse"` | 8880, sans flux |
| `POST /v1/pipeline` | tout enchaîner | JSON | `stream=true` | 8884, sans flux ni voix |

`POST /v1/speak/stream` (8880), le flux de voix actuel, est un format maison.
Il reste en service pour le panneau tant que celui-ci l'utilise.

## Les modèles

Le client nomme un **rôle** ; la machine choisit le modèle qui le remplit.

| `model` | Rôle |
|---|---|
| `transcription` | voix → texte |
| `discussion` | petit LLM |
| `traduction:en` | traduction vers l'anglais (`:fr`, `:de`, `:ja`…) |
| `voix` | texte → voix |

La langue dans le nom (`traduction:en`) permet de traduire depuis n'importe
quel programme, même s'il n'a qu'une case « modèle ». Les noms que certains
programmes envoient d'office (`whisper-1`, `tts-1`) sont acceptés comme
`transcription` et `voix`.

Avec `traduction:xx`, le texte traduit est le dernier message `user`. Les
messages `system` sont ignorés : le modèle de traduction ne suit pas de
consigne.

## Le flux

Toujours le même support : `text/event-stream` (SSE), une ligne
`data: {json}` par événement.

| Route | Événements |
|---|---|
| `chat/completions` | morceaux OpenAI, puis `data: [DONE]` |
| `audio/transcriptions` | `transcript.text.delta`, puis `transcript.text.done` |
| `audio/speech` | `speech.audio.delta` (audio en base64), puis `speech.audio.done` |

## `/v1/pipeline` : tout en un appel

Entrée en `multipart/form-data`. Les champs actuels ne changent pas, donc
Handy continue de fonctionner sans modification.

| Champ | Sens | Aujourd'hui |
|---|---|---|
| `file` | audio à transcrire | oui |
| `text` | texte de départ, à la place de `file` | non |
| `language` | langue parlée (`fr`) | oui |
| `clean` | enlever hésitations et répétitions | oui |
| `prompt` | consigne pour le modèle de discussion | oui |
| `translate_to` | traduire le résultat, après `prompt` s'il est donné | oui, voir la note |
| `speak` | lire le résultat à voix haute (`true`, ou un nom de voix) ; sans nom, la voix suit la langue du résultat | non |
| `stream` | recevoir chaque étape dès qu'elle est prête | non |

Note : aujourd'hui, `prompt` et `translate_to` ensemble font un seul appel au
modèle de discussion, qui traduit lui-même. Le modèle de traduction ne sert
que si `translate_to` est seul.

**En une fois** : `{"text", "result", "timing"}`, plus
`"audio": {"format", "data"}` (base64) si `speak` est demandé.

**En flux**, dans l'ordre, seulement pour les étapes demandées :

| Événement | Contenu |
|---|---|
| `transcript.text.done` | `text` : la transcription |
| `result.delta` | `delta` : un morceau du résultat |
| `result.done` | `text` : le résultat complet |
| `speech.audio.delta` | `audio` : une phrase lue, fichier Ogg/Opus complet en base64 |
| `pipeline.done` | `timing` |
| `error` | `error` : étape en échec ; les étapes déjà reçues restent valables |

Exemples :

- **Dictée** : `file`, `language`
- **Dictée traduite** : `file`, `translate_to=en`
- **Traduction parlée** : `file`, `translate_to=en`, `speak=true`, `stream=true`
- **Conversation vocale** : `file`, `prompt`, `speak=true`, `stream=true`

## Envoyer la voix pendant qu'on parle

Pas encore tranché. Aujourd'hui Handy envoie des tranches de 2 s au plus, comme
autant de dictées séparées. Chaque tranche perd son contexte : sur quatre
enregistrements du 20/12/2026, trois avaient des phrases coupées ou des mots
répétés, absents quand le même audio est envoyé en entier.

Deux pistes :

1. **Simple** : garder des envois séparés, mais plus longs et coupés
   seulement aux vraies pauses. Rien à changer sur le serveur.
2. **Standard** : une connexion WebSocket `/v1/realtime` avec les événements
   d'OpenAI (`input_audio_buffer.append`, `input_audio_buffer.commit`,
   `conversation.item.input_audio_transcription.completed`). C'est le serveur
   qui coupe, donc tous les clients en profitent.

Proposition : 1 tout de suite, 2 une fois les routes ci-dessus en place.

## Règles communes

- **Audio reçu** : wav, ogg/opus, flac ou mp3 ; 16 kHz mono évite une
  conversion.
- **Audio rendu** : `wav` (défaut actuel) ou `opus`. Le défaut d'OpenAI est
  `mp3` : la machine sait l'écrire, mais le service ne le propose pas encore.
- **Erreurs** : `{"error": {"message", "type", "code"}}` et un code HTTP juste.
  Une étape qui échoue n'est jamais passée sous silence.
- **Clé** : `Authorization: Bearer <clé>`, facultative. Sans clé configurée,
  l'accès reste libre sur le réseau local, comme aujourd'hui.
- **Pages web** : les requêtes avec un en-tête `Origin` sont refusées, sauf
  celles des adresses autorisées (le panneau).
- **File d'attente** : un calcul à la fois par modèle ; les autres attendent.
- **Compatibilité** : on ajoute des champs, on n'en change pas le sens.
