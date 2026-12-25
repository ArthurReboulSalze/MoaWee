# MoaWee network

How several MoaWee machines work together behind one address. The network at
home (stage 2) is written, in `pipeline/network.py`, `keys.py` and
`tls.py`; [Stages](#stages-and-their-place-in-the-plan) says what exists. The
rest is a design.

[spec-v2.md](spec-v2.md) is the reference for one machine; this document is
the reference for several, and says only what the network adds. Channels,
their states, connections, the catalogue and the machine profile are defined
there and not repeated here. The owner's decisions of 2026-12-22 are
integrated; what remains undecided is in [Still open](#still-open).

## The idea

Small specialised models run on small devices: speech to text on a phone,
speech on a second board, chat or video on the machine with a graphics card.
One machine, the **host**, is the only address clients know. Requests go to
the **node** the user assigned each model to.

This is worth more than spare memory. On one board, three models asked at the
same time share the cores (12.2 s together against 10.5 s one after the
other, see [performance.md](performance.md#three-models-at-once)). On three machines the steps of a chain really overlap.

## Principles

1. **One address, and only one.** Every client talks to the host, and the
   host relays. No client ever talks to a node. Nothing in a client changes
   when a node is added or lost.
2. **A node is a normal MoaWee.** Same gateway, routes, catalogue, states and
   memory rules as in spec v2. Networking is a role, not a second program.
3. **The user decides where models live.** MoaWee proposes; the user accepts
   or replaces.
4. **Each model runs whole on one machine.** A model is never cut in pieces
   across several machines.
5. **Nodes call the host**, not the reverse. Only the host needs a fixed
   address, an open port and a certificate; a phone whose address changes
   works the same at home and from outside.
6. **The node stays the judge of its own memory.** It can still answer
   `insufficient_memory` or `model_locked`; the host then tries elsewhere.
7. **Streaming passes through untouched**, piece by piece, never held back.
8. **In clear at home, encrypted outside, without exception.** And what is
   unsafe does not start, instead of warning.
9. **One level.** A node has one host and never forwards further.

## Roles

| Role | What it is |
|---|---|
| `standalone` | Today's MoaWee. The default. |
| `host` | Also keeps the list of nodes and routes requests. It counts as a node itself (`local`) and may hold no model. |
| `node` | Also keeps a link to its host and serves what the host sends. Usually one small device with one model. |

The role is a setting. The Orange Pi is the first host; any always-on machine
with a fixed address can be, and it need not be the strongest.

A paired node **accepts only its host**: its gateway stops listening on the
network, and work reaches it through its link alone. A MoaWee that is not
paired is a normal server, usable on its own; leaving its host makes a node
one again. Being revoked does not: a machine never opens itself to the
network because of what another one said.

## Nodes and connections

Two ways for a machine to use models that are elsewhere. They are not the
same thing.

| | Connection (spec v2) | Node (this document) |
|---|---|---|
| The other end | any program with an API: LM Studio, Ollama, WanGP, or a MoaWee | a MoaWee |
| Who calls | MoaWee calls it | it calls the host |
| Set up with | an address, sometimes a key | pairing |
| Reach | the same machine or the home network | anywhere, behind any router |
| Memory | the other program's: not counted, `memory_mb: null` | counted and managed by the node |
| `locked`, `warm`, `awake` | do not apply | apply, set from the host's panel |
| Model names | `<connection>/<model>` | the catalogue's id, the same on every machine |
| Encryption | what the other program offers | always TLS |

**Another MoaWee can be either, never both for the same pair.** As a
connection it stays independent, with its own clients and administration, and
its models are borrowed: this is also the simplest trial of two machines
(stage 1). As a node it belongs to its host and closes to everyone else. A
host refuses a connection to one of its own nodes.

**A node can have its own connections.** A PC that already runs LM Studio or
WanGP becomes a node with nothing but the gateway and those connections: the
earliest way to bring a big machine in. The host sees such models as the node
declares them: under the same name (`lmstudio/gemma-4-e4b`, no node in the
name, since clients do not know nodes), with `connection`, `memory_mb: null`
and no `locked` or `warm`. For them the host checks no room, proposes no
other place (they are where the connection is), and treats
`connection_unreachable` like any refusal: it tries elsewhere.

**Which one?** A program that already answers on the home network needs only
a connection from the host, and no MoaWee on its machine. A node is for a
machine that runs MoaWee's own engines, whose program should answer its own
machine only, that sits outside the home, or whose memory and states the host
must manage.

## How machines talk

```
 client (Handy, app, any OpenAI program)
    │  at home: http :8884 or https :8885      outside: https :8885 only
    ▼
 ┌──────────────────── host ────────────────────┐
 │ gateway :8884 plain, local network only      │──► its own engines and
 │         :8885 TLS, the only port ever opened │    connections (node "local")
 │ panel   :8890 administration, never opened   │
 └───────▲──────────────────────▲───────────────┘
         │   node-initiated TLS to :8885        │
     join, heartbeat, open lines for requests
   ┌─────┴─────┐          ┌─────┴─────┐
   │ node phone│          │ node pc   │   each: normal MoaWee + link
   │ stt       │          │ llm, video│
   └───────────┘          └───────────┘
```

8885 is a proposed number. The node keeps a few idle lines open to the host:
TLS connections it opened itself, which it asks to turn round
(`link/line`, answered `101 Switching Protocols`). From then on the host
writes ordinary HTTP requests on the line, and the node's own gateway
answers them there as if they came in by its port. A line is already open
when work arrives, so no connection time is added, and a node opens another
as soon as one is taken.

Nothing in a line is special to a channel: a chat answer, a piece of audio,
the progress of a job and a video file all cross it the same way (see [Going
through the host](#going-through-the-host)). A client that leaves closes the
line, which stops the node's model, as on one machine. An idle line costs
the host an open socket, not a thread.

The answer is passed on as it is produced. The request is read whole first
(30 MB at most, as today): the model's name can come after the audio in a
form, and nothing can be routed before it is known.

### Discovery on the local network

A MoaWee that looks for a host asks the local network with one small UDP
packet, and hosts answer it directly. The question carries the node's name,
version and tier, never a secret. This is the one place UDP is used, and
such packets never leave the local network. Only the host listens: a
Windows PC that joins needs no opening in its firewall.

- A host lists the nodes that asked lately as `detected`, with no address
  typed.
- A node that got an answer needs no address to join.
- **Detected is not accepted.** Any device on the network can announce
  anything. The host sends no request to a detected node, and a node obeys no
  host it merely hears. Only pairing creates trust.
- A machine whose owner allows it to be taken asks again every 5 s, and says
  so in its question: see [Adoption](#adoption-taking-a-machine-from-the-host).
- Outside the local network there is no discovery: address and port. They
  also remain the fallback at home, since some Wi-Fi networks block these
  packets.
- mDNS (`_moawee._tcp`) would do the same in a standard way, at several
  times the code with the standard library alone, and shares its port with
  the system's own service. It can be added later for other programs.

### Pairing

1. In the host's panel, **Add a node**, or click a detected one: a pairing
   code, valid 10 minutes, usable once, 60 random bits.
2. On the node: `python3 network.py join <code>` at home, or
   `python3 network.py join <code> <host>:<port>` from anywhere.
3. The node connects to the host's TLS port and notes the fingerprint of the
   key it finds there. It does not send the code: it sends a proof, an HMAC
   made with the code over that fingerprint. The host checks it against its
   real fingerprint and answers with its own proof and the node key (kept in
   a file only its user can read). A machine posing as the host has another
   key: its proof cannot match, and it learns neither the code nor a node
   key. From then on the node accepts that fingerprint only. **A valid code
   is enough**: the node is `online` at once.
4. Option: a **network password** on the host. It must then be set on each
   node too, and joining needs both the code and the password.
5. Option, off until the host has a network password: **the password
   alone**. The node proves it the same way, appears in the panel as asking
   to join, and one click accepts it. A password can be guessed at leisure by a machine that
   once posed as the host, which a 10-minute code does not allow: MoaWee
   asks for 12 characters at least, and stretches it (`hashlib.scrypt`).

Pairing and the link always use the TLS port, at home too: the code, the
password and the node key never travel in clear.

### Adoption: taking a machine from the host

With a code, somebody types on the node. A machine can also say once that
another one at home may manage it; from then on everything is done from the
host's panel. Its owner chooses, on that machine:

| `adoption` | Who can take it |
|---|---|
| `off` (default) | nobody: it needs a code |
| `open` | any MoaWee on the local network, in one click |
| `password` | one whose administrator types this machine's own password |

    python3 network.py adoption off|open|password    # or the panel, under Machines

1. While it is free, the machine asks the local network who is a host, with
   its name, its choice and a salt. It then tells each host that answers an id
   made for that host alone, and the host lists it in `detected`.
2. The administrator clicks **Add** (`python3 network.py add <machine>`),
   and types its password if it has one.
3. The host's next answer says that it wants the machine, and proves nothing:
   anybody may hear it. The machine calls it on the TLS port, and no other
   fingerprint than the one announced.
4. There, the machine shows the secret its id was made from (the id is its
   SHA-256), so nobody who only heard the id can come in its place. That
   secret is made for this host's key: a false host that is shown its own can
   do nothing with it at the real one. Then **the host proves first** that it
   knows the password, over the machine's nonce and its own fingerprint; then
   the machine proves it too, and gets its key, as with a code. A host that is
   wrong is told so, and learns nothing.

- An invitation is for one machine, once, for 15 seconds. After 10 wrong ones
  in 10 minutes a machine hears no more of them for a while.
- The password has 12 characters at least. Only a scrypt hash of it is kept, on
  the machine it protects; the host keeps nothing of it.
- A machine that has a host, or is one, is not free: nobody takes it. When its
  host removes it, it can be taken again.
- `open` is a real choice at home, and means what it says: any program on
  the network can take the machine, use its models, and close its channels.
  It opens neither its files nor its other settings.
- A name proves nothing: any device can announce itself under the name of the
  phone. The panel shows the address beside it. Whoever clicks on such an
  impostor and types the phone's password gives it something to try passwords
  on, slowly (`hashlib.scrypt`): a long one is worth it. Listening to the
  network gives nothing.

### What a node tells its host

Nothing new is invented: it is what spec v2 already makes a machine say.

| When | What |
|---|---|
| On joining, and again whenever it changes | Its **profile**: `/moawee/v1/capabilities` and `/v1/models` as spec v2 defines them, with the planned `acceleration` (and graphics memory), `storage.read_mb_s` and each model's `measured`. |
| Every 10 s, the **heartbeat** | The same profile, as it is now: free memory (`memory_free_mb`, of the machine and of each accelerator), each channel's model and state (`loaded`, `locked`, `warm`, `awake`), requests in progress. A few kB: telling apart what moves from what does not would save nothing. Running jobs, whether each connection answers, plugged in or on battery: later. |

| State of a node | Meaning |
|---|---|
| `detected` | heard on the local network, not paired: shown, never used |
| `asking` | proved the network password, waits for a click |
| `online` | paired and heard from in the last 30 s |
| `draining` | finishes its requests and jobs, gets no new one |
| `unhealthy` | 3 failed requests in a row; left alone 30 s, then retried |
| `offline` | no heartbeat for 30 s, or its link dropped |
| `revoked` | its key no longer works |

The host refuses a node whose `spec` differs from its own.

### Losing a node

| When it disappears | What the host does |
|---|---|
| Asleep or cut off without a word | Nothing is sent back to say so: after 30 s without a heartbeat the host closes the node's lines, which ends the requests waiting on them. |
| Before anything reached the client | Retries once on another node. The client sees nothing. |
| In the middle of a stream | Cannot be resumed: an `error` event with code `node_lost`, then the end. A partial text is never passed off as complete. |
| During the chain (`pipeline`) | Steps already received stay valid. A step that produced nothing yet is retried elsewhere. |
| While the user is speaking | Nothing is lost if another machine can listen: the session and its audio are on the host, which has the passage transcribed elsewhere. Otherwise the session ends with the error and the text heard until then. |
| During a job (planned), the link drops but the node keeps working | The job goes on. The host gives its last known state with `"stale": true`, not `failed`. On return the node reports its jobs and events resume. |
| During a job (planned), the node lost it (restart, power) | `failed`, code `node_lost`. Never restarted by itself, as spec v2 rules: the client decides. |
| No node left | `503 no_node_available`, saying why each node was ruled out. |

### When an address changes

Neither machine keeps the address of a node: it calls, so it can call from
anywhere. But when a device changes network, its open connections lead
nowhere and nothing tells either end so.

- **The node's address.** Its sign of life gets no answer within 10 s: it
  calls the host again and says so (`"fresh": true`). The host then drops the
  idle lines it had, and those in use from another address, whose requests
  fail at once (`node_lost`, or are done elsewhere if the model has a
  `fallback`). The node opens new lines. About 20 s at worst, during which it
  is still shown as online.
- **The host's address.** Nothing answers where it was: the node asks the
  local network, and keeps a new address only after finding the host's key
  there. The fingerprint is no secret, so an answer that merely repeats it
  is not enough. Outside the local network nobody can answer: the host needs
  a fixed address or a name.

Both were tried on one PC, with connections that stop without a word. On
25 December 2026 the Galaxy A70 changed Wi-Fi network by itself three times,
and so address, while MoaWee ran on it. After the first change it served
speech again from its new address, and after the third it was online again,
with nothing done on either machine. How long it was cut off was not measured.

### A host without any model

A host may have no model at all and leave everything to its nodes. Its
channels and models are then those of the nodes that are there. When the only
node that serves a channel is away, a request gets `503 node_offline`, « Phone
is not connected, last heard 40 s ago », and the channel is not listed until
the node is back. The assignments are kept, and nothing is to be done again.

## Routes

OpenAI's routes are unchanged, and MoaWee's own are under `/moawee/v1/`, as
spec v2 rules.

### For clients (client key)

No new route. On a host, `GET /moawee/v1/capabilities` and `GET /v1/models`
describe the whole group as one machine: a channel's `models` is the union
of the nodes, `loaded` is true when one node holds the model. Two fields are
added to capabilities, `"role": "host"` and `"nodes": 3`. Answers carry an
`X-MoaWee-Node: phone` header, for debugging. New error codes: `node_lost`
(502), `no_node_available` (503).

### For nodes (pairing code, then node key; TLS port only)

| Route | Purpose | Example |
|---|---|---|
| `POST /moawee/v1/link/join` | code → node key | below |
| `POST /moawee/v1/link/adopt` | the machine being taken shows who it is, the host proves that it may take it | `{"adoption": "5d0e…", "nonce": "b27a…"}` → `{"proof": "77ab…"}` |
| `POST /moawee/v1/link/heartbeat` | what moves, every 10 s | below |
| `POST /moawee/v1/link/leave` | the node goes, its key stops working | |
| `POST /moawee/v1/link/line` | open a line: `101`, then the host sends requests on it | `Upgrade: moawee-line` |

```json
{"proof": "9c1f…", "nonce": "b27a…", "name": "pc",
 "capabilities": {"spec": 2, "machine": {"tier": "large"}}, "models": []}
```
```json
{"proof": "41d0…", "node": "pc", "key": "mwn_Xk3…", "status": "online", "heartbeat_s": 10}
```
```json
{"capabilities": {"spec": 2, "machine": {"memory_free_mb": 21400}, "channels": {}}, "models": [], "rtt_ms": 3.1, "quick": true, "fresh": false}
```

Free graphics memory travels with it as spec v2 names it: one entry per
accelerator in `acceleration`, each with its `memory_free_mb`.

### For administration (from the host itself only)

Like the administration routes of spec v2: accepted from the machine
itself, relayed by the panel, never reachable from the network.

| Route | Purpose | Body → answer |
|---|---|---|
| `GET /moawee/v1/nodes` | every node, detected ones included | each node's profile and last heartbeat, plus `status`, `last_seen_s`, `rtt_ms` |
| `POST /moawee/v1/nodes/codes` | a pairing code; the first one makes the machine a host and opens its encrypted port | `{"name": "phone"}` → `{"code": "J7KQ-2M9X-TR4C", "expires_in_s": 600}` |
| `POST /moawee/v1/nodes/<id>/accept` | the click for a node that proved the network password, or that takes a detected machine | `{"password": "…"}`, that machine's own if it has one → `{"accepted": "phone"}`, and `node` once it is taken |
| `GET`, `PUT /moawee/v1/network` | this machine's role, name, network password, and `adoption` (no password is ever given back) | `{"password": "…"}`, or `{"adoption": "password", "adoption_password": "…"}` → the machine |
| `GET /moawee/v1/network/hosts` | the hosts heard at home | → `{"hosts": [{"name": "pi", "address": "192.168.1.40", "port": 8885}]}` |
| `POST /moawee/v1/network/join`, `/leave` | on the node: pair with a host, or leave it | `{"code": "J7KQ-2M9X-TR4C", "address": "192.168.1.40"}` → the machine |
| `PATCH /moawee/v1/nodes/<id>` | rename, drain | `{"draining": true}` → the node |
| `DELETE /moawee/v1/nodes/<id>` | revoke | → `{"revoked": "phone"}` |
| `PUT /moawee/v1/nodes/<id>/channels/<channel>` | a channel's states and active model on that node | `{"model": "piper", "warm": true}` → the channel |
| `POST /moawee/v1/nodes/<id>/benchmarks` | measure a model on that node | as spec v2's benchmark; progress streamed back |
| `POST /moawee/v1/nodes/<id>/models` | download a model there, on a click | `{"model": "kokoro"}` → `{"status": "downloading"}` |
| `GET`, `PUT /moawee/v1/placement` | which node serves which model | below |

`PUT …/nodes/<id>/channels/<channel>` and `POST …/nodes/<id>/benchmarks`
carry the body of spec v2's `PUT /moawee/v1/channels/<channel>` and
`POST /moawee/v1/benchmarks` to the node, untouched, and bring back the
node's answer, refusals included (`insufficient_memory`, `lock_too_large`,
`model_locked`, `channel_off`, `channel_not_found`). Spec v2 makes a node accept them from
its host, over their link. The host adds
only `node_not_found` (404) and `node_offline` (503), and sends a node no
request while it is being measured.

**Relieving a node that is slow.** The panel shows each node's processor load
and free memory. From there a channel is unloaded, set to a lighter model, or
closed (`{"off": true}`): a closed channel's model leaves what the node serves,
so requests for it go elsewhere when `fallback` says so, and are refused
otherwise.

Taking a machine adds three refusals: `password_needed` (400),
`wrong_password` (403), and `node_offline` (504) when it does not join within
15 s.

`GET /moawee/v1/placement` (`PUT` sends `assigned`):

```json
{"assigned": [{"model": "cohere-transcribe-2.0-nano", "node": "phone", "fallback": true},
              {"model": "wangp/wan-2.2", "node": "pc", "fallback": false}],
 "suggested": [{"model": "lfm3-1.7b", "node": "local"}, {"model": "plamo-3-translate", "node": "local"}]}
```

Client keys (`/moawee/v1/keys`) are in [Security](#security): one machine
needs them too.

## Where models live

**The user chooses.** In the panel, a model is assigned to a node; the usual
case is one small device carrying one model. An assigned model becomes the
active model of its channel on that node and is kept `warm` there, through
the route above: the node says no itself when it lacks the room, and then
nothing changes. A node keeps one model per channel. A host that has the
model too no longer serves it, except, with `fallback`, when the node cannot.
Without an assignment, a host serves by itself every model it has.

**Several nodes may have the model**: `then` lists those that come next, in
order, such as `"node": "pc", "then": ["phone"]`. The first one that is there
answers, then the host if it has the model. Only the first one keeps the model
in memory; the others load it when they are asked. A node that is removed
leaves its place to the next. `then` needs `fallback`, and sent without it, the
order chosen before is kept.

**A voice asked for chooses too.** A request to speak that names a voice, or a
language, goes to the first of them that has it. A node without it is passed
over, and keeps the rest of its work: nothing failed there. With `fallback`
off, the request is refused and the answer names the missing voice.

**`fallback` is on unless the user turns it off** (the owner's decision of
2026-12-23): while the node is away, the next machine that has the model takes
over, and with none the request is refused (`node_offline`). The panel asks when a
model is assigned, and later under the channel's Settings. In
`PUT /moawee/v1/placement`, a model sent without `fallback` keeps the choice it
had, and gets `true` when it had none.

Built so far: `assigned`, `fallback` and `then`. A node that closes its lines is
replaced at once; one that vanishes without a word (Wi-Fi lost) is replaced
after 30 s. A request it had is done again without it, unless its answer had
begun to reach the client. While it works on a request, a node gives a sign
of life every 2 s instead of 10: after 8 s without one, a request that
another machine can do is taken back. `suggested`, and choosing between
nodes by their room or their speed, come with stage 3.

**MoaWee only proposes**, for whatever the user has not assigned, and always
shows it as a proposal. It reads each node's profile:

- **Channels that answer as you wait** (`stt`, `tts`, `translation`, `llm`):
  the smallest node that has the model, has room for it and is fast enough
  by its `measured` figures (faster than real time for `stt` and `tts`).
  Biggest models first, so the big machine stays free.
- **Channels that generate** (`image`, `video`, `music`, `sound`): the
  fastest node by its `measured` figures, in practice the one with a
  graphics card. A machine with no accelerator is never proposed for them.
- **Room** is counted in the memory the model is charged to, the machine's
  or the graphics card's, as the profile says.
- **Loading time** counts: `measured.load_s`, or the model's size divided by
  `storage.read_mb_s`. On a slow disk a node where the model is already
  loaded or `warm` is preferred.
- A model that is only a node's connection is where that connection is:
  nothing to propose.

**Routing a request.** Candidates are `online` nodes that have the model.

1. The node the model is assigned to (or proposed for), then those of `then`.
2. If none can answer and `fallback` is on: the host, or a node where the model is
   already loaded, then one where it fits in free memory, then one where it
   fits after unloading what is neither `locked` nor in use.
3. Between equals: the node this client last used for this model (a chat
   model keeps its conversation cached), then fewest requests in progress,
   then best `measured` speed, then lowest network delay.

**States are per machine**, as spec v2 defines them, and the node enforces
them. The host never asks a node to unload a locked channel and never locks
anything itself. A node that answers `model_locked` or
`insufficient_memory` is skipped; the refusal reaches the client only when
no node is left.

**Measures start from the node's own benchmark** (`measured`, read as spec
v2 gives it), started from the host's panel. The host then refines them with
what it sees through the relay on real requests (time to the first piece,
speed): that includes the network and how busy the node is.

**Downloads** happen on an admin's click only, never by themselves. The
catalogue would need, per file, where to get it and its SHA-256; the node
checks free disk space before and the hash after.

## Going through the host

Every request passes through the host. This keeps one place for keys, limits
and the choice of node, and lets nodes open no port at all.

**No answer is held back.** The host reads what has arrived, writes it and
sends it at once, as the gateway already does for chat. It never waits for
the end, does not re-encode and does not compress; small pieces leave
immediately (`TCP_NODELAY` on both sides). The chain (`pipeline`) still runs
on the host, the only place that sees every step: text comes token by token
from one node, and each finished sentence goes to the speech node while the
next is being written. A test checks that pieces arrive spaced out through
the host, as spec v2 already asks for one machine.

**The cost, at home.** Estimates from ordinary network speeds, not
measurements: stage 1 exists to measure them.

| What | Added by the relay |
|---|---|
| Starting a request | about 1 ms wired, 2 to 10 ms over Wi-Fi: the link is already open |
| Each streamed piece | the same delay, once. Speed is unchanged: pieces are 50 to 250 ms apart |
| The audio of a dictation (18 s, about 0.6 MB as WAV) | 0.1 to 0.2 s over Wi-Fi, against about 5 s of transcription |
| A generated video of 100 MB | 20 to 40 s over Wi-Fi, a few seconds wired |
| Encryption between node and host | not noticeable |

Measured on one PC, host and node side by side, so without any network:
about 1 ms more per request, encryption included, and 4 to 6 ms with 600 kB
of audio.

Measured at home on 22 December 2026, a PC asking an Orange Pi whose node is
a Galaxy A70, both on 2.4 GHz Wi-Fi (the phone at -55 dBm), medians:

| Request | The Pi alone | The phone, by the Pi |
|---|---|---|
| Transcribe a 5 s sentence | 1.57 s | 1.83 s |
| Say it | 1.56 s | 1.48 s |
| Chat, LFM3 1.7B | 8.4 tokens/s (its own benchmark) | 9.0 to 10.3 pieces/s, the first after 0.7 to 1.0 s |

None of the 50 short requests of that series took more than 2.03 s. The phone
frozen in the middle of a transcription, the Pi took it back and answered
after 9.8 s in all, and no request failed.

One transcription, before a silent node was noticed quickly, took 10.5 s
instead of 1.9 s (22 December, 20:56:02). The phone's own test connection to
the router, unrelated to MoaWee, failed at 20:56:08: a cut of the Wi-Fi is
the most likely cause, not a proven one. On one PC, a link that stops for 2,
5, 9 or 12 s during a request adds exactly that time and nothing of
MoaWee's, so the delay is not made here. A node that has a replacement is
now given up after 8 s of silence.

**Four machines at home, 25 December 2026.** An Orange Pi as the host, and
three nodes: a Galaxy A70 on 2.4 GHz Wi-Fi, a Windows PC in use for other
things (Ryzen 9, 4 threads, low priority) and a Debian 13 computer
(i7-6600U, 2 threads, low priority). No graphics card. Every request went
through the Pi, with the same short sentences; medians of 8:

| The same work | The Pi itself | Galaxy A70 | Windows PC | Debian |
|---|---|---|---|---|
| Translate a sentence, PLaMo 3 | 1.10 s | 1.01 s | 0.85 s | 0.58 s |
| Say it, Piper | 0.72 s | 0.93 s | not tried | 0.31 s |
| Transcribe it | 1.41 s | 1.44 s | not tried | not tried |

- **Several requests at once** are what more machines help with. Speech,
  translation and transcription asked together: 3.4 to 4.0 s on the Pi alone,
  1.4 to 1.5 s with one machine for each (3 tries of each).
- **A chain** waits for one step before the next, so it gains little or
  loses. Transcribe, translate and say: 4.2 to 4.4 s on the Pi alone; with
  the three steps on three machines, 5.3 to 7.0 s while the PC was busy, and
  3.6 to 5.1 s later, with the PC freer and the phone on 5 GHz. Transcribe, answer, translate and say on four machines:
  6.9 to 8.4 s.

**When one of them fails**, the same day, translation being given to the
Debian computer while the other three machines had the same model:

| | Another machine may take over | It may not |
|---|---|---|
| Its gateway killed between two requests | the next one was done by the Pi in 0.9 s | refused after 5 s, in case it comes back |
| Killed in the middle of a whole answer | done again by the Pi, 14 s in all instead of 5 | not tried |
| Killed in the middle of a stream | the text so far, then the error `node_lost` | not tried |
| Frozen, so silent, during a whole answer | done again by the Pi, 21 s in all | not tried |
| Frozen after a stream was opened, before its first word | the error `node_lost`, after 30 s | not tried |
| Back online | the next request goes to it, none was lost | the request that waited was answered, in 4 to 6 s |

It was always the Pi that took over, never another node with the same
model: `then`, the order between nodes, was written after this trial.

**A phone with its screen off.** From 19:12 on 22 December to 1:13 the next
day, the Galaxy A70 tried a small connection to the router every 10 s, 2159
times, with the screen off almost all the time, partly on battery and partly
on mains: one failure (the one above), about 30 ms at the median, 1154 ms at
worst, no delay that a sleeping phone would explain. MoaWee ran on it until
1:16. The trial went on until 5:12 without another failure (3587 tries in
all), but with the screen on and games running, so that part proves nothing
about a sleeping phone. What this says is that Android kept the process and
its network awake. It does not measure a request sent by the host, nor how
long a model takes to answer after hours of idleness.

**A node that is switched on again** comes back by itself: seen on the A70 on
23 December at 3:42, after two and a half hours off, with nothing done on
either machine. Its address was the same.

In short: well under 1 % on a text answer, a few percent on a short
dictation, and a real wait only for big files over Wi-Fi.

**What makes it grow**

- **Big files.** They cross the network twice. A host on a cable, not on
  Wi-Fi, is what helps most. Compressed audio (Opus) is about ten times
  smaller than WAV.
- **A weak or busy host.** Relaying takes little processor, but on a board
  whose cores are all computing, a piece can wait some tens of milliseconds
  for its turn. A host that relays a lot should carry fewer models itself,
  or leave one core free.
- **The Internet.** A client outside reaches the host over the Internet in
  any case; nodes at home add only the home hop. A node that is itself
  elsewhere makes every piece cross the Internet twice: 20 to 100 ms more
  per piece, and its files limited by the home connection's upload speed.

**The price: one point of passage.** If the host stops, everything stops,
even though the nodes are fine. No automatic takeover is planned. What
limits the damage: the host is the most reliable always-on machine; its
settings (nodes, keys, placement, certificate) are a few files, so copying
them makes another machine the host with nothing to redo on the nodes; and
any node can leave and serve alone again.

### Audio while speaking

A session is made of ordinary requests ([spec-v2.md](spec-v2.md), "Speech to
text while speaking"), and **it stays on the host**, the machine the client
talks to. The host cuts at the pauses and gives each passage to the node as an
ordinary transcription. The node knows nothing of sessions.

- **Where the model runs is asked for each passage.** A node can leave in the
  middle of a session: with a `fallback`, the passage it held and the next ones
  are transcribed elsewhere, and the client sees nothing.
- The link carries whole passages, not the small pieces as they are recorded,
  and the previews of the sentence being spoken. A passage in clear audio is
  about 32 kB per second.

If `/v1/realtime` (WebSocket) is offered one day, it is the host, the
gateway the client talks to, that ends the WebSocket. The link needs none.

### Jobs: image, video, music, sound

**Not done yet.** A machine makes images, videos, music and sounds with its own
connections only. A host does not list its nodes' models for them, and
answers `400 model_not_supported` to a request that names one: ask that
machine itself, which a node allows from itself only.

What follows is the plan. Spec v2 defines jobs: `GET /moawee/v1/jobs/<id>`,
its `events` resumed with `Last-Event-ID`, its `content` fetched with `Range`.
They were shaped to cross a host, which adds little:

- **Starting** is a short relayed request. The job's id is the node's,
  unchanged.
- **The job lives on the node** that runs it, with its files, as spec v2
  says. The host keeps only a small record (id, client key, node, last known
  state), on disk, so that any later request about that id finds its node,
  also after the host restarts.
- **Following and fetching** are relayed requests. A dropped connection, on
  either side of the host, is resumed by the client with `Last-Event-ID` or
  `Range`; the host stores neither events nor files.
- The size limits of requests (30 MB) do not apply to results.
- A node that is `draining` finishes its jobs first.

## The star view

The entry of **Machines**, at the top of the administration page and in the
Status view of the app: the main machine (the host) in the centre, one branch
per other machine (a node). On a narrow screen the branches go down one side.

| Shown | Where it comes from |
|---|---|
| Each machine: name, kind, online or away and since when | `GET /moawee/v1/nodes`: `status`, `last_seen_s`, the profile |
| Free memory; for a machine that is away, as it was when last heard | heartbeat |
| What it serves (Listen, Translate, Chat, Speak), and what it could serve | `placement`, and the channels of its models |
| The branch: solid when online, grey and dashed when away, moving while a request passes; the delay, next to the state | `status`, `requests`, `rtt_ms` |
| Machines found but not added, or asking to join: dotted outline, **Add** or **Let it in** | `status: "detected"` and `adoption`, from discovery |
| On the page of a node: its host in the centre, itself marked "this machine" ("your server" in the app), and no other, since it knows of none | `GET /moawee/v1/network` |

Choosing a machine opens its settings, beside the star, under it, or over the
whole screen of a phone: give it a model or take it back, set the states of
its channels, rename it, remove it. The centre opens the host's own channels.
A machine that is away can still be opened: what is known of it is shown, and
what needs it is greyed, with the reason. Reading again changes neither what
is open, nor the focus, nor a choice being made.

Not shown, because nothing gives it yet: graphics cards, battery, running
jobs, and the state of each model rather than of each channel.

**One view for the page and the app**: `panneau/machines.js` and
`machines.css`. The panel puts both in the page it serves, so it has no route
more; the app is built with the same files (`interface/tauri.conf.json`,
`interface/android/build.py`). Each gives `MACHINES.monter` its own way of
reaching the panel. Drawn in SVG, without a library. Names come from other
machines and are only ever written as text.

## Security

The order of work is the plan's: [standardisation.md](standardisation.md),
Security 1 (engines answer the machine only, done), 2 (a password on the
administration page) and 3 (keys and encryption on the gateway). This
section is the reference for point 3, for one machine as for several, and
adds what only a network needs.

### Keys

`Authorization: Bearer <key>` everywhere: it is the only thing every OpenAI
client can send, and it is enough. There is no home-made key scheme; what is
MoaWee's own is how keys are made, scoped, stored and revoked.

| Secret | Held by | Opens | Needed by |
|---|---|---|---|
| client key `mwc_…` | one per program or device | the OpenAI routes, the chain, capabilities | one machine too |
| panel password (option) | the admin | the panel, the only way to the admin routes | one machine too |
| node key `mwn_…` | one per node | `/moawee/v1/link/*` only | the network |
| pairing code | typed once | `link/join`, 10 minutes, one use | the network |
| network password (option) | the host and each node | required with the code to join | the network |
| a machine's own password (option) | whoever takes it | taking that machine, from a host at home | the network |

- Client keys are managed from the machine itself: `GET`, `POST`, `DELETE
  /moawee/v1/keys`; `{"name": "handy-desktop"}` → `{"id": "k_3", "key":
  "mwc_9fQ…"}`, shown once.
- Keys are 256 random bits. The machine keeps only their SHA-256, in a file
  outside the repository, with a name and the last use; passwords are kept
  hashed (`hashlib.scrypt`). Revoking is deleting one line: immediate, and
  nobody else is affected.
- `MOAWEE_CLE`, today's single shared key, keeps working as one client key.
- On the plain port at home, today's rule stays: with no key defined, access
  is free; once a key exists, one is required, except from the machine
  itself on the administration routes, where keys are made. On the TLS port
  a key is always required.

### What the encrypted port refuses

Reviewed on 23 December 2026: pairing, keys, the TLS port. Each line has its
test in `tests/test_network.py`.

| Someone who… | gets |
|---|---|
| uses a code twice, late, or at the same moment as another machine | one machine is paired, the others are refused |
| tries codes or network passwords | after 10 wrong ones in 10 minutes, `429 too_many_tries` for that address; the others are still heard |
| sits between a node and its host while they pair, or poses as the host | nothing: the proofs name the host's key |
| repeats the host's fingerprint to a node that looks for it | nothing: the node checks the key before it keeps the address |
| heard the id of a machine being taken, and comes in its place | `403`: it does not have the secret behind that id |
| says it wants a machine, to be shown its secret and use it at the real host | `403`: that secret is made for one host's key |
| poses as a host to take a machine that has a password | nothing: it must prove the password first, and 10 wrong proofs close the door for a while |
| pairs under the name of another node | another id; and a name that a revoked node had comes without its models |
| has the key of a revoked node, or a client key | 401 everywhere on this port; a node's key opens nothing on the plain port |
| opens many connections, or speaks very slowly | 24 connections at most for one address out of 64; 20 s to say who it is, then it is cut |
| sends a malformed discovery packet | no answer, and the next ones are heard |

What it does not protect from: whoever copies a node's files has its key,
until that node is revoked. And a paired node is trusted: it hears what it is
sent, and says itself which models it has.

### In clear at home, encrypted outside

| Path | Encryption |
|---|---|
| Client → host, local network | Optional: plain on 8884, or TLS on 8885. In clear, someone listening on the Wi-Fi can read the key and the text. |
| Node ↔ host, anywhere | Always TLS. |
| Anything from outside the local network | Always TLS, no exception. |
| Administration page | Always HTTPS, local network only. |

It holds by construction, not by configuration: the plain port refuses any
caller that is not local, as spec v2 defines local; a paired node listens on the
network for nobody; the router only ever forwards the TLS port.

### Opening MoaWee to the Internet

Like a game server: one port opened on the router. Unlike most game servers:
encrypted and locked by a key, or it does not start.

**What the user does**

1. Gives the host a fixed address on the local network (a reservation in the
   router).
2. In the router, forwards **one TCP port** to the host's port 8885. Nothing
   else: never 8884, the panel (8890) or an engine port.
3. Turns on Internet access in the panel, which shows the address to give to
   clients and nodes.

**TCP, not UDP.** MoaWee speaks HTTPS, which runs on TCP, and that is what
every OpenAI-compatible program expects. Games use UDP because a late packet
is useless to them, so they prefer to lose it. A sentence or an audio file
must arrive whole and in order, which is exactly what TCP guarantees and
what streaming relies on. UDP is only used for discovery at home.

Some Internet offers share one public address between customers (common on
4G and 5G boxes): no port can be opened there, and a VPN is the only way.

**The certificate.** The TLS port presents a certificate from the home
authority the panel already uses. What a caller checks depends on where it
is:

| Way | Needs | Works for |
|---|---|---|
| **By name, at home** | The home authority installed on the device, as for the panel today. | Every program on that device, at home. |
| **By fingerprint** | Nothing. Clients and nodes are given the fingerprint of the host's key with its address, and check it at every connection, as SSH does. It works with a bare IP address and survives a change of IP, and a renewed certificate as long as the key is kept. | MoaWee's own clients (Handy, the app) and nodes, at home or outside. Not other programs. |
| **Public name** | A free dynamic name that follows the home IP, and a Let's Encrypt certificate renewed automatically. | Every program, from outside. |
| **Public IP certificate** | Let's Encrypt issues them since January 2026: valid 160 hours, proved by an HTTP or TLS challenge only (so a second port, 80 or 443, open at each renewal), and void when the IP changes. | Every program, but only with a fixed IP. The least practical at home. |

**Python's web server, exposed.** The gateway is built on Python's
`http.server`, which its documentation says is not recommended for
production. Two layers answer that.

1. *The TLS port is hardened, always:*
   - TLS 1.2 or later only (done by OpenSSL, not by Python code);
   - a valid key before anything else: without one, every path answers 401
     and the body is not read;
   - only the client routes and the node link exist on it; the admin routes
     are not there at all;
   - limits on simultaneous connections, on the time to say who one is and
     on sizes (all done), and on requests in progress per key;
   - an address that presents wrong codes or passwords is ignored for a while
     (done);
   - no software version in the answers;
   - it refuses to start without a certificate and at least one key.

   What an unknown caller can reach is then the TLS handshake and the
   reading of the request headers, nothing more.
2. *A small server made for the Internet in front* (Caddy, nginx), for an
   opened port: it takes the unknown traffic, limits rates, and obtains and
   renews a public certificate by itself. It must be set not to buffer, or
   streaming is lost, and to pass the lines' `Upgrade`. The gateway's TLS
   port then listens on the machine only.

**A VPN** between your devices (WireGuard, Tailscale) remains the safer
option: nothing is opened and a phone on mobile data behaves as at home. It
is an option the user sets up. MoaWee needs one thing for it: a VPN's
addresses are not always in the usual private ranges (Tailscale's are not),
so they are added to what counts as local (`MOAWEE_LOCAL_NETWORKS`, spec
v2), or the plain port refuses them.

**Never reachable from the Internet:** the plain port, the panel, an engine
port, a node, a connection's program. A node sees the audio and the text it
serves: pair only devices you own. Nothing about requests is logged.

## What exists already

Looked up in December 2026. Nothing fits as is: the complete systems target
GPU servers and need a database; the light ones only route chat.

| Project | What it does | Taken from it |
|---|---|---|
| **LocalAI**, distributed mode | Workers register and dial the frontend. Needs PostgreSQL and NATS. | Single-use join codes stored as a hash; a node credential kept after joining; "already loaded, then free memory, then evict idle". Its peer link is clear text unless TLS is switched on: the opposite here. |
| **LocalAI**, federation | One model name served by several instances; "least busy"; a failing member is skipped. | The tie-break; skip and retry. |
| **GPUStack** | Server, workers, gateway; a scheduler that filters then scores; keys with scopes. Containers, GPUs, PostgreSQL. | Preferring nodes that already have the files; first-chunk and idle-stream timeouts; a join command carrying a certificate checksum. |
| **llama.cpp** RPC | Cuts one model across hosts. Its README calls it fragile and insecure and says never to run it on an open network. | Nothing: see principle 4. |
| **llama.cpp** router mode, **llama-swap** | Load and unload several models behind one address; llama-swap also proxies audio, images and realtime, and can route to peers. | A static list of peers: what a connection to another MoaWee is. |
| **Olla** | Load balancer over several backends: health states, circuit breaker, sticky sessions. | The node states; "3 failures, 30 s rest". |
| **LiteLLM** proxy | One key per user, with limits. Too heavy for a small board. | One revocable key per client. |
| **exo** | Devices find each other and split one model. Apple-centred. | Discovery. |
| **Wyoming** (Home Assistant) | Small voice services over a LAN; each describes its models on request; no authentication, by design. | A Wyoming-to-OpenAI bridge exists, so Home Assistant could use MoaWee. |

## Stages, and their place in the plan

The network is a track of its own beside the seven steps of
[standardisation.md](standardisation.md). Each stage works alone and leaves
the previous one working.

| Stage | What | Needs from the plan |
|---|---|---|
| 1 | **Two machines, by hand.** The host gets a connection to another program or MoaWee and borrows its models. No network code at all. Works today. Enough to measure what spreading the chain gains and what the relay costs. | Step 1 (connections) |
| 2 | **The network at home**, in pieces (below). The TLS port, node keys, discovery, pairing, the link, nodes closed to everyone but their host. A PC can join through its own connections. | Security 2 for what the panel shows; its own part of Security 3 |
| 3 | **The panel.** The star view, assigning models, states per node, measuring a node from the host, proposals from the profiles. | Step 2 (profile and benchmark); step 3 for `awake` |
| 4 | **Internet.** The TLS port opened on the router, hardened; by fingerprint for MoaWee's clients and nodes, then a public name for other programs. The VPN documented as the alternative. | Security 3 only |
| 5 | **The rest, as the plan delivers it.** Audio while speaking through the host (done); a phone or an x86 machine running its own engines; jobs on a node; downloads on a click. | Step 4; step 5 (the launcher); step 6; none |

The local network comes first; the Internet (stage 4) waits.

**What stage 1 can and cannot do today.** A connection to another MoaWee
gives that machine's own models, not those of its connections (the rule
that keeps two machines from listing each other for ever). A Windows PC has
only connections so far, so a board connected to the MoaWee of that PC finds
nothing: the board connects to the PC's program (LM Studio) directly. The
other way round, the PC's MoaWee can borrow every model of the board.

### Stage 2 in pieces

| Piece | What it gives | State |
|---|---|---|
| a. **Hook** in the gateway | Models served elsewhere go through one object: the connections and the nodes. Nothing changes for a machine alone. | done |
| b. **TLS port and keys** | Port 8885 answers a node with a valid key, and nothing else: no client route on it yet. Client keys for the plain port. | done |
| c. **Pairing** | A code made on the host by a command, `network.py join` on the node, a node listed and revoked. | done |
| d. **Lines and heartbeat** | The node's models are in the host's list and serve its channels, streaming included; a node that sleeps is seen. | done |
| e. **Panel** | Add, list, rename, revoke a node; give it a model; set its channels. Without a password on the panel, whoever is on the Wi-Fi can do the same, and could add a node that hears the voice: the panel says so, the owner decides. | done |
| f. **Discovery** | No address to type. | done |
| g. **Adoption** | A machine that allows it is taken from the host's panel, with or without a password of its own. | done |

**The smallest useful network is a to d**: the board as host, the PC as
node, its models usable by every client of the board, LM Studio answering
the PC only. Assigning a model to a node, with another machine taking over
while it is away, came with piece e; choosing between several nodes and the
proposals are left to stage 3.

**Without a second machine**, two gateways on one computer (their own ports,
state files and fake engines) test everything but the network itself. Two
devices are needed for: real delays over Wi-Fi, discovery, firewalls, a node
that sleeps or really changes network, and what the relay costs a weak host.

## Still open

For the owner:

1. **A server in front of the opened port** (Caddy, nginx): recommended here,
   not required. Should MoaWee require it?
2. **Generated files**: they stay on the node that made them, 24 hours by
   default, so that node must stay on until they are fetched. Should the
   host keep a copy when it has the disk for it?

For the implementation:

- Pinning a key's fingerprint in Handy and in the app.
- The host's certificate is made by the `openssl` command, since Python's
  standard library cannot. A host without that command must be given one.

## Sources

- LocalAI: [distributed mode](https://localai.io/docs/administration/distributed-mode/), [federation](https://localai.io/docs/administration/federation/)
- GPUStack: [architecture](https://docs.gpustack.ai/latest/architecture/), [scheduler](https://docs.gpustack.ai/latest/scheduler/), [API keys](https://docs.gpustack.ai/latest/user-guide/api-key-management/)
- llama.cpp: [RPC README](https://github.com/ggml-org/llama.cpp/blob/master/tools/rpc/README.md), [SECURITY.md](https://github.com/ggml-org/llama.cpp/blob/master/SECURITY.md), [server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- [llama-swap](https://github.com/mostlygeek/llama-swap); Olla: [overview](https://thushan.github.io/olla/concepts/overview), [load balancing](https://thushan.github.io/olla/concepts/load-balancing)
- [LiteLLM](https://github.com/BerriAI/litellm); [exo](https://github.com/exo-explore/exo)
- [Wyoming protocol](https://github.com/OHF-Voice/wyoming), [wyoming-openai](https://pypi.org/project/wyoming-openai/)
- Let's Encrypt: [6-day and IP address certificates](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability.html), [first IP address certificate](https://letsencrypt.org/2025/07/01/issuing-our-first-ip-address-certificate.html)
- Python: [`http.server`](https://docs.python.org/3/library/http.server.html)
