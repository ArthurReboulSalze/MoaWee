# Architecture

One program receives every request and passes it to small programs, each holding
one model.

```mermaid
flowchart LR
    C[Programs: Handy, the app, any OpenAI client] -->|8884| G[Gateway<br>pipeline/]
    B[Browser, the app's Status page] -->|8890| P[Administration page<br>panneau/]
    P --> G
    G -->|8882| STT[Speech to text<br>transcription/]
    G -->|8880| TTS[Text to speech<br>voix/]
    G -->|8881| TR[Translation<br>llama.cpp]
    G -->|8883| LLM[Chat<br>llama.cpp]
    G --> X[Connected programs<br>LM Studio…]
    N[Other machines] -->|8885, encrypted| G
```

## The programs

| Program | Port | What it does |
|---|---|---|
| Gateway, `pipeline/passerelle.py` | 8884 | the only address clients know. Chooses the model, makes room for it, starts and stops the engines, streams the answers |
| Administration page, `panneau/serveur.py` | 8890 | the page and its API. Holds no state of the models: it asks the gateway |
| Speech to text, `transcription/server.py` | 8882 | transcribe.cpp |
| Text to speech, `voix/server.py` | 8880 | Piper or Kokoro, over onnxruntime |
| Translation, and Chat | 8881, 8883 | llama.cpp's own `llama-server` |
| Link between machines, `pipeline/network.py` | 8885 | part of the gateway; opens with the first machine added |

The gateway and the page use Python 3.9 and its standard library, nothing else.
The engines answer the machine itself only.

The apps for Windows and Android ([`interface/`](../interface)) share the same
pages and the same Rust. They call the gateway for the models and the page's API
for the status. They work with a server on the local network only.

## How a request travels

1. A program calls the gateway, naming a **model** (`lfm3-1.7b`) or a **role**
   (`traduction:en`).
2. The gateway checks where the call comes from, and the key if one was made.
3. It finds who serves that model: this machine, a
   [connected program](connect.md#models-of-other-programs), or
   [another machine](machines.md).
4. If the model is not loaded, it makes room and starts its engine.
5. The engine's answer is passed on as it is produced, not at the end.

`/v1/pipeline` does this for several models, and overlaps them: the first
sentence is read aloud while the next is being written.

## Channels and models

A **channel** is a kind of work: `stt`, `tts`, `translation`, `llm`, and
`image`, `video`, `music`, `sound` where a connected program serves them. Each
has one active model. Models, their files, their memory and their settings are
described in one place, [`catalogue/models.json`](../catalogue/models.json).

## Memory

**Nothing loads until it is asked for**, except the channels kept warm.

- Before each load, the gateway reads the machine's free memory and what the
  model needs, measured at the peak of its loading.
- If the model doesn't fit, others leave first: the quickest to load again
  first, those kept warm last, a locked one never.
- If it still doesn't fit, the request is refused with `insufficient_memory` and
  the figures, instead of freezing the machine.

As many models stay loaded as the memory takes; nothing is written for a given
size. On a 4 GB board that means three small ones, or one big chat model alone.
The states in detail:
[Keeping a model in memory](spec-v2.md#keeping-a-model-in-memory).

**Who starts the engines.** The gateway itself, as its own processes
(`MOAWEE_LAUNCHER=own`), or systemd, one service per engine, the older way. With
the first, the engines stop with the gateway.

## Where things are

### In the repository

| Folder | What | On the machine |
|---|---|---|
| `pipeline/` | the gateway | `~/pipeline/` |
| `panneau/` | the administration page | `~/panneau/` |
| `transcription/`, `voix/` | the speech engines | `~/transcription/`, `~/voix/` |
| `chat/` | the start script of the chat service, and two tools | `~/chat/` |
| `catalogue/` | the models, and the settings measured on known machines | `~/catalogue/` |
| `bin/` | `serviceictl` and `menu-pi` | `~/.local/bin/` |
| `systemd/` | the services | `~/.config/systemd/user/` |
| `interface/` | the desktop app, and in `android/` the phone's | not on the machine |
| `outils/` | certificates, and the measure of live dictation | not needed there |
| `tests/` | [the tests](development.md#tests) | not needed there |

`voixctl`, `plamoctl`, `chatctl` and `transcriptionctl` are links to
`serviceictl`.

### Not in the repository

Models, Python environments, `llama.cpp`, `.env` files, certificates.

| On the machine | What |
|---|---|
| `~/chat/models`, `~/plamo/models`, `~/transcription/models`, `~/piper/voix`, `~/kokoro/models` | the models |
| `~/llama.cpp`, `~/transcription/venv`, `~/piper/venv` | the engines |
| `~/.config/moawee/` | what this machine keeps: channel states, connections, measures, keys, the page's password (hashed), its network |
| `~/panneau/tls/` | the page's certificate and its key |

`MOAWEE_HOME` moves the models and the engines to another folder; the settings
stay in `~/.config/moawee`.

## Settings

Environment variables, read when the gateway starts:
[Settings of a machine](spec-v2.md#settings-of-a-machine). The page has its own:
`MOAWEE_PANEL_HOST`, `MOAWEE_PANEL_PORT`, and `MOAWEE_PASSERELLE` for a gateway
that is elsewhere.

`~/.config/moawee/machine.json`, optional, says where an engine is and imposes
threads or cores: [Driving an engine](spec-v2.md#driving-an-engine).
