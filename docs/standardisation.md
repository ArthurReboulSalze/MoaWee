# Standardising MoaWee

MoaWee started as four models tuned for one 4 GB board and one client, Handy.
The goal now: any OpenAI-compatible client, any machine from a single-board
computer to a workstation, on Linux ARM64, Linux x86-64 and Windows.

Everything is organised around **channels**, four today. Each channel has a
catalogue of models, one of which is active. The list is open: MoaWee is
meant to become the one place where a home's models live. Four more
channels, `image`, `video`, `music` and `sound`, exist where a connected
program serves them.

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

## Where it stands, 25 December 2026

**Written** means in the repository, with tests against pretend engines and
programs. **Tried for real** means with the real engine, program or machine;
what is not in that column is not known to work there.

| | Written | Tried for real | Left to do |
|---|---|---|---|
| **1. Catalogue, channels, locked and warm** | yes | Orange Pi, with Handy | |
| **1. Administration page** | yes, with its password | Orange Pi; Windows, with a text engine | the password is not set on the Orange Pi |
| **1. Connections: LM Studio** | yes | its list of models, on Windows | |
| **1. Connections: VoiceStudio, WanGP, FreeVideo** | yes | **no.** Only WanGP's protocol, against the library it uses | one trial with each program |
| **2. Machine profile, benchmark, disk speed** | yes | Orange Pi, Galaxy A70 | graphics cards |
| **3. Nothing loads until asked** | yes | Orange Pi | |
| **3. Always ready (`awake`)** | yes, off everywhere | pinning memory, on Debian x86-64 with a small test program; no engine | the measure after 3 hours of silence, on the Orange Pi: it decides whether the page offers it |
| **4. Audio sent while speaking** | yes; Handy's side too, in its [download](https://github.com/ArthurReboulSalze/Handy/releases/latest) since v0.10.4 (Windows, macOS and Linux) | Orange Pi: no wrong word of 132; the text comes 0.5 to 1.3 s after the last word (median 0.8), 0.7 to 2.0 s when the speaker never paused (median 1.5). Pieces of two seconds: 0.3 to 0.7 s, but 3 wrong words of 66. All this with a synthetic voice. With a real voice and microphone, in French, through Handy, 25 December: 24 dictations of 24 gave their text, about 1 s after the recording stopped (not after the last word), wrong words not counted | the wrong words of a real voice, other languages |
| **5. Launcher without systemd** | yes, with [the install guide](install.md) | Orange Pi, Galaxy A70, Windows (text engine only); on Debian x86-64 the gateway, the page and the text engine, 25 December | |
| **5. Speech engines on Windows and Linux x86-64** | the commands | speech with Piper on Debian x86-64, 25 December | dictation on both, speech on Windows |
| **5. Accelerators** | the plan | no | everything |
| **6. Pictures, videos, music, sounds** | yes, as jobs, through connections | **no** | the same trials as the connections; jobs on another machine of the network |
| **Network: a host and its nodes** | yes | Orange Pi and Galaxy A70, 22 December; a machine taken and managed from the host, with its password, Orange Pi and a Windows PC, 23 December; four machines at once, the host taking over from one that is killed or frozen, 25 December ([figures](network.md#going-through-the-host)) | a host whose address changes, a host without models, a dictation whose node leaves, choosing between several nodes |
| **7. Everything in English** | the page, the routes, the documents, every message and script | on the Orange Pi | comments and names inside the older code; `spec-v2.md` in place of `FORMAT.md` |

The Orange Pi runs the gateway of 25 December (`2259e31`). Tried there on
23 December: dictation, translation, speech, a chained request, listening while someone
speaks. It had stopped answering at 7:11 that day under a continuous load,
cause unknown; the measures above were made afterwards in small series, never
above 64 degrees nor below 1200 MB free, with its kernel log recorded elsewhere.

Also left, whatever the step:

- **Older scripts.** `chat/demarrer.sh`, `bin/serviceictl` and
  `voix/server.py` still hold their own lists of models, checked against the
  catalogue by a test.
- **Names.** `plamo.service`, `chat.service`, `plamoctl`, `menu-pi` name a
  model or the board, not a channel.
- **Install procedure.** A guide ([install.md](install.md)), no installer; the desktop app is only built for
  Windows.
- **Loose ends.** `/v1/realtime`; the API key Handy does not send; no
  `LICENSE` yet, the choice is open.

## Security

MoaWee is used on a trusted home network, in clear, and that stays allowed.
Three things are closed in order, each before what needs it. This list gives
the order; point 3 is detailed in [network.md](network.md), for one machine
as for several.

1. **Engines answer the machine only.** Done on 22/12/2026: speech (8880)
   and speech to text (8882) listened on the whole network with no key; all
   four engines now bind to `127.0.0.1`, and only the gateway reaches them.
2. **A password on the administration page.** Written on 22/12/2026,
   installed on the Orange Pi, where the owner has yet to set one: one password kept hashed on the machine, never in the
   repository, and a session per browser or app. It is optional for what the
   page does, nodes included: without one, the page says that whoever is on
   the Wi-Fi can add a machine, and the owner decides. Keys are managed from
   the machine itself, not from the page.
3. **Keys and encryption on the gateway**, before any access from outside.
   The keys and the encrypted port exist for the nodes; clients from outside
   are left to do:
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
4. **Streaming quality** (written and measured on 23/12/2026, with a synthetic
   voice)
   - Audio sent while the user is still speaking, cut at real pauses by the
     server, so every client gets the same quality. Partial results: a
     changing preview of the sentence being spoken, then its final text at
     the pause (see spec-v2, "Speech to text while speaking").
   - Quality first, speed kept where it costs nothing: the preview may lag,
     the final text must not be worse than sending the whole recording.
5. **Linux x86-64, Windows and accelerators**
   - One launcher in Python that starts and stops the engines itself; systemd
     becomes optional. Written on 22/12/2026, ahead of its step: a phone
     (Galaxy A70, Termux) needs it, and so does the benchmark, which has to
     start the engines with other settings.
   - Services and commands named by channel.
   - Each engine checked on both platforms, an install guide, the app built
     for Linux.
   - Accelerators per engine, as planned in [acceleration.md](acceleration.md):
     CUDA, Vulkan, ROCm, later Metal. Only what makes sense for an engine is
     offered, and the benchmark decides.
6. **Models for bigger machines**
   - Multi-channel models, starting with LFM3-Omni-2B (too slow on the
     Orange Pi: 82 s to transcribe what Cohere Nano does in 19 s; see
     [the trial](performance.md#one-model-for-everything)).
   - New channels, kept separate: `image`, `video`, `music` and `sound`
     (written on 23/12/2026). Served through connections to programs that already do it (WanGP
     for all four, FreeVideo for video and image), each model placed in its
     channel from the program's own description of it.
7. **Spec version 2 published**
   - English identifiers with the French ones kept as aliases, error messages
     in English with their codes unchanged (clients rely on the codes, not on
     the text), `FORMAT.md` replaced by `docs/spec-v2.md`.

## Network

Several machines behind one address, a host and its nodes, is a track of its
own, designed in [network.md](network.md) with its stages and what each one
needs from the steps above. Pairing a machine, giving it models and going on
without it are done, and so is the star view, with the host in the centre and
its nodes around, in the administration page and in the app. Access from the
Internet is left.
