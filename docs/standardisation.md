# Standardising MoaWee

MoaWee started as four models tuned for one 4 GB board and one client, Handy.
The goal now: any OpenAI-compatible client, any machine from a single-board
computer to a workstation, on Linux ARM64, Linux x86-64 and Windows.

Everything is organised around **channels**, four today. Each channel has a
catalogue of models, one of which is active. The list is open: MoaWee is
meant to become the one place where a home's models live, so image
generation, for instance, would be a fifth channel.

| Channel | Does | Today's role name | Today's model |
|---|---|---|---|
| `stt` | speech to text | `transcription` | Cohere Transcribe 2.0 Nano |
| `tts` | text to speech | `voix` | Piper, Kokoro |
| `translation` | dedicated translation models | `traduction` | PLaMo 3 Translate |
| `llm` | general chat models | `discussion` | LFM3, Qwen, Ministral, Gemma |

MoaWee's strength stays the small machine, and what makes a small machine
usable is **streaming**: the first words in a second, not the whole answer in
ten. Standardising must not lose it. Every step keeps each route streaming
where it helps, and checks it on the machine.

The target interface is in [spec-v2.md](spec-v2.md). Version 1, the one in
service, stays in [`FORMAT.md`](../FORMAT.md) until version 2 is done.

## What is missing

**One catalogue.** Models are written in six places: `CATALOGUE` in the
gateway, the `case` in `chat/demarrer.sh`, the nicknames in `bin/serviceictl`,
the voices in `voix/server.py`, and the lists in the panel and in the app.
Language lists are copied in the gateway, the voice server and the app.

**Channels in the API.** `GET /v1/models` gives a role and memory only for
text models. Nothing says which model is active on a channel, which ones are
installed, or lets a client change it. A model cannot serve several channels,
which LFM3-Omni-2B does (listen, answer, speak).

**The machine.** Everything assumes the Orange Pi: 4 GB (`COMBO_MO`,
`RESERVE_MO`, "one text model at a time", `MemoryMax` in the units), thread
counts measured on that board, `/proc` and `/sys` for memory and temperature,
`os.sched_getaffinity`, `$HOME/llama.cpp/build/bin`.

**Launching.** Services are systemd user units driven by bash scripts, so
Linux only. There is no install procedure. Engines (llama.cpp, transcribe.cpp,
onnxruntime with Piper and Kokoro) have not been tried on x86-64 or Windows.
The desktop app is only built for Windows.

**Names.** `plamo.service`, `chat.service`, `plamoctl`, `menu-pi` name a model
or the board, not a channel.

**The language.** MoaWee is a server: everything in it is in English, with no
translation system. `FORMAT.md`, its identifiers (`lourd`, `memoire_mo`, the
roles), the gateway's error messages, the code and the scripts' output are
still in French. There is no server version, and no route that says what
a machine can do.

**Streaming.** Text and speech stream, alone and chained in `/v1/pipeline`.
Speech to text does not: the model returns its text in one piece, and audio
cannot be sent while the user is still speaking. No test checks that a
stream really arrives piece by piece.

**Loose ends.** Audio sent while speaking (`/v1/realtime`); the API key Handy
does not send; `transcriptionctl modele q8` and `voixctl choisir audio8` name
models nothing else knows; no `LICENSE`; tests cover the gateway only.

## Steps

Each step leaves the Orange Pi and Handy working. Old names, roles and fields
stay accepted.

1. **Catalogue and channels** (breaks nothing)
   - `catalogue/models.json`: every model, its channels, engine, files, memory
     and settings. The gateway and the panel read it; a test checks the older
     scripts against it until step 3 replaces them.
   - `GET /v1/models` complete: channels, memory, installed, active.
   - `GET /v1/capabilities`: server version, spec version, channels, machine.
   - The panel becomes the server's administration page, on one page: server
     stats, the four channels, a model choice for each. Using the models
     stays in the desktop app. Both interfaces in English.
   - Tests that streams arrive piece by piece, and `streaming` in
     `/v1/capabilities`.
   - Lock a channel (never unloaded) or keep it warm (always reloaded), from
     the administration page; refusals explained with the memory figures.
   - Channels declared by the catalogue, not fixed at four.
2. **Machine profile**
   - Memory, cores, architecture and OS read at start (GPU later), with named
     tiers that the model watch can reuse.
   - Loading rules derived from the profile: as many models at once as fit,
     no fixed "one text model". Thread counts per board in
     `catalogue/machines/`, sensible defaults elsewhere.
3. **Linux x86-64 and Windows**
   - One launcher in Python that starts and stops the engines itself; systemd
     becomes optional. Services and commands named by channel.
   - Each engine checked on both platforms, an install guide, the app built
     for Linux.
4. **Models for bigger machines**
   - Multi-channel models, starting with LFM3-Omni-2B (too slow on the
     Orange Pi: 82 s against 19 s for the same request).
5. **Spec version 2 published**
   - English identifiers with the French ones kept as aliases, error messages
     in English with their codes unchanged (clients rely on the codes, not on
     the text), `FORMAT.md` replaced by `docs/spec-v2.md`, then `/v1/realtime`.
