# Format d'échange de MoaWee

**Version 1.** Réalisée par `pipeline/passerelle.py` et testée depuis le PC avec
les vrais modèles le 20/12/2026. **Pas encore installée sur la machine**, qui
utilise toujours l'ancien `pipeline.py`.

## Principe

1. **Une seule adresse** : `http://<machine>:8884/v1`. Le programme client ne
   connaît ni les autres ports, ni les modèles.
2. **Le format d'OpenAI quand il existe.** Beaucoup de programmes le parlent
   déjà : il suffit d'y entrer l'adresse de MoaWee.
3. **Une seule route en plus**, `/v1/pipeline`, pour ce que ce format ne
   prévoit pas : enchaîner plusieurs modèles en un seul appel.
4. **Deux modes partout** : en une fois (défaut), ou en flux.

## Les routes

| Route | Rôle | En une fois | En flux |
|---|---|---|---|
| `GET /v1/models` | lister les modèles | JSON | – |
| `POST /v1/audio/transcriptions` | voix → texte | JSON `{"text"}`, ou texte brut avec `response_format=text` | `stream=true` |
| `POST /v1/chat/completions` | discuter, traduire | JSON | `stream: true` |
| `POST /v1/audio/speech` | texte → voix | fichier audio | `stream_format: "sse"` |
| `POST /v1/pipeline` | tout enchaîner | JSON | `stream=true` |

Le modèle de transcription rend son texte d'un coup : son flux ne contient
qu'un seul morceau. Sans `language`, il suppose du français.

`POST /v1/speak/stream` (8880), le flux de voix actuel, est un format maison.
Il reste en service pour le panneau tant que celui-ci l'utilise.

## Les modèles

Le client nomme soit un **modèle** de la liste `GET /v1/models`, soit un
**rôle**, et la machine choisit alors le modèle qui le remplit.

| Modèle | Usage |
|---|---|
| `plamo-3-translate` | traduction seulement, avec une consigne à son format |
| `lfm3-1.7b`, `qwen3.5-2b` | suivent une consigne libre : reformuler, résumer, discuter, traduire aussi |
| `ministral-3-3b`, `gemma-4-e2b` | gros modèles de discussion, marqués `"lourd": true` dans la liste |

Chaque modèle de texte porte dans la liste son `role` (`traduction` ou
`discussion`) et `memoire_mo`, la mémoire qu'il lui faut au chargement.

Un modèle **lourd** ne tient pas avec la transcription et la voix : il se charge
seul, et les arrête le temps de servir. La première demande de transcription ou
de voix le décharge et les recharge (une vingtaine de secondes). Il convient à
une discussion seule, pas au post-traitement d'une dictée : Handy ne les propose
pas.

**Un seul modèle de texte tient en mémoire**, et un modèle lourd n'y tient
qu'avec le système. Demander l'autre le charge à la
place du premier : la première réponse après un changement prend le temps du
chargement (quelques secondes à quelques dizaines selon la taille), les
suivantes sont immédiates. Les demandes de texte passent une par une.

Les rôles :

| `model` | Rôle |
|---|---|
| `transcription` | voix → texte |
| `discussion` | petit LLM |
| `traduction:en` | traduction vers l'anglais (`:fr`, `:de`, `:ja`…) |
| `voix` | texte → voix |

La langue dans le nom (`traduction:en`) permet de traduire depuis n'importe
quel programme, même s'il n'a qu'une case « modèle ». Les noms que certains
programmes envoient d'office (`whisper-1`, `tts-1`…) sont acceptés comme
`transcription` et `voix`, et les voix d'OpenAI (`alloy`…) donnent la voix par
défaut. Tout autre nom inconnu est refusé.

Avec `traduction:xx`, le texte traduit est le dernier message `user`. Les
messages `system` sont ignorés : le modèle de traduction ne suit pas de
consigne. Une langue qu'il ne connaît pas est refusée : sans ce contrôle, il
rendrait le texte d'origine sans le dire.

Le modèle de traduction attend un format bien à lui (PFML3). Deux façons de
lui parler, au choix :

- **Simple** : `traduction:en` et le texte seul ; le serveur écrit le format.
- **À la main** : `traduction` (ou `plamo-3-translate`) et un seul message
  `user` qui contient la consigne PFML3 complète, langue comprise. C'est ce
  qu'envoie Handy avec un prompt PLaMo.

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

| Champ | Sens |
|---|---|
| `file` | audio à transcrire |
| `text` | texte de départ, à la place de `file` |
| `language` | langue parlée (`fr`) |
| `clean` | enlever hésitations et répétitions |
| `prompt` | consigne pour le modèle de discussion |
| `translate_to` | traduire le résultat, après `prompt` s'il est donné ; toujours avec le modèle de traduction |
| `speak` | lire le résultat à voix haute (`true`, ou un nom de voix) ; sans nom, la voix suit la langue du résultat |
| `stream` | recevoir chaque étape dès qu'elle est prête |

**En une fois** : `{"text", "result", "timing"}`, plus
`"audio": {"format", "data"}` (base64) si `speak` est demandé, et `"truncated": true` si
un modèle a atteint sa longueur maximale. Si une étape échoue, la réponse
contient `error`, mais aussi `text` et `result` s'ils étaient déjà prêts.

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

Pas encore tranché. Handy envoie des tranches de 2 s au plus, comme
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

Proposition : 1 tout de suite dans Handy, 2 ensuite dans la passerelle.

## Règles communes

- **Audio reçu** : wav, ogg/opus, flac ou mp3 ; 16 kHz mono évite une
  conversion.
- **Audio rendu** : `mp3` (défaut, comme OpenAI), `wav` ou `opus`.
- **Erreurs** : `{"error": {"message", "type", "code"}}` et un code HTTP juste.
  Une étape qui échoue n'est jamais passée sous silence.
- **Clé** : `Authorization: Bearer <clé>`, à choisir avec `MOAWEE_CLE`. Sans
  elle, l'accès reste libre sur le réseau local. Handy n'envoie pas encore de
  clé : en mettre une l'empêcherait de se connecter.
- **Pages web** : les requêtes avec un en-tête `Origin` sont refusées, sauf
  celles des adresses listées dans `MOAWEE_ORIGINES`.
- **File d'attente** : un calcul à la fois par modèle ; les autres attendent.
- **Mémoire** : un modèle qui ne tient pas dans la mémoire libre est refusé avec
  le code `insufficient_memory` et une explication, au lieu de saturer la
  machine. Les décisions suivent la mémoire réelle : sur une machine de plus de
  4 Go, aucun modèle n'a besoin d'être chargé seul.
- **Compatibilité** : on ajoute des champs, on n'en change pas le sens.
