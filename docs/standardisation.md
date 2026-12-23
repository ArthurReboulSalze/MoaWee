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

**Measuring and tuning.** Thread counts and load modes were measured by hand
on one board. Nothing measures a model on another machine, nothing uses a
graphics card, and at start two models load whether or not anyone needs them.

**Streaming.** Text and speech stream, alone and chained in `/v1/pipeline`.
Speech to text does not: the model returns its text in one piece, and audio
cannot be sent while the user is still speaking. No test checks that a
stream really arrives piece by piece.

**Loose ends.** Audio sent while speaking (`/v1/realtime`); the API key Handy
does not send; `transcriptionctl modele q8` and `voixctl choisir audio8` name
models nothing else knows; no `LICENSE`.

## Security

MoaWee is used on a trusted home network, in clear, and that stays allowed.
Three things are closed in order, each before what needs it. This list gives
the order; point 3 is detailed in [network.md](network.md), for one machine
as for several.

1. **Engines answer the machine only.** Done on 22/12/2026: speech (8880)
   and speech to text (8882) listened on the whole network with no key; all
   four engines now bind to `127.0.0.1`, and only the gateway reaches them.
2. **A password on the administration page.** Written on 22/12/2026, to be
   installed: one password kept hashed on the machine, never in the
   repository, and a session per browser or app. It is optional for what the
   page does today; the network's routes (nodes, keys, pairing) will not be
   relayed by the page until one is set.
3. **Keys and encryption on the gateway**, before any access from outside:
   the keys of network.md as they are, one per client (`mwc_…`) and per
   node (`mwn_…`), revocable, managed through `/moawee/v1/keys`, with TLS
   on its own port. `MOAWEE_CLE` keeps working as one client key.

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
   - **Connections**: a channel can be served by another program's local API
     (LM Studio first, then VoiceStudio, WanGP and FreeVideo), added from the
     administration page. This is also the first way MoaWee runs on Windows:
     the gateway and the page, with the models served by programs already
     installed there.
2. **Machine profile and benchmark** (written on 22/12/2026: loading times,
   speed of the disk, benchmark of the threads, and no fixed "one text model"
   where the gateway holds the engines)
   - Memory, cores, architecture, OS and accelerators read at start, with
     named tiers that the model watch can reuse.
   - A **benchmark per model**, started from the administration page. It
     measures on this machine what was measured by hand on the Orange Pi:
     loading time, time to the first word, reading and writing speed, memory
     at the peak (speed against real time for `stt` and `tts`). It tries the
     settings worth trying, thread counts and each accelerator the machine
     has, and keeps the best. With no accelerator it only measures the
     processor.
   - A **read test of the disk the models are on**, a few seconds, bypassing
     the cache. Loading a model that is not in memory costs at least its size
     divided by this speed: 68 MB/s on the Orange Pi's microSD card (measured
     22/12/2026) is 15 s for a 1 GB model, against under a second on an NVMe
     drive. The administration page warns when the disk is slow, and every
     message about loading or switching models gives the real time.
   - The results go in the machine's own profile, next to its state, and
     appear in `/v1/models` as `measured`. Reference profiles of known boards
     stay in `catalogue/machines/`.
   - Loading rules derived from the profile and its measures: as many models
     at once as fit, no fixed "one text model".
3. **Loading**
   - **Nothing loads until it is asked for.** Only `warm` channels load when
     the server starts.
   - **What loads, loads fast.** The benchmark measures the loading time and
     picks the load mode per model (memory-mapped or read in full); the files
     of warm and locked models are read ahead at start so the disk is not
     what a first request waits for.
   - **Always ready**, an option of a locked channel: its memory is pinned so
     it never goes to swap, and it is woken at intervals so the first answer
     after hours of silence is as fast as any other. Measured before it is
     promised: first answer after 3 hours idle, with and without. Refused
     with the figures when the memory cannot be pinned.
   - No new layer: still one process per channel, started and stopped by the
     gateway. Anything added must be paid for by a measured gain.
4. **Streaming quality**
   - Audio sent while the user is still speaking, cut at real pauses by the
     server, so every client gets the same quality. Partial results: a
     changing preview of the sentence being spoken, then its final text at
     the pause (see spec-v2, Planned).
   - Quality first, speed kept where it costs nothing: the preview may lag,
     the final text must not be worse than sending the whole recording.
5. **Linux x86-64, Windows and accelerators**
   - One launcher in Python that starts and stops the engines itself; systemd
     becomes optional. Written on 22/12/2026, ahead of its step: a phone
     (Galaxy A70, Termux) needs it, and so does the benchmark, which has to
     start the engines with other settings. Tried with the real engines on
     the Orange Pi; the phone and Windows are next.
   - Services and commands named by channel.
   - Each engine checked on both platforms, an install guide, the app built
     for Linux.
   - Accelerators per engine, as planned in [acceleration.md](acceleration.md):
     CUDA, Vulkan, ROCm, later Metal. Only what makes sense for an engine is
     offered, and the benchmark decides.
6. **Models for bigger machines**
   - Multi-channel models, starting with LFM3-Omni-2B (too slow on the
     Orange Pi: 82 s against 19 s for the same request).
   - New channels, kept separate: `image`, `video`, `music` and `sound`.
     First served through connections to programs that already do it (WanGP
     for all four, FreeVideo for video and image), each model placed in its
     channel from the program's own description of it.
7. **Spec version 2 published**
   - English identifiers with the French ones kept as aliases, error messages
     in English with their codes unchanged (clients rely on the codes, not on
     the text), `FORMAT.md` replaced by `docs/spec-v2.md`.

## Network

Several machines behind one address, a host and its nodes, is a track of its
own, designed in [network.md](network.md) with its stages and what each one
needs from the steps above. Its first stage, two machines at home, is a
connection from one MoaWee to another and needs nothing more than step 1.
The administration page keeps room for its window: the host in the centre,
its nodes around, and pairing.
