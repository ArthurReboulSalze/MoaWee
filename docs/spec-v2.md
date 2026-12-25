# MoaWee interface, version 2 (draft)

Target of the [standardisation](standardisation.md). Version 1
([`FORMAT.md`](../FORMAT.md)) stays valid in full. What this document adds runs
too, except what is under [Planned](#planned).

This document is the reference for **one machine**. Several machines behind
one address are in [network.md](network.md), which builds on this one. Each
refers to the other instead of saying it again.

## Principles

1. **One address**: `http://<machine>:8884/v1`. A client knows neither the
   other ports nor the engines.
2. **OpenAI's format wherever it exists**, so existing programs work by
   entering MoaWee's address.
3. **Channels**: `stt`, `tts`, `translation`, `llm` today. A client names a
   channel and gets its active model, or names a model. The list is open:
   the catalogue declares the channels, so another kind of model (`image`
   for instance) is a new channel, not a new server.
4. **The machine decides what fits.** A client never has to know how much
   memory the server has.
5. **Streaming first.** On a small machine a full answer takes seconds, its
   first words a fraction of that. Every route that can send its result
   piece by piece does, and a chain passes each piece on as it arrives.

## Routes

| Route | Channel | Notes |
|---|---|---|
| `POST /v1/audio/transcriptions` | `stt` | OpenAI format |
| `POST /v1/audio/speech` | `tts` | OpenAI format |
| `POST /v1/chat/completions` | `llm`, `translation` | OpenAI format |
| `GET /v1/models` | – | OpenAI list, with MoaWee fields |
| `POST /moawee/v1/transcriptions` | `stt` | opens a session: audio sent while the user speaks (below) |
| `POST /v1/images/generations`, `/v1/videos` | `image`, `video` | OpenAI format ("Jobs", below) |
| `POST /moawee/v1/music/generations`, `/moawee/v1/sound/generations` | `music`, `sound` | jobs too |
| `POST /moawee/v1/pipeline` | all | several channels in one call, unchanged from v1 |
| `GET /moawee/v1/capabilities` | – | what this machine serves |
| `PUT /moawee/v1/channels/<channel>` | – | lock a channel, keep it warm, load or stop it, change its model; from the machine itself only |
| `GET /health` | – | `{"status": "ok", "version"}` |

`/v1/` holds only the routes OpenAI defines, in OpenAI's shape: extra
fields are allowed, never a changed meaning. Everything OpenAI does not
define is MoaWee's own and lives under `/moawee/v1/`, so no future OpenAI
route can take the same name. The three own routes that existed before this
rule (`/v1/pipeline`, `/v1/capabilities`, `/v1/channels/<channel>`) keep
answering at their old address too.

## Streaming

Asked for with `stream` (`stream_format: "sse"` for speech), always as
server-sent events. `/moawee/v1/capabilities` gives each channel's grain in
`streaming`.

| Channel | Grain | What arrives |
|---|---|---|
| `llm`, `translation` | `tokens` | text as it is written |
| `tts` | `sentences` | one audio file per sentence, playable at once |
| `stt` | `whole` | a recording gives its text in one piece; a session gives it while the user speaks (below) |
| `/v1/pipeline` | per step | the transcript, then text token by token, then speech sentence by sentence while the text is still being written |

A model that can do better raises its channel's grain; nothing else changes
for the client.

## Speech to text while speaking

A **session** receives the audio as it is recorded. The server cuts it at the
speaker's pauses, so every client gets the same quality without cutting
anything itself, and any model of the `stt` channel can serve it, a connected
one or a node's too. `"sessions": true` on the `stt` channel of
`/moawee/v1/capabilities` says this machine has them.

| Route | Does |
|---|---|
| `POST /moawee/v1/transcriptions` | opens a session: `{"id", "rate", "expires_in_s"}` |
| `POST /moawee/v1/transcriptions/<id>/audio?at=<bytes>` | adds audio, answers `{"received": <bytes>}` |
| `GET /moawee/v1/transcriptions/<id>/events` | what is heard, as it is heard (server-sent events) |
| `POST /moawee/v1/transcriptions/<id>/close` | no more audio; answers when all is transcribed: `{"text", "duration_s"}` |
| `DELETE /moawee/v1/transcriptions/<id>` | drops the session and what it holds |

Opening takes a JSON object, every field optional:

| Field | Meaning |
|---|---|
| `model` | as in `/v1/audio/transcriptions`; the channel's active model by default |
| `language` | the language spoken, as in `/v1/audio/transcriptions` |
| `clean` | true: the model leaves out fillers and false starts |
| `rate` | samples per second, 8000 to 48000; 16000 by default |
| `partials` | false: no preview, half the work for the machine |

**Audio** is raw: 16-bit signed little-endian samples, one channel, no header,
in pieces of any size (100 to 500 ms is sensible), one request after the other.
`at` is the number of bytes sent before this piece. It is optional, and makes
a piece safe to send again when its answer was lost: what was already received
is skipped, and a gap is refused (`audio_gap`, 409, with `received`).

**Events** each carry a growing `id`. A stream cut on the way is read again
with `Last-Event-ID` (or `?after=<id>`): nothing final is lost, only previews
that were replaced meanwhile are skipped.

| `type` | Fields | Meaning |
|---|---|---|
| `transcript.text.partial` | `text` | the sentence being spoken, as heard so far. It replaces the previous partial and may still change |
| `transcript.text.delta` | `delta`, `start`, `end` | a passage closed at a pause, final, with its place in seconds. It takes the place of the partial. The deltas put end to end are the whole text: each brings its own leading space |
| `transcript.text.done` | `text`, `duration_s` | everything; the stream ends |
| `error` | `error` | the session has failed; the stream ends |

A model starts each passage with a capital. Where the sentence goes on, the
server takes it back from small words it knows (in French, English, Spanish,
Italian, Portuguese, German and Dutch), and leaves any other, which may be a
name.

A client that ignores partials misses nothing. What to show at any moment is
the deltas so far, then the last partial if no delta came after it.

Rules:

- **Finals come first.** A preview is only computed while nothing final waits,
  and less often on a slow machine. The preview may lag, never the text.
- **The end is quick on a slow machine too.** The server knows the pace of the
  model. When a long passage would keep the user waiting once silent, it cuts
  at a breath instead of a pause, and at `close` only what follows the last
  breath is left to transcribe.
- **Nothing is made up from silence**: a passage with no voice in it is not
  given to the model.
- **60 seconds without audio** close a session as `close` does: its text is
  kept for 60 seconds more, for a client that comes back.
- **A failure is said, not hidden.** If a passage cannot be transcribed after
  three tries, the session ends with the error, and `close` gives it with the
  `text` heard until then. A client that keeps its recording can send it whole
  to `/v1/audio/transcriptions`.
- A session stays on the machine that opened it. Its id is random, and nobody
  else can guess it. Errors: `session_not_found` (404), `session_closed` (409),
  `too_many_sessions` (429, 8 at once), `audio_too_far_ahead` (413, more than
  15 minutes not transcribed yet).

## Jobs

A picture, a video, music or a sound effect takes seconds to minutes to
make. Each has its own channel, even when one program serves several:
`image`, `video`, `music` and `sound` (effects and ambience; speech stays in
`tts`). They are served by connections, exist only when one serves them, and
their `streaming` grain is `job`: start one, follow it, fetch the file.

| Route | Does |
|---|---|
| `POST /v1/images/generations` | OpenAI's: answers once the picture is made, in `b64_json`. With `"background": true`, answers at once with the job |
| `POST /v1/videos`, `GET`, `DELETE /v1/videos/<id>`, `GET /v1/videos/<id>/content` | OpenAI's, in JSON or as a form; the video's id is the job's |
| `POST /moawee/v1/music/generations` | answers with the job; `prompt` describes the music, `lyrics` are the words (none: instrumental) |
| `POST /moawee/v1/sound/generations` | answers with the job |
| `GET /moawee/v1/jobs/<id>` | the job |
| `GET /moawee/v1/jobs/<id>/events` | its news as they come |
| `GET /moawee/v1/jobs/<id>/content/<index>` | a file it made; `Range` is accepted |
| `DELETE /moawee/v1/jobs/<id>` | cancels it, here and in the program, or forgets it |

What is asked is the same for every program: `prompt`, and optionally
`model`, `size` (`1280x720`), `seconds`, `seed`. Anything else is ignored: a
program's own settings are not passed on. One result per request (`n`: 1).

```json
{"id": "job_5f0c…", "object": "job", "channel": "video", "model": "freevideo/vdn-h3",
 "created": 1798012800, "status": "running", "progress": 0.375, "phase": "sampling",
 "step": {"done": 3, "total": 8}, "outputs": []}
```

- `status`: `queued`, `running`, `completed`, `failed` (with `error`) or
  `cancelled`. OpenAI's videos say `in_progress` for `running`, and `failed`
  for `cancelled`, which they do not have.
- `progress` goes from 0 to 1, and is `null` when the program does not know
  it: WanGP counts the steps of the current phase only, which `step` gives.
- `outputs`: `index`, `type`, `bytes` (`null` when the program does not say).
- `"stale": true`: the program does not answer right now, and this is the
  last state known. After ten minutes of silence the job has failed.
- **Events** carry the job, a growing id and a type: `job.progress`, then
  `job.completed`, `job.failed` or `job.cancelled`, which ends the stream.
  Only the newest state is sent. `Last-Event-ID`, or `?after=`, resumes; a
  job that ended gives its last event again.
- **The file stays with the program that made it** and is read from there:
  MoaWee keeps no copy. A job can be asked for during 24 hours, as long as
  MoaWee and the program run. MoaWee forgets its jobs when it restarts; the
  program finishes on its own, and keeps the result in its own gallery.
- 16 jobs at most wait or run at a time (`too_many_jobs`, 429). Other
  refusals: `job_not_found` 404, `job_not_finished` 409, `output_not_found`
  404, `model_not_installed` 409, `job_cancelled` 409.
- A channel's model, when the request names none, is the first one its
  connections give.
- A node's jobs are not passed on yet: its image, video, music and sound
  models are not listed by its host.

## Naming a model

The `model` field takes, in every route:

| Value | Meaning |
|---|---|
| `stt`, `tts`, `llm` | the channel's active model |
| `translation:en` | translate to English with the channel's active model |
| a model id from `/v1/models` | that model, loaded if it fits |

Accepted aliases, for good: `transcription` = `stt`, `voix` = `tts`,
`discussion` = `llm`, `traduction` = `translation`, and the names some
programs send by default (`whisper-1`, `tts-1`…).

## `GET /v1/models`

One entry per model of the catalogue that is installed on the machine, in
OpenAI's shape plus:

| Field | Meaning |
|---|---|
| `channels` | channels the model can serve, e.g. `["llm"]` or `["stt", "llm", "tts"]` |
| `memory_mb` | memory needed at the loading peak |
| `installed` | its files are on the machine: always true here, a model that is missing is not listed |
| `active` | channels it is the active model of |
| `loaded` | in memory now |
| `exclusive` | on this machine it only fits alone |
| `locked`, `warm` | the state of the channel it is the active model of (see below) |
| `languages` | languages it handles, when the list is closed |
| `voices` | for `tts`: the voices that are on the machine, and their language. Asking for another one of the catalogue gives `service_unavailable` (503). A language is read by its default voice, or by another one of that language when the machine does not have it |

Version 1 fields stay, with the same values: `role`, `memoire_mo`, `lourd`.
The channel entries of version 1 (`transcription`, `voix`) stay in the list.

## `GET /moawee/v1/capabilities`

```json
{
  "server": "moawee",
  "version": "0.2.0",
  "spec": 2,
  "machine": {"os": "linux", "arch": "aarch64", "cores": 8, "memory_mb": 3847, "memory_free_mb": 1650, "tier": "tiny"},
  "channels": {
    "stt": {"name": "Speech to text", "model": "cohere-transcribe-2.0-nano", "models": ["cohere-transcribe-2.0-nano"],
            "streaming": "whole", "loaded": true, "locked": true, "warm": true},
    "tts": {"name": "Text to speech", "model": "piper", "models": ["piper", "kokoro"],
            "streaming": "sentences", "loaded": false, "locked": false, "warm": false},
    "translation": {"name": "Translation", "model": "plamo-3-translate", "models": ["plamo-3-translate"],
                    "streaming": "tokens", "loaded": true, "locked": false, "warm": true},
    "llm": {"name": "Chat", "model": "lfm3-1.7b", "models": ["lfm3-1.7b", "qwen3.5-2b"],
            "streaming": "tokens", "loaded": false, "locked": false, "warm": false}
  }
}
```

`models` lists what is installed. A channel with no installed model is absent:
a machine may serve only some channels. A client must not assume these four:
it shows the channels it is given, by their `name`.

Tiers, from the memory a machine can give to models (GPU memory will count
when GPUs are supported):

| Tier | Memory | Example |
|---|---|---|
| `tiny` | up to 4 GB | Orange Pi Zero 3W, a phone |
| `small` | up to 8 GB | Raspberry Pi 5, a mini PC |
| `medium` | up to 16 GB | a laptop |
| `large` | more | a workstation |

`machine` also gives `load`, the average number of cores asked for over the last
minute, where the system says it (not on Windows). Above `cores`, work waits.

## Keeping a model in memory

Two states, set per channel on each machine, and kept across restarts:

| State | Meaning |
|---|---|
| `warm` | kept ready so it answers at once: loaded when the server starts, and loaded again whenever it is found unloaded and fits. It can still be unloaded to make room for a request. |
| `locked` | never unloaded to make room, by a request or by "unload all". Stopping it or changing its model needs unlocking first. |

The two combine: `warm` and `locked` together is "always there".

`PUT /moawee/v1/channels/<channel>` with `{"locked": true}` and/or `{"warm": false}`
sets them and returns the channel as in `/moawee/v1/capabilities`. It is accepted
from the machine itself only: the administration page relays it. A node
that has joined a host also accepts it from that host, over their link.

### Closing a channel

`{"off": true}` on the same route closes a channel, across restarts too, until
`{"off": false}` opens it again:

- its engine is stopped, once its requests are over, and nothing loads it,
  not even `warm`, which applies again when it opens;
- its requests are refused with `channel_off` (503), alone or as a step of the
  chain;
- it stays in `/moawee/v1/capabilities`, with `"off": true`, and leaves the
  `channels` of its models in `/v1/models`. A client should not offer it.

A locked channel is unlocked first (`channel_locked`, 409). On a closed one,
loading, locking and keeping warm are refused with `channel_off` (409).

### Awake: ready after hours of silence

**Not measured yet.** Off everywhere by default, and not offered by the
administration page: whether it gains anything over `locked` and `warm` has to
be shown first, by the time of a first answer after 3 hours of silence, with
and without it. With no swap, or on a machine that never uses it, pinning
memory should change nothing.

`{"awake": true}`, on a channel that is locked or in the same request as
`"locked": true`, does two things:

- **its memory is pinned**: the system may not send the model to swap. The
  engine is started again for it, since memory is pinned as a model loads;
- **it is woken**: after 10 minutes without a request, the gateway asks it
  for a very small piece of work. Never while someone is served.

The channel then says `"awake": true` and `memory_pinned_mb`, read from the
system, not assumed. An awake channel is loaded when the server starts, as a
warm one. Unlocking it ends the state; its engine keeps its memory pinned
until it next starts.

It is refused, and the channel stays as it was, when:

| Situation | HTTP | `code` |
|---|---|---|
| The channel is not locked | 409 | `not_locked` |
| The system lets a program pin less than the model needs (the « memlock » limit), or pinned less than asked, or does not say (Windows) | 409 | `cannot_pin` |
| The gateway does not start the engine itself (systemd services) | 409 | `not_managed` |

For instance: `plamo-3-translate needs 750 MB of pinned memory: this machine
lets a program pin 64 MB (its « memlock » limit). Raise that limit, or keep
Translation locked and warm.`

### Refusals

**Memory decides.** MoaWee refuses, and says why with the figures, instead
of obeying and running out of memory:

| Situation | HTTP | `code` |
|---|---|---|
| Locking a channel loads its model; it does not fit in the free memory | 503 | `insufficient_memory` |
| The locked channels together would not fit in the machine | 409 | `lock_too_large` |
| A request needs room that only a locked channel could give | 503 | `model_locked` |
| The call does not come from the machine itself | 403 | `local_only` |
| The channel is not in the catalogue | 404 | `channel_not_found` |

The message names the model, what it needs, what is free and what is
locked, for instance: `qwen3.5-2b needs 1750 MB: 900 MB are free and Speech
to text (450 MB) is locked. Unlock it or choose a smaller model.` A lock is not refused because it squeezes the other channels: it is
explained, in `warnings`. Models that no longer fit together next to the
locked ones are loaded on demand and unloaded for each other, which adds a
loading time to each switch (little with small models and a fast disk). A
model that no longer fits at all cannot be served while the lock holds, and
the warning says so.

## Driving an engine

Where the gateway starts and stops the engines, a channel also says
`"managed": true`, `running` (its engine is up, even while a connection serves
the channel), `memory_used_mb` where the system gives it, and `voice` for `tts`.
The same `PUT /moawee/v1/channels/<channel>` then takes:

| Body | Does |
|---|---|
| `{"loaded": true}` | loads the channel's model, as a request would: another model may leave to make room, a locked one never |
| `{"loaded": false}` | stops it, once its requests are over. A warm channel stopped by hand stays stopped until something loads it |
| `{"restart": true}` | stops it, then loads it again |
| `{"model": "qwen3.5-2b"}` | makes another of the machine's models the channel's, at once if its engine is running; with `"voice"` for `tts` |

Refusals: `channel_locked` (409) to stop or change a locked channel,
`not_managed` (409) where the gateway does not start the engines, and those of
a request about memory.

The engines are systemd's services where there is a `systemctl`. Elsewhere (a
phone, Windows) they are the gateway's own processes, started from the
catalogue and an optional `~/.config/moawee/machine.json`:

```json
{"llama_server": "/path/llama-server",
 "python": {"stt": "/path/python", "tts": "/path/python"},
 "threads": {"lfm3-1.7b": {"write": 2, "read": 8}},
 "cores": {"lfm3-1.7b": [6, 7]}}
```

Without figures, the fast cores write and all of them read. Figures measured
on known boards are in `catalogue/machines/`.

## Measures

Nothing is assumed of a machine that can be measured on it.

- **Loading times.** Each time the gateway loads a model it notes how long it
  took. `load_s` on a channel is what its model takes on this machine (the
  median of the last five), or, before the first time, the least its file can
  take at the speed of the disk (`storage.read_mb_s` in the machine block,
  read once).
- **Benchmark.** `POST /moawee/v1/benchmarks` with `{"model": "lfm3-1.7b"}`, from
  the machine itself or a node's host, starts the model's engine with a few
  settings, keeps the best, and uses it from then on (`applied`; false where a
  machine file or a systemd service says otherwise). It answers when it is
  over, a minute or two later; the other models leave meanwhile and come back.
- **`measured`** on a model of `/v1/models` and on a channel: `load_s`, `threads`
  (`write`, `read`), `cores` when the fast ones alone do better, `write_tps`,
  `read_tps`, `realtime_factor` for `stt` and `tts`, `memory_mb`, `date`. A
  machine file (above) goes before it.

Where the gateway holds the engines, as many models stay loaded as the memory
takes. When one more needs room, the models that are not locked leave one by
one until there is enough: first the quickest to load again here, last those
kept warm.

## Connections

A channel's models need not run in MoaWee's own engines. A **connection**
points a machine at another program's API on the same machine or the home
network: LM Studio, Ollama, VoiceStudio, WanGP, FreeVideo. Its models join
the channels, next to the catalogue's, and clients use them the same way.

| Field | Meaning |
|---|---|
| `id` | short name, and the prefix of its models: `lmstudio/gemma-4-e4b` |
| `name` | display name |
| `kind` | the API it speaks (below); it does not change afterwards |
| `address` | where it answers, e.g. `http://127.0.0.1:1234/v1` |
| `key` | optional; stored on the machine, never returned: a connection says `has_key` |
| `channels` | the channels it may serve |
| `models` | per model, optional: `{"channels": [...]}` to move it to another channel, `{"hidden": true}` to leave it out |

| `kind` | Speaks | Serves |
|---|---|---|
| `openai` | OpenAI's routes: `/models`, `/chat/completions`, `/audio/transcriptions`, `/audio/speech` | `llm` and `translation`; `stt` and `tts` when its `channels` say so, since a server cannot be asked whether it has them |
| `voicestudio` | VoiceStudio's local API: OpenAI's audio routes, plus its own list of voices and its sound effects (when they are installed) | `tts`, `stt`, `sound` |
| `wangp` | WanGP's agent server (Model Context Protocol over HTTP), which the user switches on in WanGP: *Configuration > Agents > Enable MCP with Web UI*, then restart | `image`, `video`, `music`, `sound` |
| `freevideo` | FreeVideo's agent API; its `key` is the token in `agent/token` of FreeVideo's engine folder | `video`, `image` |

An address without a path gets its kind's: `/v1`, `/mcp` or
`/freevideo/agent/v1`. The last three kinds were written from the programs'
own code and are tested against programs that imitate them (the protocol of
`wangp` also against the real MCP library); **none has been tried with the
real program yet**.

- `voicestudio`: one name for the engine in use (`tts-1`, `whisper-1`), then
  its engines by name. `voices` in `/v1/models` lists the user's own voices.
- `wangp`: its models are the user's ready-made templates, `gen_image` being
  the default one and `gen_image/<template>` the others; for `sound`, the
  models that say they make sound effects. A model whose files are not on
  the disk is refused (`model_not_installed`): WanGP would download several
  gigabytes without a word.
- `freevideo`: `vdn-h3` for videos, `default-image` for the picture model
  chosen in FreeVideo. A video's sides are rounded to multiples of 32.

Administration, from the machine itself only, like the channel states:

| Route | Does |
|---|---|
| `GET /moawee/v1/connections` | every connection, whether it answers, its models |
| `POST /moawee/v1/connections` | add one |
| `PUT`, `DELETE /moawee/v1/connections/<id>` | change or remove one |
| `POST /moawee/v1/connections/<id>/test` | reach it now: answer time, models found, or why not |

Rules:

- **Models** appear in `/v1/models` as `<id>/<model>`, with `connection`,
  `channels`, and `memory_mb: null`: their memory is the other program's,
  MoaWee neither counts nor unloads it. Embedding models are left out. A
  model goes to the channel its name points to (`translation` for a name
  that says it translates, `stt` or `tts` likewise when the connection may
  serve them), the others to `llm`; `models` corrects a wrong guess.
- **A name the program does not list is refused** (`model_not_found`). Some
  programs answer an unknown name with whichever model they hold in memory:
  a typo would be served by another model without a word.
- **A channel with nothing of its own.** On a machine that has no model of
  its own for a channel, the channel's model is a connected one, one
  already in the program's memory first, until one is chosen.
- **Using one**: a client names it, or the administrator makes it a
  channel's active model (`PUT /moawee/v1/channels/<channel>` with
  `{"model": "lmstudio/gemma-4-e4b"}`); then `llm` means that model.
- **Streaming** passes through unchanged, token by token.
- **Local by default.** The address must be the machine itself or a private
  network address. What counts as local is one list, used everywhere MoaWee
  asks the question (connections, and later the plain port): loopback,
  private and link-local ranges, to which a machine can add its own, such
  as a VPN's (`MOAWEE_LOCAL_NETWORKS`). A public address would send what the user says and
  writes outside the home: refused with `connection_not_local` unless the
  connection is created with `"remote": true`.
- **Failures are named**: `connection_unreachable` (502) when the program
  does not answer, with its name and address; an error the program itself
  returns is passed on with `type: "upstream_error"` and its own status.
  Administration refuses with `connection_exists`, `connection_not_found`,
  `connection_not_local`, and `connected_model` when a connected channel is
  asked to lock or keep warm.
- `locked` and `warm` do not apply: MoaWee does not hold these models.
- **A fixed list of calls.** Some of these programs also offer, at the same
  address, to run code, read files or change their settings. MoaWee calls
  only what a channel needs (list models, generate, follow, fetch) and
  never passes an arbitrary call through, whatever a client sends.
- A kind is written for a program, not for a protocol: knowing how to talk
  to a program does not say which of its models makes a video. Each kind
  places the program's models in channels from the program's own
  description of them.

**A connection is not a node.** A connection calls another program's API:
MoaWee does not manage that program, count its memory or lock its models,
and the program knows nothing of MoaWee. A node is a MoaWee that has joined
a host, with pairing, and is managed by it ([network.md](network.md)).

- Another MoaWee can be either, never both for the same pair. Connected, it
  stays independent, with its own clients and administration. As a node it
  belongs to its host and closes to everyone else; a host refuses a
  connection to one of its nodes.
- When the other end is a MoaWee, only its own models are taken, not those
  it gets through its own connections: two machines connected to each other
  would otherwise list each other's lists without end.
- A node may have connections of its own, for instance a PC whose models
  run in LM Studio. Their models are that node's and keep their name
  (`lmstudio/gemma-4-e4b`). The same name declared by two machines is the
  same model in two places. A connection's `id` is unique on its machine
  only.

## Choosing the active model

Changing a channel's active model is an administration action, not a client
one: it goes through the panel (port 8890), the server's administration
page, not the gateway. A client that
wants a given model names it in its request.

## The catalogue

`catalogue/models.json` is the only place a model is described.

| Field | Meaning |
|---|---|
| `name` | display name |
| `channels` | one or several of the declared channels |
| `engine` | `llama.cpp`, `transcribe.cpp`, `piper`, `kokoro` |
| `files` | file names, never the files themselves |
| `memory_mb` | measured at the loading peak |
| `settings` | what the engine needs: sampling, load mode, threads |
| `languages`, `voices` | as in `/v1/models` |

The file also declares the channels, each with its display `name`, its
`streaming` grain and its default model. The four channels above must be
there: the routes are built on them. A new channel may leave out `role` and
`port` until the gateway has a route and a service for it; its models are
listed, and its states stored, but nothing is started. Adding a channel is adding an entry
there, plus a route in the gateway when no existing route fits.

Adding a model is adding an entry and its files. Thread counts measured on a
given board go in `catalogue/machines/`, not in the model's entry.

## Settings of a machine

Read from the environment when the gateway starts.

| Variable | Meaning |
|---|---|
| `MOAWEE_PORT`, `MOAWEE_HOST` | where the gateway listens (8884, every interface) |
| `MOAWEE_CLE` | one client key; none means open access on the local network |
| `MOAWEE_ORIGINES` | web pages allowed to call the gateway |
| `MOAWEE_CATALOGUE` | the catalogue file |
| `MOAWEE_STATE`, `MOAWEE_CONNECTIONS` | the files holding the channel states and the connections (`~/.config/moawee/`) |
| `MOAWEE_LOCAL_NETWORKS` | networks that count as local, beyond the private ones. The plain port answers these only (`not_local`, 403) |
| `MOAWEE_TLS_PORT` | the encrypted port of a host (8885), opened at its first pairing code ([network.md](network.md)) |
| `MOAWEE_HOME` | the folder that holds `chat/`, `plamo/`, `transcription/`, `piper/`… with their models (the home folder) |
| `MOAWEE_LAUNCHER` | `systemd` or `own`: who holds the engines, when the presence of `systemctl` is not the answer |
| `MOAWEE_MACHINE` | the machine file (`~/.config/moawee/machine.json`) |
| `MOAWEE_PILOTE` | `1`: the gateway loads and unloads the engines. `0`: engines are assumed to answer at their addresses. Unset on Windows: only what is connected is served |

Unset on Linux or macOS, engines are assumed to answer, as with `0`. On
Windows, only the text engine has been tried: see [install.md](install.md).

## Unchanged from version 1

The streaming format (SSE), `/v1/pipeline` and its fields, audio formats,
error format, the `insufficient_memory` refusal, the optional key and the
`Origin` rule.

## Planned

Not implemented yet; written here so that what is built now leaves room for
it. See the steps in [standardisation.md](standardisation.md).

- **`acceleration`** in the machine block of `/moawee/v1/capabilities`: one
  entry per accelerator the engines can use, `{"kind": "cuda", "device":
  "RTX 4070", "memory_mb": 12282, "memory_free_mb": 9100}`, with `kind`
  among `cuda`, `vulkan`, `rocm`, `metal`. An empty list means the
  processor only. Graphics memory counts in the tier, and
  `memory_free_mb` is read at each call, like the machine's own.
- **More about jobs**: `job.preview` events and `eta_s`; jobs passed on to a
  node; choosing a job channel's model as for the other channels; pictures
  and sounds given as input (`/v1/images/edits`, a video's first frame).
- **Stable names.** `locked`, `warm`, `off`, `awake`, `measured`, `storage` and
  `acceleration` are what a node reports to its host: they keep their name
  and meaning.
- **`/v1/realtime`**: OpenAI's WebSocket, offered on top of the sessions of
  "Speech to text while speaking", for programs that only speak it.

## Still open

- Whether a general model may be the active model of `translation`.
- `active` for `llm` when the machine's chosen model only fits alone: a request
  that names no model never loads it, so the gateway and the panel disagree.
