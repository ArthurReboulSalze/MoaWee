<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/logo-on-dark.svg">
    <img src="assets/logo/logo-light.svg" alt="MoaWee" width="220">
  </picture>
</p>

# MoaWee

**A small AI server for your home: it listens, translates, chats and speaks, on a 4 GB machine.**

MoaWee is a self-hosted model server (speech-to-text, translation, chat, text-to-speech)
behind a single OpenAI-compatible address. It is built to run on a 4 GB Orange Pi Zero 3W.
Its first client is [this fork of Handy](https://github.com/ArthurReboulSalze/Handy).

## The four roles

| Role | Service | Port | Default model |
|---|---|---|---|
| Listen (speech → text) | `transcription` | 8882 | Cohere Transcribe 2.0 Nano |
| Translate | `plamo` | 8881 (local) | PLaMo 3 Translate 0.8B |
| Chat | `chat` | 8883 (local) | LFM3 1.7B |
| Speak (text → speech) | `voix` | 8880 | Piper, voice `jessica` |

Two more services complete them: `pipeline` (8884), the gateway that serves
everything from one address, and `panneau` (8890), the web panel, at
`https://orangepizero3w.local:8890`.

MoaWee doesn't depend on any one program: anything that speaks the OpenAI API
can use it. The exchange format is described in [FORMAT.md](FORMAT.md).

## The desktop app

[`interface/`](interface) is MoaWee's own desktop client, written in Rust with
[Tauri](https://tauri.app/). Its interface is in French, like the web panel's.

- **State**: services, memory, temperature; start, stop, restart, enable at boot.
- **Chat** with any chat model on the server, streamed and optionally read aloud.
  The web panel's Chat view is greyed out and points here.
- **Dictation**, **translation** and **text-to-speech**.
- **Settings**: the server's name or IP address (`orangepizero3w.local` by default).

It calls the gateway (port 8884) for models and the panel's API (port 8890, HTTPS)
for services. The panel's certificate is checked against the system's trusted
authorities, so the authority described below must be installed on the computer.
Only a server on the local network is supported for now.

Build and run it on the computer, not on the server (Windows; needs
[Rust](https://rustup.rs/)):

    cd interface
    cargo build --release
    .\target\release\moawee-interface.exe

## With Handy

[Our version of Handy](https://github.com/ArthurReboulSalze/Handy), the dictation
app by [cjpais](https://github.com/cjpais/Handy), is MoaWee's first client:

- dictation is transcribed by the server, streamed while you speak;
- the text can then be translated by PLaMo or rephrased by a chat model;
- when the server runs out of memory, Handy explains it in the user's language.

Current machine: an Orange Pi Zero 3W (4 GB of RAM), on the local network
only. Traffic isn't encrypted and the services have no password: don't expose
them to the Internet.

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

## Cores and speed

Measured on the Orange Pi Zero 3W (8 Cortex-A55 cores), all models unloaded:

| Service | Cores | Why |
|---|---|---|
| Transcription | all | 17.9 s of audio in 5.3 s (7.0 s with 4 cores) |
| Speech | all | 11 s of speech in 1.7 s |
| PLaMo | 2 | memory-bound; with more, it slows transcription down |
| Chat, reading the prompt | all | more cores, faster |
| Chat, writing the answer | 2 (Ministral: 6) | more cores, slower |

`TRANSCRIBE_THREADS`, `VOIX_THREADS` and `CHAT_THREADS` (writing) change these
on another machine: the right numbers depend on it.

## Connecting a program

In any program compatible with the OpenAI API: address
`http://orangepizero3w.local:8884/v1`, any key, and a model among
`transcription`, `voix`, `plamo-3-translate`, `lfm3-1.7b`… or a role such as
`traduction:en`.

## Tests

    python -m unittest discover tests
    cargo test --manifest-path interface/Cargo.toml

The tests use fake services: no model or machine needed.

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

## Known issues

- The panel has no password: any device on the network can start or stop the
  services.
- `systemd/transcription.service` says `127.0.0.1` in its description, while
  the service listens on the whole local network.
- `systemd/panneau.service` has the `/home/orangepi` path hard-coded.

## Logo

The logo is in [`assets/logo`](assets/logo): versions for light and dark
backgrounds (SVG and PNG), the symbol alone, and the app icon
(`icon.svg`, PNGs from 32 to 1024 px, `moawee.ico`).

## Model licenses

PLaMo is under the PLaMo Community License (free for personal, non-commercial
use). No model is distributed here: each keeps its own license, to read before
using it.
