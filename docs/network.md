# MoaWee network

How several MoaWee machines work together behind one address. A design, not
code: nothing here is implemented. It builds on [spec-v2.md](spec-v2.md).
The owner's decisions of 2026-12-22 are integrated; what remains undecided
is in [Still open](#still-open).

## The idea

Small specialised models run on small devices: speech to text on a phone,
speech on a second board, chat on the biggest machine. One machine, the
**host**, is the only address clients know. Requests go to the **node** the
user assigned each model to.

This is worth more than spare memory. On one board, three models asked at the
same time share the cores (12.2 s together against 10.5 s one after the
other, see the README). On three machines the steps of a chain really overlap.

## Principles

1. **One address, and only one.** Every client talks to the host, and the
   host relays. No client ever talks to a node. Nothing in a client changes
   when a node is added or lost.
2. **A node is a normal MoaWee.** Same gateway, routes, catalogue and memory
   rules. Networking is a role, not a second program.
3. **The user decides where models live.** MoaWee proposes; the user accepts
   or replaces.
4. **Each model runs whole on one machine.** A model is never cut in pieces
   across several machines.
5. **Nodes call the host**, not the reverse. Only the host needs a fixed
   address, an open port and a certificate; a phone whose address changes
   works the same at home and from outside.
6. **The node stays the judge of its own memory.** It can still answer
   `insufficient_memory` or `model_locked`; the host then tries elsewhere.
7. **Streaming passes through untouched**, piece by piece, never buffered.
8. **In clear at home, encrypted outside, without exception.** And what is
   unsafe does not start, instead of warning.
9. **One level.** A node has one host and never forwards further.

## Roles

| Role | What it is |
|---|---|
| `standalone` | Today's MoaWee. The default. |
| `host` | Also keeps the list of nodes and routes requests. It counts as a node itself (`local`) and may hold no model. |
| `node` | Also keeps a connection to its host and serves what the host sends. Usually one small device with one model. |

The role is a setting. The Orange Pi is the first host; any always-on machine
with a fixed address can be, and it need not be the strongest.

A paired node **accepts only its host**: its gateway stops listening on the
network, and work reaches it through its link alone. A MoaWee that is not
paired is a normal server, usable on its own; `moawee leave`, or being
revoked, makes a node one again.

A node is a full MoaWee because the gateway is already light
(standard-library Python); a lighter agent would be a second code base
re-implementing memory rules, lock, warm and streaming. A second Orange Pi
can be a node as soon as stage 1 exists. An Android phone (Termux) waits for
the Python launcher of the standardisation (step 3); it sleeps, heats and
changes address, so it must be free to come and go, and it reports whether
it is plugged in.

## How machines talk

```
 client (Handy, app, any OpenAI program)
    │  at home: http :8884 or https :8885      outside: https :8885 only
    ▼
 ┌──────────────────── host ────────────────────┐
 │ gateway :8884 plain, local network only      │──► its own engines (node "local")
 │         :8885 TLS, the only port ever opened │
 │ panel   :8890 administration, never opened   │
 └───────▲──────────────────────▲───────────────┘
         │   node-initiated TLS to :8885        │
   join, heartbeat, "next job", streamed result
   ┌─────┴─────┐          ┌─────┴─────┐
   │ node pi-2 │          │ node phone│   each: normal MoaWee + link
   │ tts       │          │ stt       │
   └───────────┘          └───────────┘
```

8885 is a proposed number for the TLS port. The node keeps a few idle
requests open to the host (`link/next`). The host
answers one with a job; the node runs it on its own gateway at `127.0.0.1`
and streams the result back. A request is already open when work arrives, so
no connection time is added. LocalAI's distributed mode works the same way.
(Stage 1 is simpler: the host calls the node's ordinary routes directly.)

### Discovery on the local network

Every MoaWee announces itself on the local network (DNS-SD over mDNS,
service `_moawee._tcp`): name, role, port, version, tier, paired or not.
This is the one place UDP is used, and such packets never leave the local
network.

- A host lists the nodes it hears as `detected`, with no address typed.
- A node that hears a host needs no address to join it.
- **Detected is not accepted.** Any device on the network can announce
  anything. The host sends no request to a detected node, and a node obeys no
  host it merely hears. Only pairing creates trust.
- Outside the local network there is no discovery: address and port. They
  also remain the fallback at home, since some Wi-Fi networks block these
  announcements.

### Pairing

1. In the host's panel, **Add a node**, or click a detected one: a pairing
   code, valid 10 minutes, usable once. It carries the fingerprint of the
   host's certificate.
2. On the node: `moawee join <code>` at home, or
   `moawee join <host>:<port> <code>` from anywhere.
3. The node connects to the host's TLS port, checks the fingerprint, sends
   the code and its capabilities, and receives its node key (kept in a file
   only its user can read). **A valid code is enough**: the node is `online`
   at once.
4. Option: a **network password** on the host. It must then be set on each
   node too, and joining needs both the code and the password.

Pairing and the link always use the TLS port, at home too: the code, the
password and the node key never travel in clear.

### Heartbeat and states

Every 10 s the node sends its free memory, what is loaded, locked and warm,
its requests in progress and its power state.

| State | Meaning |
|---|---|
| `detected` | heard on the local network, not paired: shown, never used |
| `online` | paired and heard from in the last 30 s |
| `draining` | finishes its requests, gets no new one |
| `unhealthy` | 3 failed requests in a row; left alone 30 s, then retried |
| `offline` | no heartbeat for 30 s, or its link dropped |
| `revoked` | its key no longer works |

The host refuses a node whose `spec` differs from its own.

### Losing a node

| When it disappears | What the host does |
|---|---|
| Before anything reached the client (streamed or not) | Retries once on another node. The client sees nothing. |
| In the middle of a stream | Cannot be resumed: an `error` event with code `node_lost`, then the end. A partial text is never passed off as complete. |
| During the chain (`pipeline`) | Steps already received stay valid. A step that produced nothing yet is retried elsewhere. |
| No node left | `503 no_node_available`, saying why each node was ruled out. |

## Routes

OpenAI's routes are unchanged. Everything else is under `/moawee/v1/`, as in
spec v2.

### For clients (client key)

Nothing new. On a host, `GET /moawee/v1/capabilities` and `GET /v1/models`
describe the whole group as one machine: `models` is the union of the nodes,
`loaded` is true when one node holds the model. Two fields are added:

```json
{"server": "moawee", "spec": 2, "role": "host", "nodes": 3, "machine": {"tier": "tiny"}, "channels": {}}
```

Answers carry an `X-MoaWee-Node: phone` header, for debugging. New errors:

```json
{"error": {"message": "Node 'phone' stopped answering while writing. The text received is incomplete.",
           "type": "server_error", "code": "node_lost"}}
```

### For nodes (pairing code, then node key; TLS port only)

| Route | Purpose | Example |
|---|---|---|
| `POST /moawee/v1/link/join` | code → node key | below |
| `POST /moawee/v1/link/heartbeat` | live state, every 10 s | below |
| `POST /moawee/v1/link/next` | wait for a job (25 s at most, `204` when none) | `{"id": "j_81f3", "method": "POST", "path": "/v1/audio/transcriptions"}` in a header; the body is the client's, byte for byte |
| `POST /moawee/v1/link/jobs/<id>` | stream a job's result back | `{"status": 200, "content_type": "text/event-stream"}`, then the engine's answer unchanged, in chunks |

```json
{"code": "J7KQ-2M9X-TR4C", "password": "optional", "name": "phone", "capabilities": {"spec": 2, "machine": {"tier": "small"}}}
```
```json
{"node": "phone", "key": "mwn_Xk3…", "status": "online", "heartbeat_s": 10}
```
```json
{"memory_free_mb": 2310, "busy": {"stt": 1}, "power": {"plugged": true, "battery": 0.84},
 "installed": ["cohere-transcribe-2.0-nano"],
 "channels": {"stt": {"model": "cohere-transcribe-2.0-nano", "loaded": true, "locked": false, "warm": true}}}
```

### For administration (from the host itself only)

Like `PUT /moawee/v1/channels/<channel>` in spec v2: accepted from the
machine itself, relayed by the panel, never reachable from the network.

| Route | Purpose | Body → answer |
|---|---|---|
| `GET /moawee/v1/nodes` | every node, detected ones included | below |
| `POST /moawee/v1/nodes/codes` | a pairing code | `{"name": "phone"}` → `{"code": "J7KQ-2M9X-TR4C", "expires_in_s": 600}` |
| `PATCH /moawee/v1/nodes/<id>` | rename, drain | `{"draining": true}` → the node |
| `DELETE /moawee/v1/nodes/<id>` | revoke | → `{"revoked": "phone"}` |
| `PUT /moawee/v1/nodes/<id>/channels/<channel>` | lock or warm on that node | `{"locked": true}` → as spec v2, same refusals |
| `POST /moawee/v1/nodes/<id>/models` | download a model there, on a click | `{"model": "kokoro"}` → `{"status": "downloading"}` |
| `GET`, `PUT /moawee/v1/placement` | which node holds which model | below |
| `GET`, `POST`, `DELETE /moawee/v1/keys` | client keys | `{"name": "handy-desktop"}` → `{"id": "k_3", "key": "mwc_9fQ…"}`, shown once |

`GET /moawee/v1/nodes`:

```json
{"nodes": [
  {"id": "local", "role": "host", "status": "online", "machine": {"tier": "tiny", "memory_mb": 3847}, "memory_free_mb": 1900,
   "channels": {"translation": {"model": "plamo-3-translate", "loaded": true, "locked": false, "warm": true,
                                "busy": 0, "speed": {"tokens_per_s": 18.5, "first_ms": 420}}}},
  {"id": "phone", "role": "node", "status": "online", "last_seen_s": 4, "rtt_ms": 6, "power": {"plugged": true},
   "machine": {"tier": "small", "memory_mb": 5630}, "memory_free_mb": 2310,
   "channels": {"stt": {"model": "cohere-transcribe-2.0-nano", "loaded": true, "locked": false, "warm": true,
                        "busy": 1, "speed": {"realtime_x": 5.1, "first_ms": 900}}}},
  {"id": "pi-3", "role": "node", "status": "detected", "address": "192.168.1.52:8884", "machine": {"tier": "tiny"}}]}
```

`GET /moawee/v1/placement` (`PUT` sends `assigned`):

```json
{"assigned": [{"model": "cohere-transcribe-2.0-nano", "node": "phone", "fallback": true},
              {"model": "piper", "node": "pi-2", "fallback": true}],
 "suggested": [{"model": "lfm3-1.7b", "node": "local"}, {"model": "plamo-3-translate", "node": "local"}]}
```

## Where models live

**The user chooses.** In the panel, a model is assigned to a node; the usual
case is one small device carrying one model. The host checks that the node
has the model and the room, and refuses with the figures otherwise
(`409 placement_too_large`). An assigned model becomes the active model of
its channel on that node and is kept `warm` there.

**MoaWee only proposes.** For whatever the user has not assigned, the host
suggests a node: the smallest one that has the model installed, has room for
it and is fast enough (faster than real time for `stt` and `tts`), biggest
models first. The suggestion applies until the user assigns something else,
and it is always shown as a suggestion.

**Routing a request.** Candidates are `online` nodes that have the model.

1. The node the model is assigned to (or suggested for).
2. If it cannot answer and `fallback` is on: a node where the model is
   already loaded, then one where it fits in free memory, then one where it
   fits after unloading what is neither `locked` nor in use.
3. Between equals: the node this client last used for this model (a chat
   model keeps its conversation cached), then fewest requests in progress,
   then best measured speed, then lowest network delay.

**Lock and warm are per machine**, as spec v2 defines them, and the node
enforces them. The host never asks a node to unload a locked channel and
never locks anything itself. A node that answers `model_locked` or
`insufficient_memory` is skipped; the refusal reaches the client only when
no node is left.

**Measured speed** needs no benchmark run: the host times real requests
(first piece, tokens per second, audio seconds per second) and keeps a
moving average per node and model. Before that, `catalogue/machines/`, then
the tier.

**Downloads** happen on an admin's click only, never by themselves. The
catalogue would need, per file, where to get it and its SHA-256; the node
checks free disk space before and the hash after.

## Going through the host

Every request passes through the host. This keeps one place for keys, limits
and the choice of node, and lets nodes open no port at all. What it costs:

**Nothing is held back.** The host reads what has arrived, writes it and
sends it at once, as the gateway already does for chat. It never waits for
the end of an answer, does not re-encode audio and does not compress. Small
pieces leave immediately (`TCP_NODELAY` on both sides). The chain
(`pipeline`) still runs on the host, the only place that sees every step:
text comes token by token from one node, and each finished sentence goes to
the speech node while the next is being written. A test checks that pieces
arrive spaced out through the host, as spec v2 already asks for one machine.

**The cost, at home.** Estimates from ordinary network speeds, not
measurements: stage 1 exists to measure them.

| What | Added by the relay |
|---|---|
| Starting a request | about 1 ms wired, 2 to 10 ms over Wi-Fi: the link to the node is already open |
| Each streamed piece | the same delay, once. Speed is unchanged: pieces are 50 to 250 ms apart (4 to 18 tokens/s) |
| The audio of a dictation (18 s, about 0.6 MB as WAV) | 0.1 to 0.2 s over Wi-Fi, against about 5 s of transcription |
| Encryption between node and host | not noticeable |

In short: well under 1 % on a text answer, a few percent on a short
dictation.

**What makes it grow**

- **Big audio.** The file crosses the network twice. 30 MB, the largest
  accepted, adds 5 to 12 s over Wi-Fi. Compressed audio (Opus) is about ten
  times smaller, and the host passes the file on while it is still arriving
  whenever the request names its model before the file.
- **A weak or busy host.** Relaying takes little processor, but on a board
  whose cores are all computing, a piece can wait some tens of milliseconds
  for its turn. A host that relays a lot should carry fewer models itself,
  or leave one core free.
- **The Internet.** A client outside reaches the host over the Internet in
  any case; nodes at home add only the home hop. A node that is itself
  elsewhere makes every piece cross the Internet twice: 20 to 100 ms more
  per piece, and its audio limited by the home connection's upload speed.

**The price: one point of passage.** If the host stops, everything stops,
even though the nodes are fine. No automatic takeover is planned. What
limits the damage: the host is the most reliable always-on machine; its
settings (nodes, keys, placement, certificate) are a few files, so copying
them makes another machine the host with nothing to redo on the nodes; and
any node can leave and serve alone again.

## The star view

A window of the administration page: the host in the centre, one node at the
end of each branch.

| Shown | Where it comes from |
|---|---|
| Each node: name, kind of machine, state (colour) | `GET /moawee/v1/nodes`: `status`, `machine` |
| Memory: a bar, used against total | `memory_free_mb`, `machine.memory_mb` |
| Its models, with loaded, warm, locked marks | `channels`, and `placement` for what is assigned |
| Requests in progress, measured speed | `busy`, `speed` |
| The branch: solid when online, grey when offline, moving when a request passes; the delay written on it | `status`, `rtt_ms`, `busy` |
| Plugged in or on battery | `power` |
| Detected, unpaired nodes: dashed outline, a **Pair** button | `status: "detected"`, from discovery |

Clicking a node opens its actions: assign a model, lock or warm, drain,
download, revoke. The page reads `nodes` and `placement` every two seconds;
nothing else is needed. With one host and no node, the window shows the host
alone and what was detected.

## Security

Today the gateway speaks plain HTTP with one optional shared key, and the
panel has no password. The standardisation closes the engine ports and adds
the panel password first ([standardisation.md](standardisation.md),
Security); what follows comes on top.

### Keys

`Authorization: Bearer <key>` everywhere, as OpenAI clients already send it.

| Secret | Held by | Opens |
|---|---|---|
| client key `mwc_…` | one per program or device | the OpenAI routes, the chain, capabilities |
| node key `mwn_…` | one per node | `/moawee/v1/link/*` only |
| pairing code | typed once | `link/join`, 10 minutes, one use |
| network password (option) | the host and each node | required with the code to join |
| panel password | the admin | the panel, the only way to the admin routes |

Keys are 256 random bits. The host keeps only their SHA-256, in a file
outside the repository, with a name and the last use; passwords are kept
hashed (`hashlib.scrypt`). Revoking is deleting one line: immediate, and
nobody else is affected. `MOAWEE_CLE` keeps working as one client key.

### In clear at home, encrypted outside

| Path | Encryption |
|---|---|
| Client → host, local network | Optional: plain on 8884, or TLS on 8885. In clear, someone listening on the Wi-Fi can read the key and the text. |
| Node ↔ host, anywhere | Always TLS. |
| Anything from outside the local network | Always TLS, no exception. |
| Administration page | Always HTTPS, local network only. |

It holds by construction, not by configuration: the plain port refuses any
caller whose address is not a private one; a paired node listens on the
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

**The certificate, when all you have is an IP address**

| Way | Needs | Works for |
|---|---|---|
| **Pinned** (default) | Nothing. The host makes its own certificate once; clients and nodes are given its fingerprint with the address and check it at every connection, as SSH does. It survives a change of IP. | MoaWee's own clients (Handy, the app) and nodes. Not other programs: they reject a certificate no authority signed. |
| **Public name** | A free dynamic name that follows the home IP, and a Let's Encrypt certificate renewed automatically. | Every program. The way to go when other OpenAI programs must connect from outside. |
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
   - limits on simultaneous connections, on the time to send a request, on
     sizes (already there), and on requests in progress per key;
   - an address that presents wrong keys is ignored for a while;
   - no software version in the answers;
   - it refuses to start without a certificate and at least one key.

   What an unknown caller can reach is then the TLS handshake and the
   reading of the request headers, nothing more.
2. *A small server made for the Internet in front* (Caddy, nginx), for an
   opened port: it takes the unknown traffic, limits rates, and obtains and
   renews a public certificate by itself. It must be set not to buffer, or
   streaming is lost. The gateway's TLS port then listens on the machine
   only.

**A VPN** between your devices (WireGuard, Tailscale) remains the safer
option: nothing is opened and a phone on mobile data behaves as at home. It
is an option the user sets up; MoaWee needs nothing special for it.

**Never reachable from the Internet:** the plain port, the panel, an engine
port, a node. A node sees the audio and the text it serves:
pair only devices you own. Nothing about requests is logged.

## The API

For *using* models, OpenAI's standard is enough, with as many channels as
wanted. For *running the group*, it has nothing, hence `/moawee/v1/`.

| Need | OpenAI's API | MoaWee |
|---|---|---|
| speech to text | `POST /v1/audio/transcriptions` | in service |
| text to speech | `POST /v1/audio/speech` | in service |
| chat | `POST /v1/chat/completions` (`/v1/responses` is the newer interface) | in service |
| translation | none for text | chat route with `translation:en`: works in any client |
| images | `POST /v1/images/generations`, `/edits`, with streamed partial images | future `image` channel |
| embeddings | `POST /v1/embeddings` | future channel |
| audio while speaking | `/v1/realtime` (WebSocket) | open in spec v2 |
| machine, loaded, locked, warm; the chain; nodes, placement, keys | nothing | `/moawee/v1/…` |

**Adding a channel** (say `image`): an entry in the catalogue's `channels`;
OpenAI's route when one exists (`/v1/images/generations`), a route under
`/moawee/v1/` only when there is none; the channel's name works as a model
alias. It then appears in capabilities and in `/v1/models`, and clients
ignore what they do not know. The network needs nothing: it works on models
and memory, not on what a model does.

**No home-made key.** `Authorization: Bearer` is the only thing every OpenAI
client can send, and it is enough. MoaWee's own part is how keys are made,
scoped, stored and revoked.

## What exists already

Looked up in December 2026. Nothing fits as is: the complete systems target
GPU servers and need a database; the light ones only route chat.

| Project | What it does | Taken from it |
|---|---|---|
| **LocalAI**, distributed mode | Workers register and dial the frontend. Needs PostgreSQL and NATS. | Single-use join codes stored as a hash; a node credential kept after joining; "already loaded, then free memory, then evict idle". Its peer link is clear text unless TLS is switched on: the opposite here. |
| **LocalAI**, federation | One model name served by several instances; "least busy"; a failing member is skipped. | The tie-break; skip and retry. |
| **GPUStack** | Server, workers, gateway; a scheduler that filters then scores; keys with scopes. Containers, GPUs, PostgreSQL. | Preferring nodes that already have the files; first-chunk and idle-stream timeouts; a join command carrying a certificate checksum. |
| **llama.cpp** RPC | Cuts one model across hosts. Its README calls it fragile and insecure and says never to run it on an open network. | Nothing: see principle 4. |
| **llama.cpp** router mode, **llama-swap** | Load and unload several models behind one address; llama-swap also proxies audio, images and realtime, and can route to peers. | Stage 1 is llama-swap's static list of peers. |
| **Olla** | Load balancer over several backends: health states, circuit breaker, sticky sessions. | The node states; "3 failures, 30 s rest". |
| **LiteLLM** proxy | One key per user, with limits. Too heavy for a small board. | One revocable key per client. |
| **exo** | Devices find each other and split one model. Apple-centred. | Discovery. |
| **Wyoming** (Home Assistant) | Small voice services over a LAN; each describes its models on request; no authentication, by design. | The same idea as capabilities. A Wyoming-to-OpenAI bridge exists, so Home Assistant could use MoaWee. |

## Stages

Each stage works alone and leaves the previous one working.

0. **Close what is open today**: engines on `127.0.0.1`, a password on the
   panel (standardisation, Security 1 and 2).
1. **Two machines at home, by hand.** The host gets a node's address, reads
   its capabilities every 10 s and calls its ordinary routes, with a key
   only the host knows, in clear. No new route. Enough to measure what spreading the chain gains. A
   second Orange Pi can do it now.
2. **The network proper, at home.** The TLS port, one key per client and per
   node, discovery, pairing by code, the optional network password, nodes
   calling the host and closing their own port.
3. **The panel.** The star view, assigning models to nodes, lock and warm
   per node, measured speeds, retry on another node, draining.
4. **Internet.** The TLS port opened on the router, hardened, with the
   pinned certificate for MoaWee's clients and nodes; then the public name
   for other programs. The VPN documented as the alternative.
5. **Other kinds of node.** The phone and x86 machines (after steps 2 and 3
   of the standardisation), power state, downloads on a click.

## Still open

For the owner:

1. **Assigning models**: the principle is taken (the user chooses, MoaWee
   proposes); the details are to be confirmed, in particular whether another
   node should take over by itself when the chosen one is away (`fallback`).
2. **Password without a code**: at home, may a detected node that has the
   right network password be paired with one click, no code typed?
3. **A server in front of the opened port** (Caddy, nginx): recommended here,
   not required. Should MoaWee require it?

For the implementation:

- Making the host's certificate without a Python package (the existing tool
  needs `cryptography`), and pinning a fingerprint in Handy and in the app.
- mDNS with the standard library only; if too heavy, a plain UDP
  announcement carrying the same fields.
- `/v1/realtime` will need the host to relay a WebSocket both ways.

## Sources

- LocalAI: [distributed mode](https://localai.io/docs/administration/distributed-mode/), [federation](https://localai.io/docs/administration/federation/)
- GPUStack: [architecture](https://docs.gpustack.ai/latest/architecture/), [scheduler](https://docs.gpustack.ai/latest/scheduler/), [API keys](https://docs.gpustack.ai/latest/user-guide/api-key-management/)
- llama.cpp: [RPC README](https://github.com/ggml-org/llama.cpp/blob/master/tools/rpc/README.md), [SECURITY.md](https://github.com/ggml-org/llama.cpp/blob/master/SECURITY.md), [server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- [llama-swap](https://github.com/mostlygeek/llama-swap); Olla: [overview](https://thushan.github.io/olla/concepts/overview), [load balancing](https://thushan.github.io/olla/concepts/load-balancing)
- [LiteLLM](https://github.com/BerriAI/litellm); [exo](https://github.com/exo-explore/exo)
- [Wyoming protocol](https://github.com/OHF-Voice/wyoming), [wyoming-openai](https://pypi.org/project/wyoming-openai/)
- OpenAI: [API reference overview](https://developers.openai.com/api/reference/overview.md)
- Let's Encrypt: [6-day and IP address certificates](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability.html), [first IP address certificate](https://letsencrypt.org/2025/07/01/issuing-our-first-ip-address-certificate.html)
- Python: [`http.server`](https://docs.python.org/3/library/http.server.html)
