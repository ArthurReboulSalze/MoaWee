<p align="center">
  <img src="assets/logo/icon-light-rounded.svg" alt="MoaWee logo" width="150">
</p>

<h1 align="center">MoaWee</h1>

<p align="center"><b>Tiny AI server</b><br>It listens, translates, chats and speaks, on a 4 GB board.</p>

<p align="center">
  <img src="https://img.shields.io/badge/in%20service-Orange%20Pi%20Zero%203W-E55875?logo=linux&logoColor=white" alt="In service on an Orange Pi Zero 3W">
  <img src="https://img.shields.io/badge/also%20tried-Windows%20%C2%B7%20Debian%20%C2%B7%20Termux-1F2126" alt="Also tried, in part: Windows, Debian, Termux">
  <img src="https://img.shields.io/badge/API-OpenAI%20compatible-1F2126" alt="API: OpenAI compatible">
  <img src="https://img.shields.io/badge/Python-3.9-1F2126?logo=python&logoColor=white" alt="Python 3.9">
  <img src="https://img.shields.io/badge/desktop%20app-Rust%20%2B%20Tauri-1F2126?logo=rust&logoColor=white" alt="Desktop app: Rust and Tauri">
</p>

MoaWee is a self-hosted model server: speech-to-text, translation, chat and
text-to-speech behind a single OpenAI-compatible address, on your own network.
It runs on an Orange Pi Zero 3W: 2 Cortex-A76 and 6 small Cortex-A55 cores,
4 GB of RAM, no GPU used. Other machines are [partly tried](#where-it-runs).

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

## Where it runs

What was really tried, on 23 December 2026:

| System | Tried |
|---|---|
| Orange Pi Zero 3W, Linux ARM64 | all the models above, in service |
| Galaxy A70, Android with Termux, ARM64 | the gateway, the page and the four engines; serving models for the Orange Pi |
| Windows 11, x86-64 | the gateway, the page, translation on the processor. **Not** dictation nor speech |
| Debian 13, x86-64 | the gateway and the page. **No engine yet** |

No graphics card was tried, nor macOS or another Linux. The details, and how to
install: [docs/install.md](docs/install.md).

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

## Listening while you speak

The strong point of a small machine is not to wait. A program can send the
sound as it is recorded (`/moawee/v1/transcriptions`): the server cuts it where
the speaker pauses, sends each passage's text at once, and a preview of the
sentence being spoken. When you stop, most of the work is done.

Measured on the Orange Pi on 2026-12-23, in French, **with a synthetic voice**:

| | Text complete after the last word | Wrong words |
|---|---|---|
| speaking with pauses | 0.8 s at the median (0.5 to 1.3) | none |
| speaking without a pause | 1.5 s at the median (0.7 to 2.0) | none |

That is 132 words in all.

It is also in daily use, in French, with a real voice and a real microphone,
through [Handy](#connecting-a-program). In its log of 2026-12-25, 24 dictations
out of 24 gave their text, about 1 s after the recording stopped (median 1 s,
2 s at most, in a log precise to the second); the longest lasted 57 s. This is
not the measure of the table: it counts from the end of the recording, not from
the last word, and nobody counted the wrong words. Other languages are still to
be tried. The format:
[Speech to text while speaking](docs/spec-v2.md#speech-to-text-while-speaking).

## What you can chain

One call to `/v1/pipeline` ([FORMAT.md](FORMAT.md)) runs several models in a
row and streams each step. For a short sentence, models loaded:

| Path | First result |
|---|---|
| speech → text | 1 s |
| speech → text, sent while you speak ² | text during the speech, the last words 0.8 s after it |
| speech → text → translation | 2 s |
| speech → text → translation → speech | 3 s to the first spoken word |
| speech → text → chat → speech | 1 s to the first word, 7 to 12 s to the first spoken sentence |

² By its own route, [above](#listening-while-you-speak), not `/v1/pipeline`.

Typed chat is streamed and can be read aloud too. From a cold start, the first
translation chain takes 22 s.

## Interfaces

The gateway (`pipeline`, port 8884) serves every model from one address, and
starts and stops the engines behind it.

- **Web panel** (`panneau`), at `https://orangepizero3w.local:8890`: the
  server's administration page, from any browser on the network. One page
  shows the machine (memory, swap, temperature, load) and the four channels:
  start and stop each one, lock it or keep it warm, and choose its model.
  It is also where a channel is connected to
  [another program](#models-of-other-programs), and where
  [other machines](#several-machines) are managed.
- **Desktop app**, in [`interface/`](interface), written in Rust with
  [Tauri](https://tauri.app/): everything you use MoaWee for, chat, dictation,
  translation and text-to-speech. Hold the microphone button to talk, or tap it
  to lock it and tap again to stop. In Chat you talk to a character whose
  personality you write and save; it can answer aloud, with the text hidden
  if you only want to listen. Options a model has no room for are greyed out.
- **Android app**, in [`interface/android/`](interface/android): the same pages and
  the same Rust on an ARM64 phone.

The app calls the gateway (port 8884) for models and the panel's API (port 8890,
HTTPS) for services. The panel's certificate is checked against the system's
trusted authorities, so the authority described in
[Panel over HTTPS](#panel-over-https) must be installed on the computer. Only a
server on the local network is supported for now.

Build and run the desktop app on the computer, not on the server (Windows; needs
[Rust](https://rustup.rs/)):

    cd interface
    cargo build --release
    .\target\release\moawee-interface.exe

## Installing

See [docs/install.md](docs/install.md): the gateway and the administration
page need only Python 3.9, on Linux, Windows or a phone under Termux. The
shortest way, on a PC where LM Studio
is installed, is to start the two programs and add a connection:

    python pipeline/passerelle.py
    python panneau/serveur.py

## Models of other programs

A channel can use the models of a program that is already installed: its
address is added in the panel, under Connections, and its models join the
others.

| Program | Brings | State |
|---|---|---|
| LM Studio, or any OpenAI-compatible server | chat, translation | LM Studio's list of models read on Windows; no answer asked of one yet |
| VoiceStudio | speech, dictation, sound effects | written, **not tried with the real program** |
| WanGP | pictures, videos, music, sounds | written, **not tried with the real program** |
| FreeVideo | videos, pictures | written, **not tried with the real program** |

The last three are tested against programs that imitate them.

## Connecting a program

MoaWee doesn't depend on any one program. In any program compatible with the
OpenAI API: address `http://orangepizero3w.local:8884/v1`, any key as long as
none was made on the server, and a model
among `transcription`, `voix`, `plamo-3-translate`, `lfm3-1.7b`… or a role such
as `traduction:en`.

MoaWee's first client is [our version of Handy](https://github.com/ArthurReboulSalze/Handy),
the dictation app by [cjpais](https://github.com/cjpais/Handy). Its code is
public, on the `main` branch. **There is no download with MoaWee yet:** the
v0.10.3 offered there does not have it, so
[build it](https://github.com/ArthurReboulSalze/Handy/blob/main/BUILD.md). With it:

- dictation is transcribed by the server, while you speak;
- the text can then be translated by PLaMo or rephrased by a chat model;
- when the server runs out of memory, Handy explains it in the user's language.

## Who can reach it

MoaWee is made for a trusted home network. **Don't expose it to the Internet.**

| Port | Who gets in | Encrypted |
|---|---|---|
| 8884, the gateway | the whole local network; once a key is made, only programs that have one | no |
| 8890, the panel | the local network, or those who have [its password](#panel-password) once it is set | yes, once it has [a certificate](#panel-over-https) |
| 8885, between machines | only machines paired with this one | always |
| the engines | the machine itself | – |

Keys are made one per program, from the machine itself, and revoked one by one,
by [their routes](docs/network.md#keys): the panel does not show them. Port 8885
opens the first time you add another machine.

## Roadmap

[The plan](docs/standardisation.md) says what is written, what was tried for
real and what is left. Mainly:

- **Dictation:** how many words are wrong with a real voice, and other languages.
- **Always ready:** a locked channel that answers as fast after hours of
  silence (`awake`). Written, off, and not measured yet.
- **Other machines:** dictation and speech on Windows and Linux x86-64, graphics
  cards, other boards, each measured and tuned core by core.
- **A phone as a second machine:** it works; how fast it answers after hours
  asleep is not known.
- **Pictures, videos, music, sounds:** the first trials with the real programs.
- **Access from outside:** a VPN for now; the encrypted port later.
- **Later:** screenshots here, small companion devices with an avatar, and a
  more advanced chatbot structure.

## Contents

Apart from `interface/`, the folders mirror the `orangepi` account's on the machine.

| Folder | On the machine |
|---|---|
| `transcription/`, `voix/`, `chat/`, `pipeline/`, `panneau/`, `catalogue/` | `~/` |
| `bin/` (`serviceictl`, `menu-pi`) | `~/.local/bin/` |
| `systemd/` | `~/.config/systemd/user/` |
| `interface/` | not on the machine: the desktop app, and in `android/` the phone's |

Models, Python environments, `llama.cpp` and `.env` files aren't in the
repository. `voixctl`, `plamoctl`, `chatctl` and `transcriptionctl` are links
to `serviceictl`.

## Memory safety

Nothing loads until it is asked for, except the channels kept warm. Before each
load, the gateway reads the machine's free memory and the model's entry
(`catalogue/models.json`, memory measured at the loading peak). If the model
doesn't fit, it unloads others first, never a locked one; if it still doesn't
fit, it refuses with an `insufficient_memory` error instead of freezing the
machine.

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

1. On the other machine, once: Managing this machine, and allow it, without a
   password or with one of its own (12 characters at least).
2. On the machine the apps talk to: Add a machine. The other one is found on
   the network; Add takes it. Without step 1, the same window shows a code,
   good for ten minutes, to give there under Join another machine.
3. Use it there, next to each model to hand over. While the other machine is
   away, any machine that has the same model takes over. You can turn that off,
   then or later: the request is refused instead.

From then on the other machine is managed from here: its load and free memory
are shown, and under Settings each of its channels is loaded, locked, kept warm,
given another model, or closed when the machine has too much to do.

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
- The gateway is in clear: on the local network, what is said to it can be
  listened to.

## Logo

The logo is in [`assets/logo`](assets/logo): versions for light and dark
backgrounds (SVG and PNG), the symbol alone, and the app icon
(`icon.svg`, `icon-rounded.svg`, `icon-light-rounded.svg`, PNGs from 32 to 1024 px, `moawee.ico`).

## Model licenses

PLaMo is under the PLaMo Community License (free for personal, non-commercial
use). No model is distributed here: each keeps its own license, to read before
using it.
