<p align="center">
  <img src="assets/logo/icon-light-rounded.svg" alt="MoaWee logo" width="150">
</p>

<h1 align="center">MoaWee</h1>

<p align="center"><b>Tiny AI server</b><br>It listens, translates, chats and speaks, on a 4 GB board.</p>

<p align="center">
  <img src="https://img.shields.io/badge/server-Linux%20ARM64-1F2126?logo=linux&logoColor=white" alt="Server: Linux ARM64">
  <img src="https://img.shields.io/badge/board-Orange%20Pi%20Zero%203W-E55875" alt="Board: Orange Pi Zero 3W">
  <img src="https://img.shields.io/badge/API-OpenAI%20compatible-1F2126" alt="API: OpenAI compatible">
  <img src="https://img.shields.io/badge/Python-3.9-1F2126?logo=python&logoColor=white" alt="Python 3.9">
  <img src="https://img.shields.io/badge/desktop%20app-Rust%20%2B%20Tauri-1F2126?logo=rust&logoColor=white" alt="Desktop app: Rust and Tauri">
</p>

MoaWee is a self-hosted model server: speech-to-text, translation, chat and
text-to-speech behind a single OpenAI-compatible address, on your own network.
It runs on an Orange Pi Zero 3W: 8 small Cortex-A55 cores, 4 GB of RAM, no GPU.
Only Linux on ARM64 is supported for now.

**Three models stay loaded at the same time:** one listens, one translates or
chats, one speaks, each on the number of cores weighed for it on this board.
The question behind it: how far can such a small computer go?

## Three models at once

| Role | Model | Memory | Cores |
|---|---|---|---|
| Listen | Cohere Transcribe 2.0 Nano | 445 MB | all |
| Translate | PLaMo 3 Translate 0.8B | 707 MB | 2 |
| Speak | Piper, voice `jessica` | 431 MB | all |
| Chat, instead of translating | LFM3 1.7B | 1.4 GB | 2 to write, all to read |

Listening, translating and speaking together leave 1.9 GB free. The translator
and the chat model take turns: the gateway loads the one a request asks for. A
big chat model (Gemma 4 E2B, Ministral 3 3B) loads alone, and transcription and
speech come back on the next request that needs them.

Cores were weighed one by one: writing text is limited by memory, not by
computing. LFM3 writes 6.4 tokens/s on 1 core, **8.6 on 2**, and 7.5 on 8.
`TRANSCRIBE_THREADS`, `VOIX_THREADS` and `CHAT_THREADS` retune them for another
board.

Asked at the same moment, the three share the 8 cores: they finish in 12.2 s,
against 10.5 s one after the other. The gain is elsewhere: no request waits for
a model to load, and a chain overlaps its steps, reading one sentence aloud
while the next is being written.

## Speed

Measured on the board on 2026-12-21, median of 3. Transcription runs at
**3.4× real time** (17.9 s of audio in 5.3 s), speech at **6.6×** (11.3 s in 1.7 s).

| Text model | Writes (tokens/s) | Reads (tokens/s) | Translates two sentences |
|---|---|---|---|
| PLaMo 3 Translate 0.8B | 18.5 | 54 | 2.9 s |
| LFM3 1.7B | 8.7 | 61 | 5.3 s |
| Qwen3.5 2B | 6.9 | 51 | 5.9 s |
| Gemma 4 E2B ¹ | 5.9 | 98 | 6.7 s |
| Ministral 3 3B ¹ | 3.9 | 29 | 10.8 s |

¹ Loads alone (3.0 and 2.8 GB).

## What you can chain

One call to `/v1/pipeline` ([FORMAT.md](FORMAT.md)) runs several models in a
row and streams each step. For a short sentence, models loaded:

| Path | First result |
|---|---|
| speech → text | 1 s |
| speech → text → translation | 2 s |
| speech → text → translation → speech | 3 s to the first spoken word |
| speech → text → chat → speech | 1 s to the first word, 7 to 12 s to the first spoken sentence |

Typed chat is streamed and can be read aloud too. From a cold start, the first
translation chain takes 22 s.

## Two interfaces

Both are in French for now. The gateway (`pipeline`, port 8884) serves every
model from one address; each model is its own service (`transcription` 8882,
`plamo` 8881, `chat` 8883, `voix` 8880).

- **Web panel** (`panneau`), at `https://orangepizero3w.local:8890`: the
  server's administration page, from any browser on the network. One page
  shows the machine (memory, swap, temperature, load) and the four channels:
  start and stop each one, lock it or keep it warm, and choose its model.
  It is also where a channel is connected to another program's API, such as
  LM Studio.
- **Desktop app**, in [`interface/`](interface), written in Rust with
  [Tauri](https://tauri.app/): everything you use MoaWee for, chat, dictation,
  translation and text-to-speech. Hold the microphone button to talk, or tap it
  to lock it and tap again to stop. In Chat you talk to a character whose
  personality you write and save; it can answer aloud, with the text hidden
  if you only want to listen. Options a model has no room for are greyed out.

The app calls the gateway (port 8884) for models and the panel's API (port 8890,
HTTPS) for services. The panel's certificate is checked against the system's
trusted authorities, so the authority described in
[Panel over HTTPS](#panel-over-https) must be installed on the computer. Only a
server on the local network is supported for now.

Build and run it on the computer, not on the server (Windows; needs
[Rust](https://rustup.rs/)):

    cd interface
    cargo build --release
    .\target\release\moawee-interface.exe

## Without systemd

On a phone under Termux, or any machine without services, the gateway starts
and stops the engines itself. Put `pipeline/`, `panneau/`, `catalogue/`,
`transcription/` and `voix/` side by side, the models under the home folder as
on the Orange Pi, then:

    MOAWEE_PILOTE=1 python pipeline/passerelle.py
    python panneau/serveur.py

Where the engines are, and how many threads or which cores they get, can be
said in `~/.config/moawee/machine.json` (see
[the interface](docs/spec-v2.md#driving-an-engine)). A warm channel is loaded
when the gateway starts; everything else when it is asked for.

## On Windows

The gateway and the administration page run on Windows and serve the models
of programs already installed, through connections (Python 3.9 or later,
nothing to install):

    python pipeline\passerelle.py
    python panneau\serveur.py

Open `http://127.0.0.1:8890`, add a connection (LM Studio answers at
`http://127.0.0.1:1234/v1` once its local server is on), and its models join
the chat and translation channels at `http://127.0.0.1:8884/v1`.

VoiceStudio, WanGP and FreeVideo can be connected the same way. They add
channels for pictures, videos, music and sound effects, which work as jobs:
start one, follow its progress, fetch the file. These three connections are
tested against programs that imitate them, not yet with the real ones. See
[docs/spec-v2.md](docs/spec-v2.md), "Jobs".

MoaWee can also run its own text engine there, llama.cpp's `llama-server`
(LM Studio comes with one, under `.lmstudio\extensions\backends`). Put the
model in `plamo\models` or `chat\models` of your user folder, give the place
of the program in `.config\moawee\machine.json`, and set `MOAWEE_PILOTE=1`:

    {"llama_server": "C:/path/to/llama-server.exe"}

Tried on 23 December 2026 with PLaMo 3 Translate 0.8B, on the processor
alone, 4 threads: loaded in 2.8 s, a sentence translated in 0.2 to 0.5 s,
708 MB of memory. MoaWee's own speech engines (dictation and voice) have not
been tried on Windows yet, nor has a graphics card.

## Connecting a program

MoaWee doesn't depend on any one program. In any program compatible with the
OpenAI API: address `http://orangepizero3w.local:8884/v1`, any key, and a model
among `transcription`, `voix`, `plamo-3-translate`, `lfm3-1.7b`… or a role such
as `traduction:en`.

[Our version of Handy](https://github.com/ArthurReboulSalze/Handy), the dictation
app by [cjpais](https://github.com/cjpais/Handy), is MoaWee's first client:

- dictation is transcribed by the server, streamed while you speak;
- the text can then be translated by PLaMo or rephrased by a chat model;
- when the server runs out of memory, Handy explains it in the user's language.

Traffic to the gateway isn't encrypted and the services have no password: keep
the server on your local network, don't expose it to the Internet.

## Roadmap

MoaWee is being standardised around four channels (speech to text, text to
speech, translation, chat) so that it runs on bigger machines and on Linux
x86-64 and Windows: see [the plan](docs/standardisation.md) and
[the target interface](docs/spec-v2.md).

- **Interfaces:** polish the web panel and the desktop app, and add screenshots
  here.
- **Other machines:** other boards, and a phone, each measured and tuned core by
  core.
- **Later:** small companion devices with an avatar, and a more advanced chatbot
  structure.

## Contents

Apart from `interface/`, the folders mirror the `orangepi` account's on the machine.

| Folder | On the machine |
|---|---|
| `transcription/`, `voix/`, `chat/`, `pipeline/`, `panneau/`, `catalogue/` | `~/` |
| `bin/` (`serviceictl`, `menu-pi`) | `~/.local/bin/` |
| `systemd/` | `~/.config/systemd/user/` |
| `interface/` | not on the machine: the desktop app |

Models, Python environments, `llama.cpp` and `.env` files aren't in the
repository. `voixctl`, `plamoctl`, `chatctl` and `transcriptionctl` are links
to `serviceictl`.

## Memory safety

At startup, transcription and the translator are loaded; speech loads on its
first request, then stays. Before each load, the gateway reads the machine's free memory and the model's
entry (`catalogue/models.json`, memory measured at the loading peak). If the model doesn't fit alongside transcription and speech, it unloads
them first; if it still doesn't fit, it refuses with an `insufficient_memory`
error instead of freezing the machine. As a last resort, the model services
have a memory cap (`MemoryMax`): the one that overflows is stopped on its own.
`chat.service` doesn't start on its own, and starting the translator or the
chat model by hand stops the other.

## Installing on a machine

The repository holds the code and the services, not the rest. Prepare first:

- `llama.cpp` built in `~/llama.cpp`;
- a Python environment in `~/transcription/venv` (`transcribe-cpp`, `numpy`,
  `soundfile`, `soxr`) and another in `~/piper/venv` for speech (Piper,
  `onnxruntime`, `numpy`, `soundfile`, `soxr`);
- the models in `~/transcription/models`, `~/plamo/models`, `~/chat/models`
  and `~/piper/voix`.

Then copy the folders to their place (table above) and run:

    systemctl --user daemon-reload
    systemctl --user enable --now transcription plamo pipeline

`voix` and `chat` stay disabled: the gateway loads them on demand.
`systemd/panneau.service` needs adapting (see Known issues).

## Panel password

The panel is open to the local network until you set a password, from the page
itself or on the machine. Each browser and the desktop app then ask for it
once, for 90 days. The machine keeps its hash in `~/.config/moawee/panel.json`,
never the password. A forgotten one is removed on the machine:

    python3 ~/panneau/serveur.py --password         # set or replace it
    python3 ~/panneau/serveur.py --reset-password   # remove it

## Several machines

Another machine at home that runs MoaWee, a phone for example, can serve some
of the models. The apps keep talking to the first one, which passes the
requests on. In the panel, under Machines:

1. On the machine the apps talk to: Add a machine. It shows a code, good for
   ten minutes. The panel needs a password first.
2. On the other one: Join another machine, and give that code.
3. Back on the first one: Use it there, next to each model to hand over. You
   choose what happens while the other machine is away: this one takes over, or
   the request is refused.

How it works, and the API behind it: [docs/network.md](docs/network.md).

## Panel over HTTPS

The panel is served over HTTPS, with a certificate signed by an authority of
this PC's own. The desktop app checks it too.

- `outils/certificats.py` creates the authority once (`~/.moawee/ca`; its key
  never leaves the PC) and the panel's certificate. It can only sign for
  `orangepizero3w.local` and `192.168.1.40`.
- The certificate and its key go in `~/panneau/tls/` on the machine (outside
  the repository).
- On each device that opens the panel, the authority is added to the trusted
  certificates. On Windows, for the current account:
  `certutil -user -addstore Root %USERPROFILE%\.moawee\ca\ca.crt`.
- The panel's certificate expires on 2029-03-24: run the script again with
  the same names, copy both files over, then restart `panneau`.

## Tests

    python -m unittest discover tests
    cargo test --manifest-path interface/Cargo.toml
    python tests/panel/run.py

The tests use fake services: no model or machine needed. The last one drives the
web panel in a real browser and needs Edge or Chrome, and Node 22 or later.

## Known issues

- Until a password is set, any device on the network can use the panel.
- `systemd/panneau.service` has the `/home/orangepi` path hard-coded.

## Logo

The logo is in [`assets/logo`](assets/logo): versions for light and dark
backgrounds (SVG and PNG), the symbol alone, and the app icon
(`icon.svg`, `icon-rounded.svg`, `icon-light-rounded.svg`, PNGs from 32 to 1024 px, `moawee.ico`).

## Model licenses

PLaMo is under the PLaMo Community License (free for personal, non-commercial
use). No model is distributed here: each keeps its own license, to read before
using it.
