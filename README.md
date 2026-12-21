<p align="center">
  <img src="assets/logo/icon-rounded.svg" alt="MoaWee logo" width="160">
</p>

<h1 align="center">MoaWee</h1>

<p align="center"><b>Tiny AI server</b></p>

<p align="center">It listens, translates, chats and speaks, on a 4 GB board.</p>

MoaWee is a self-hosted model server: speech-to-text, translation, chat and
text-to-speech behind a single OpenAI-compatible address, on your own network.
It runs on an Orange Pi Zero 3W: 8 small Cortex-A55 cores, 4 GB of RAM, no GPU.

**Three models stay loaded at the same time:** one listens, one translates or
chats, one speaks. Every service has its own number of cores, weighed one by one
on this board, so the three can work side by side. The question behind it: how
far can such a small computer go?

## Three models at once

| Loaded together | Model | Memory |
|---|---|---|
| Listen | Cohere Transcribe 2.0 Nano | 445 MB |
| Translate | PLaMo 3 Translate 0.8B | 707 MB |
| Speak | Piper, voice `jessica` | 431 MB |
| Still free | | 1.9 GB |

A small chat model (LFM3 1.7B, 1.4 GB) fits in the translator's place, with
transcription and speech still loaded. The translator and the chat model take
turns: the gateway loads the one a request asks for.

Given at the same moment 19.7 s of speech to transcribe, two sentences to
translate and 10 s of audio to speak, the three finish within 12.2 s. One after
the other, they take 10.5 s. They share the same 8 cores, so running together
doesn't make each task faster; what it brings is that no request waits for a
model to load, and that a chain overlaps its steps: speech reads the first
sentence while the next one is still being written.

### Translation: fast or big

Translation has two paths, and MoaWee balances memory between them.

| Translator | Two sentences (31 to 36 tokens) | With transcription and speech |
|---|---|---|
| PLaMo 3 Translate 0.8B | 2.9 s | yes |
| LFM3 1.7B | 5.3 s | yes |
| Qwen3.5 2B | 5.9 s | yes |
| Gemma 4 E2B | 6.7 s | no: loads alone |
| Ministral 3 3B | 10.8 s | no: loads alone |

A big model (Gemma, Ministral) needs the memory of all three and loads alone:
transcription and speech stop, then come back on the first request that needs
them, in its place. Fine for a long chat or a careful translation, not for
dictation.

## What you can chain

One call is enough to run several models in a row (`/v1/pipeline`, described in
[FORMAT.md](FORMAT.md)), with each step streamed as soon as it is ready.

| You | The path | On the board |
|---|---|---|
| Speak | speech → text | about 1 s |
| Speak, read it in another language | speech → text → translation | about 2 s |
| Speak, hear it in another language | speech → text → translation → speech | first spoken word after about 3 s |
| Ask aloud, hear the answer | speech → text → chat → speech | first words after about 1 s, first spoken sentence after 7 to 12 s |
| Type to chat | text → chat | streamed, optionally read aloud |

Measured over the local network with a short sentence (3 to 4 s of speech, from
a synthetic voice), French to English, with the models already loaded. The chat
model was LFM3 1.7B. Loading takes longer the first time: 22 s for the whole
translation chain from a cold start, and about 12 s more when the translator
has to replace a chat model in memory.

## Speed

Measured on the board on 2026-12-21, median of 3 runs, other models unloaded
unless stated.

| Task | Time | Speed |
|---|---|---|
| Transcribe 3.4 s / 8.9 s / 17.9 s of audio | 1.0 s / 2.5 s / 5.3 s | 3.4× real time |
| Speak 11.3 s of audio | 1.7 s | 6.6× real time |

Text models, reading a prompt of about 170 tokens and writing 96:

| Model | Reads | Writes | First word | Memory |
|---|---|---|---|---|
| PLaMo 3 Translate 0.8B | 54 tokens/s | 18.5 tokens/s | under 1.5 s | 0.7 GB |
| LFM3 1.7B | 61 tokens/s | 8.7 tokens/s | 2.9 s | 1.4 GB |
| Qwen3.5 2B | 51 tokens/s | 6.9 tokens/s | 3.3 s | 1.8 GB |
| Gemma 4 E2B | 98 tokens/s | 5.9 tokens/s | 1.7 s | 3.0 GB |
| Ministral 3 3B | 29 tokens/s | 3.9 tokens/s | 5.4 s | 2.8 GB |

PLaMo was measured on a 68-token text, with transcription loaded beside it.

### Weighed core by core

More threads isn't always faster on a small board: writing an answer is limited
by memory, not by computing, and the models slow each other down. LFM3 1.7B
writes 6.4 tokens/s on 1 core, **8.6 on 2**, 7.9 on 4 or 6, and 7.5 on 8. Each
service got the setting that measured best.

| Service | Cores | Why |
|---|---|---|
| Transcription | all | 17.9 s of audio in 5.3 s, against 7.0 s with 4 cores |
| Speech | all | the fastest, even while a text model is writing |
| PLaMo (translation) | 2 | more gain nothing and slow transcription down |
| Chat, reading the prompt | all | more cores, faster |
| Chat, writing the answer | 2 (Ministral: 6) | more cores, slower |

The right numbers depend on the machine. `TRANSCRIBE_THREADS`, `VOIX_THREADS`
and `CHAT_THREADS` (writing) change them, so another board can be measured and
tuned the same way.

## The four roles

| Role | Service | Port | Default model |
|---|---|---|---|
| Listen (speech → text) | `transcription` | 8882 | Cohere Transcribe 2.0 Nano |
| Translate | `plamo` | 8881 (local) | PLaMo 3 Translate 0.8B |
| Chat | `chat` | 8883 (local) | LFM3 1.7B |
| Speak (text → speech) | `voix` | 8880 | Piper, voice `jessica` |

Two more services complete them: `pipeline` (8884), the gateway that serves
everything from one address, and `panneau` (8890), the web panel.

## Two interfaces

Both are in French for now.

- **Web panel**, at `https://orangepizero3w.local:8890`: services, translation
  and memory monitor, from any browser on the network.
- **Desktop app**, in [`interface/`](interface), written in Rust with
  [Tauri](https://tauri.app/): service control, chat, dictation, translation and
  text-to-speech. The web panel's Chat view is greyed out and points to it.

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
| `transcription/`, `voix/`, `chat/`, `pipeline/`, `panneau/` | `~/` |
| `bin/` (`serviceictl`, `menu-pi`) | `~/.local/bin/` |
| `systemd/` | `~/.config/systemd/user/` |
| `interface/` | not on the machine: the desktop app |

Models, Python environments, `llama.cpp` and `.env` files aren't in the
repository. `voixctl`, `plamoctl`, `chatctl` and `transcriptionctl` are links
to `serviceictl`.

## One text model at a time

The machine doesn't have the memory to keep the translator and a chat model
loaded together. The gateway loads the one asked for and unloads the other.
Speech loads only on its first request. A large model (Ministral, Gemma) loads
alone: transcription and speech stop, then come back on the first request that
needs them. The model picker in the desktop app's Chat view goes through the
gateway too.

Before each load, the gateway reads the machine's free memory and the model's
entry (`CATALOGUE` in `pipeline/passerelle.py`, memory measured at the loading
peak). If the model doesn't fit alongside transcription and speech, it unloads
them first; if it still doesn't fit, it refuses with an `insufficient_memory`
error instead of freezing the machine. As a last resort, the model services
have a memory cap (`MemoryMax`): the one that overflows is stopped on its own.
At startup only the translator is loaded; `chat.service` doesn't start on its
own, and starting one of the two by hand stops the other.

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

## Panel over HTTPS

Browsers only allow the microphone on a secure page, so the panel is served
over HTTPS, with a certificate signed by an authority of this PC's own.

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

The tests use fake services: no model or machine needed.

## Known issues

- The panel has no password: any device on the network can start or stop the
  services.
- `systemd/transcription.service` says `127.0.0.1` in its description, while
  the service listens on the whole local network.
- `systemd/panneau.service` has the `/home/orangepi` path hard-coded.

## Logo

The logo is in [`assets/logo`](assets/logo): versions for light and dark
backgrounds (SVG and PNG), the symbol alone, and the app icon
(`icon.svg`, `icon-rounded.svg`, PNGs from 32 to 1024 px, `moawee.ico`).

## Model licenses

PLaMo is under the PLaMo Community License (free for personal, non-commercial
use). No model is distributed here: each keeps its own license, to read before
using it.
