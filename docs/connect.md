# Connecting a program

MoaWee doesn't depend on any one program: it speaks the OpenAI API, which many
already know.

## What to give the program

| Setting | Value |
|---|---|
| Address (base URL) | `http://<machine>:8884/v1`, for instance `http://orangepizero3w.local:8884/v1` |
| API key | anything, as long as [no key](security.md#keys-for-programs) was made on the server |
| Model | a name or a role from the table below |

| To | Role | Or a model, for instance |
|---|---|---|
| transcribe speech | `transcription` | `cohere-transcribe-2.0-nano` |
| translate into English | `traduction:en` (`:fr`, `:de`, `:ja`…) | `plamo-3-translate` |
| chat | `discussion` | `lfm3-1.7b`, `qwen3.5-2b` |
| read aloud | `voix` | `piper` |

The French role names come from the first version and stay valid. With a role,
the server chooses the model; `GET /v1/models` lists everything it has. The
names some programs always send, such as `whisper-1` or `tts-1`, are understood.

A first try, from a terminal:

    curl http://<machine>:8884/v1/chat/completions -H "Content-Type: application/json" -d '{"model": "traduction:en", "messages": [{"role": "user", "content": "Le jardin est calme."}]}'

What was tried for real is Handy, below, and MoaWee's own app. Other programs
should work wherever they let you change the server's address; none has been
checked one by one.

The full format is in [FORMAT.md](../FORMAT.md), and what version 2 adds in
[spec-v2.md](spec-v2.md). When something is refused, the error says why, with a
`code` that does not change from one version to the next.

## Handy

MoaWee's first client is
[our version of Handy](https://github.com/ArthurReboulSalze/Handy), the
dictation app by [cjpais](https://github.com/cjpais/Handy).
**[Download it](https://github.com/ArthurReboulSalze/Handy/releases/latest)**
(MoaWee is in it since v0.10.4, 25 December 2026):

| System | Download |
|---|---|
| Windows, x64 and ARM64 | yes, not signed: Windows may warn before installing. x64 is the one used every day |
| Linux, x86-64 and ARM64 | yes, not signed; not tried by hand |
| macOS, Apple Silicon (M1 and later) and Intel | yes, not signed: macOS may refuse to open it until you allow it in its Privacy & Security settings; not tried by hand |

Or [build it from its source](https://github.com/ArthurReboulSalze/Handy/blob/main/BUILD.md).
MoaWee is off in Handy until you turn it on, on its Models page, and give the
server's address. With it:

- dictation is transcribed by the server, while you speak;
- the text can then be translated by PLaMo or rephrased by a chat model;
- when the server runs out of memory, Handy explains it in the user's language.

Handy does not send a key yet: once a key is made on the server, it can no
longer connect.

## Dictating while you speak

A program can send the sound as it is recorded, to
`/moawee/v1/transcriptions`. The server cuts it where the speaker pauses, sends
each passage's text at once, and a preview of the sentence being spoken. When
you stop, most of the work is done: [how fast](performance.md#listening-while-you-speak).

The routes and the events:
[Speech to text while speaking](spec-v2.md#speech-to-text-while-speaking).

## Several models in one request

One call to `/v1/pipeline` runs several models in a row and sends each step as
soon as it is ready:

| You want | You send |
|---|---|
| a dictation | `file`, `language` |
| a translated dictation | `file`, `translate_to=en` |
| a spoken translation | `file`, `translate_to=en`, `speak=true`, `stream=true` |
| a voice conversation | `file`, `prompt`, `speak=true`, `stream=true` |

For instance, a recording in French, translated and read aloud in English:

    curl -N http://<machine>:8884/v1/pipeline -F file=@recording.wav -F language=fr -F translate_to=en -F speak=true -F stream=true

Every field and event:
[`/v1/pipeline`](../FORMAT.md#v1pipeline-everything-in-one-call). How long each
chain takes: [Performance](performance.md#several-models-in-a-row).

## Models of other programs

A channel can also use the models of a program you already run. In the
administration page, under **Connections**, add its address: its models join
the others, and your programs find them at MoaWee's address.

| Program | Brings | State |
|---|---|---|
| LM Studio, or any OpenAI-compatible server | chat, translation | LM Studio's list of models read on Windows; no answer asked of one yet |
| VoiceStudio | speech, dictation, sound effects | written, **not tried with the real program** |
| WanGP | pictures, videos, music, sounds | written, **not tried with the real program** |
| FreeVideo | videos, pictures | written, **not tried with the real program** |

The last three are tested against programs that imitate them.

- MoaWee guesses each model's channel from its name. Move one that was put in
  the wrong place, and hide those you don't want offered.
- The program keeps managing its own memory: Lock and Keep warm do not apply.
- The address has to be on this machine or your home network. A public one is
  refused unless you say that you want it, since what you say and write would
  leave your home.

The rules in full: [Connections](spec-v2.md#connections).
