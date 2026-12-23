# MoaWee's exchange format

**Version 1.** Served by `pipeline/passerelle.py`, in service on the machine
and used by Handy. Version 2 is in [docs/spec-v2.md](docs/spec-v2.md): it adds
channels, live dictation, jobs and more, and changes nothing below. The French
identifiers of this page (`traduction`, `memoire_mo`, `lourd`…) stay accepted
and stay in the answers.

## Principles

1. **One address**: `http://<machine>:8884/v1`. The client program knows
   neither the other ports nor the models.
2. **OpenAI's format where it exists.** Many programs speak it already: it is
   enough to give them MoaWee's address.
3. **One route more**, `/v1/pipeline`, for what that format does not provide:
   chaining several models in one call.
4. **Two modes everywhere**: at once (default), or streamed.

## Routes

| Route | Does | At once | Streamed |
|---|---|---|---|
| `GET /v1/models` | lists the models | JSON | – |
| `POST /v1/audio/transcriptions` | speech → text | JSON `{"text"}`, or plain text with `response_format=text` | `stream=true` |
| `POST /v1/chat/completions` | chat, translate | JSON | `stream: true` |
| `POST /v1/audio/speech` | text → speech | audio file | `stream_format: "sse"` |
| `POST /v1/pipeline` | chains all of it | JSON | `stream=true` |

The speech to text model gives its text in one piece: its stream holds a
single one. Without `language`, it assumes French.

`POST /v1/speak/stream` (8880), the older speech stream, is a format of our
own. Nothing in this repository uses it any more: prefer `/v1/audio/speech`
with `stream_format: "sse"`.

## Models

The client names either a **model** of the `GET /v1/models` list, or a
**role**, and the machine then chooses the model that fills it.

| Model | Use |
|---|---|
| `plamo-3-translate` | translation only, with an instruction in its own format |
| `lfm3-1.7b`, `qwen3.5-2b` | follow a free instruction: rephrase, summarise, chat, translate too |
| `ministral-3-3b`, `gemma-4-e2b` | large chat models, marked `"lourd": true` (heavy) in the list |

In the list, each text model has its `role` (`traduction` or `discussion`)
and `memoire_mo`, the memory it needs to load, in MB.

A **heavy** model does not fit next to the transcription and the voice: it
loads alone, and stops them while it serves. The first request for speech
unloads it and loads them again (about twenty seconds). It suits a chat on its
own, not the post-processing of a dictation: Handy does not offer them.

**What fits stays loaded.** Where the gateway starts the engines itself, it
keeps as many models in memory as the machine takes. Where they are systemd
services, one text model is in memory at a time: asking for the other loads it
in place of the first. The first answer after a change takes the time of the
loading (a few seconds to a few tens, by size), the next ones are immediate.
Text requests go one by one.

Roles:

| `model` | Role |
|---|---|
| `transcription` | speech → text |
| `discussion` | small chat model |
| `traduction:en` | translation into English (`:fr`, `:de`, `:ja`…) |
| `voix` | text → speech |

The language in the name (`traduction:en`) makes it possible to translate from
any program, even one that only has a "model" box. The names some programs
always send (`whisper-1`, `tts-1`…) are accepted as `transcription` and `voix`,
and OpenAI's voices (`alloy`…) give the default voice. Any other unknown name
is refused.

With `traduction:xx`, the text to translate is the last `user` message.
`system` messages are ignored: the translation model follows no instruction. A
language it does not know is refused: without that check, it would give the
original text back and say nothing.

The translation model expects a format of its own (PFML3). Two ways to talk to
it:

- **Simple**: `traduction:en` and the text alone; the server writes the format.
- **By hand**: `traduction` (or `plamo-3-translate`) and a single `user`
  message holding the whole PFML3 instruction, language included. This is what
  Handy sends with a PLaMo prompt.

## Streams

Always the same carrier: `text/event-stream` (SSE), one `data: {json}` line per
event.

| Route | Events |
|---|---|
| `chat/completions` | OpenAI's chunks, then `data: [DONE]` |
| `audio/transcriptions` | `transcript.text.delta`, then `transcript.text.done` |
| `audio/speech` | `speech.audio.delta` (audio in base64), then `speech.audio.done` |

## `/v1/pipeline`: everything in one call

Input in `multipart/form-data`.

| Field | Meaning |
|---|---|
| `file` | audio to transcribe |
| `text` | text to start from, instead of `file` |
| `language` | language spoken (`fr`) |
| `clean` | remove hesitations and repetitions |
| `prompt` | instruction for the chat model |
| `translate_to` | translate the result, after `prompt` if given; always with the translation model |
| `speak` | read the result aloud (`true`, or the name of a voice); without a name, the voice follows the language of the result |
| `stream` | receive each step as soon as it is ready |

**At once**: `{"text", "result", "timing"}`, plus `"audio": {"format", "data"}`
(base64) if `speak` is asked for, and `"truncated": true` if a model reached its
maximum length. If a step fails, the answer holds `error`, and also `text` and
`result` if they were ready.

**Streamed**, in this order, only for the steps asked for:

| Event | Content |
|---|---|
| `transcript.text.done` | `text`: the transcription |
| `result.delta` | `delta`: a piece of the result |
| `result.done` | `text`: the whole result |
| `speech.audio.delta` | `audio`: one sentence read aloud, a complete Ogg/Opus file in base64 |
| `pipeline.done` | `timing` |
| `error` | `error`: a step failed; the steps already received stay valid |

Examples:

- **Dictation**: `file`, `language`
- **Translated dictation**: `file`, `translate_to=en`
- **Spoken translation**: `file`, `translate_to=en`, `speak=true`, `stream=true`
- **Voice conversation**: `file`, `prompt`, `speak=true`, `stream=true`

## Sending the voice while speaking

See "Speech to text while speaking" in [docs/spec-v2.md](docs/spec-v2.md): the
server cuts at the pauses, so every client gets the same quality. Cutting a
recording anywhere, every two seconds for instance, loses words and sentences
that the same audio sent whole keeps.

## Rules everywhere

- **Audio received**: wav, ogg/opus, flac or mp3; 16 kHz mono saves a
  conversion.
- **Audio given**: `mp3` (default, as OpenAI), `wav` or `opus`.
- **Errors**: `{"error": {"message", "type", "code"}}` and the right HTTP
  status. A step that fails is never passed over in silence. Programs rely on
  `code`, which does not change; `message` is for people and may.
- **Key**: `Authorization: Bearer <key>`, chosen with `MOAWEE_CLE`. Without it,
  access stays free on the local network. Handy does not send a key yet:
  setting one would keep it from connecting.
- **Web pages**: requests with an `Origin` header are refused, except those of
  the addresses listed in `MOAWEE_ORIGINES`.
- **Queue**: one computation at a time per model; the others wait.
- **Memory**: a model that does not fit in the free memory is refused with the
  code `insufficient_memory` and an explanation, instead of filling the
  machine. Decisions follow the real memory: on a machine with more than 4 GB,
  no model has to be loaded alone.
- **Compatibility**: fields are added, never given another meaning.
