# MoaWee network (proposal)

A study, not a decision: how several MoaWee machines work together behind one
address, and which API carries it. Nothing here is implemented. It builds on
[spec-v2.md](spec-v2.md) and changes none of it; the choices left to the
owner are listed in [Open questions](#open-questions).

## The idea

Small specialised models run on small devices: speech to text on a phone,
speech on a second board, chat on the biggest machine. One machine, the
**host**, is the only address clients know. It decides which **node** serves
each request, from what every node has installed, loaded and free.

This is worth more than spare memory. On one board, three models asked at the
same time share the cores (12.2 s together against 10.5 s one after the
other, see the README). On three machines the steps of a chain really overlap.

## Principles

1. **One address.** Clients talk to the host exactly as they talk to a single
   MoaWee today. Nothing in a client changes when a node is added or lost.
2. **A node is a normal MoaWee.** Same gateway, same routes, same catalogue,
   same memory rules. Networking is a role, not a second program.
3. **Nodes call the host**, not the reverse (after the stage 1 prototype).
   Only the host needs a fixed address, an open port and a certificate. A
   node behind a router, or a phone whose address changes, works the same on
   the LAN and over the Internet.
4. **The node stays the judge of its own memory.** The host predicts what
   fits; the node still answers `insufficient_memory` or `model_locked`, and
   the host then tries the next candidate.
5. **Streaming passes through untouched.** The host forwards each piece the
   moment it arrives and never waits for a step to finish.
6. **One level.** A node has one host and never forwards a request further.
7. **Secure by default once it leaves the trusted LAN**: no key or password
   in clear on the network, and the server refuses to start in an unsafe
   combination instead of warning.

## Roles

| Role | What it is |
|---|---|
| `standalone` | Today's MoaWee. The default; nothing changes. |
| `host` | A MoaWee that also keeps the list of nodes and routes requests. It counts as a node itself (`local`) and may hold no model at all. |
| `node` | A MoaWee that also keeps a connection to its host and serves what the host sends. It may serve only some channels. |

**Full MoaWee or a lighter program for nodes?** Full. The gateway is already
standard-library Python and does nothing heavy; a lighter agent would be a
second code base that must re-implement the memory rules, lock and warm,
streaming and the catalogue. What a node adds is small: join, heartbeat, and
pulling work from the host.

- **Second Orange Pi:** same board, same install; can be a node as soon as
  stage 1 exists.
- **Android phone:** the gateway and the engines can run under Termux, but
  today's launch is systemd and bash. The phone therefore waits for step 3 of
  the standardisation (one Python launcher). A phone also sleeps, heats and
  changes address: it must be allowed to come and go (see
  [Losing a node](#losing-a-node)) and should report whether it is plugged in.

## How machines talk

```
 client (Handy, app, any OpenAI program)
    │  HTTPS, Authorization: Bearer <client key>
    ▼
 ┌──────────────────── host ────────────────────┐
 │ gateway :8884   routing, pipeline, node list │──► its own engines (node "local")
 │ panel   :8890   administration, LAN only     │
 └───────▲──────────────────────▲───────────────┘
         │ node-initiated HTTPS │
   join, heartbeat, "next job", streamed result
         │                      │
   ┌─────┴─────┐          ┌─────┴─────┐
   │ node pi-2 │          │ node phone│   each: normal MoaWee + link
   │ tts       │          │ stt       │
   └───────────┘          └───────────┘
```

Two ways for the host to reach a node, in order of arrival:

| Mode | Who connects | Use |
|---|---|---|
| `direct` | host → node's gateway (`http://<ip>:8884`) | Stage 1 only: two machines on a trusted LAN. Needs no new route. |
| `link` | node → host, kept open | The real design. The node holds a few idle requests to the host (`/link/next`); the host answers one with a job; the node runs it on its own gateway at `127.0.0.1` and streams the result back. |

With `link`, a pending request is already open when work arrives, so no
connection time is added. This is what LocalAI's distributed mode does with
its workers (they dial the frontend, over a tunnel) and why it is preferred
here to opening a port on every device.

### Joining

1. In the host's panel: **Add a node** → a pairing code, valid 10 minutes,
   usable once.
2. On the node: `moawee join <host>:<port> <code>`. The code carries the
   fingerprint of the host's certificate, so the node knows it is talking to
   the right host without installing a certificate authority.
3. The node sends the code and its `/v1/capabilities`. The host answers with
   a node key, stored on the node (file mode 0600). The code is now dead.
4. The node appears as `pending` in the panel; it serves nothing until it is
   approved (or approval is automatic, see Open questions).

### Heartbeat and states

Every 10 s the node sends its free memory, what is loaded, locked and warm,
how many requests it is serving, and its power state. The host needs no
second description format: it is `/v1/capabilities` plus a few live numbers.

| State | Meaning |
|---|---|
| `pending` | joined, not approved |
| `online` | approved and heard from in the last 30 s |
| `draining` | finishes its requests, gets no new one (set by the admin, or by the node before sleeping) |
| `unhealthy` | 3 failed requests in a row; left alone for 30 s, then retried |
| `offline` | no heartbeat for 30 s, or its link dropped |
| `revoked` | its key no longer works |

Node and host exchange `version` and `spec` when joining; the host refuses a
node whose `spec` differs.

### Losing a node

| When it disappears | What the host does |
|---|---|
| Before anything was sent to the client | Retries once on the next candidate. The client sees nothing. |
| During a non-streamed answer | Same: the client has received nothing yet. |
| In the middle of a stream | Cannot be resumed. The host sends an `error` event with code `node_lost` and closes. A partial text is never passed off as complete (already the rule in the gateway). |
| During `/v1/pipeline` | Steps already received stay valid (already the rule). A step that has not produced anything yet is retried elsewhere: the host still holds the audio for `stt`, and each sentence for `tts` is independent. |
| No candidate left | `503 no_node_available`, naming the channel and why each node was ruled out. |

## Routes

OpenAI's routes are unchanged. MoaWee's own network routes live under
`/moawee/v1/` (see [The API](#the-api) for why). Three groups, three kinds of
caller.

### For clients (client key)

Nothing new. On a host, `GET /v1/capabilities` and `GET /v1/models` describe
the whole group as if it were one machine:

```json
{"server": "moawee", "version": "0.3.0", "spec": 2, "role": "host", "nodes": 3,
 "machine": {"os": "linux", "arch": "aarch64", "cores": 8, "memory_mb": 3847, "tier": "tiny"},
 "channels": {"stt": {"name": "Speech to text", "model": "cohere-transcribe-2.0-nano",
                      "models": ["cohere-transcribe-2.0-nano"], "streaming": "whole",
                      "loaded": true, "locked": false, "warm": true}}}
```

`models` is the union of what the nodes have; `loaded` is true when at least
one node holds it. `role` and `nodes` are the only additions. Answers carry
an `X-MoaWee-Node: phone` header, for debugging only. Two new error codes:

```json
{"error": {"message": "Node 'phone' stopped answering while writing. The text received is incomplete.",
           "type": "server_error", "code": "node_lost"}}
```

### For nodes (pairing code, then node key)

| Route | Purpose |
|---|---|
| `POST /moawee/v1/link/join` | exchange a pairing code for a node key |
| `POST /moawee/v1/link/heartbeat` | live state, every 10 s |
| `POST /moawee/v1/link/next` | wait for a job (answers within 25 s, `204` when there is none) |
| `POST /moawee/v1/link/jobs/<id>` | stream a job's result back |

`join`:

```json
{"code": "J7KQ-2M9X-TR4C", "name": "phone", "capabilities": {"server": "moawee", "spec": 2, "machine": {"tier": "small"}, "channels": {}}}
```
```json
{"node": "phone", "key": "mwn_Xk3…", "status": "pending", "heartbeat_s": 10}
```

`heartbeat`:

```json
{"memory_free_mb": 2310, "busy": {"stt": 1}, "power": {"plugged": true, "battery": 0.84},
 "installed": ["cohere-transcribe-2.0-nano", "piper"],
 "channels": {"stt": {"model": "cohere-transcribe-2.0-nano", "loaded": true, "locked": false, "warm": true}}}
```
```json
{"status": "online"}
```

`next`: the job is described in a response header and its body is the
client's request body, byte for byte (audio is not re-encoded):

```json
{"id": "j_81f3", "method": "POST", "path": "/v1/audio/transcriptions", "content_type": "multipart/form-data; boundary=x"}
```

`jobs/<id>`: the node sends the status first, then the engine's answer
unchanged, in chunks, as it is produced:

```json
{"status": 200, "content_type": "text/event-stream"}
```

In `direct` mode (stage 1) none of these exist: the host calls the node's
ordinary `/v1/...` routes and reads its `/v1/capabilities` every 10 s.

### For administration (from the host itself only)

Like `PUT /v1/channels/<channel>` in spec v2, these are accepted from the
machine itself only; the panel relays them. They are never reachable from the
network, with or without a key.

| Route | Purpose |
|---|---|
| `GET /moawee/v1/nodes` | every node, its state and measured speed |
| `POST /moawee/v1/nodes/codes` | create a pairing code |
| `PATCH /moawee/v1/nodes/<id>` | approve, rename, drain |
| `DELETE /moawee/v1/nodes/<id>` | revoke |
| `PUT /moawee/v1/nodes/<id>/channels/<channel>` | lock, warm or active model of a channel on that node |
| `POST /moawee/v1/nodes/<id>/models` | ask a node to download a model (late stage) |
| `GET`, `PUT /moawee/v1/placement` | which node serves which channel |
| `GET`, `POST`, `DELETE /moawee/v1/keys` | client keys |

`GET /moawee/v1/nodes`:

```json
{"nodes": [
  {"id": "local", "role": "host", "status": "online", "machine": {"tier": "tiny", "memory_mb": 3847},
   "memory_free_mb": 1900,
   "channels": {"translation": {"model": "plamo-3-translate", "loaded": true, "locked": false, "warm": true,
                                "busy": 0, "speed": {"tokens_per_s": 18.5, "first_ms": 420}}}},
  {"id": "phone", "role": "node", "status": "online", "mode": "link", "last_seen_s": 4, "rtt_ms": 6,
   "machine": {"tier": "small", "memory_mb": 5630}, "memory_free_mb": 2310, "power": {"plugged": true},
   "channels": {"stt": {"model": "cohere-transcribe-2.0-nano", "loaded": true, "locked": false, "warm": true,
                        "busy": 1, "speed": {"realtime_x": 5.1, "first_ms": 900}}}}]}
```

`POST /moawee/v1/nodes/codes` with `{"name": "phone", "ttl_s": 600}`:

```json
{"code": "J7KQ-2M9X-TR4C", "expires_in_s": 600, "command": "moawee join 192.168.1.40:8884 J7KQ-2M9X-TR4C"}
```

`PATCH /moawee/v1/nodes/phone` with `{"approved": true}` or
`{"draining": true}` returns the node as above.
`DELETE /moawee/v1/nodes/phone`:

```json
{"revoked": "phone"}
```

`PUT /moawee/v1/nodes/pi-2/channels/tts` takes the body of spec v2's
`PUT /v1/channels/<channel>` and gives the same answer and the same refusals
(`insufficient_memory`, `lock_too_large`); the host only carries it:

```json
{"warm": true, "locked": true}
```

`POST /moawee/v1/nodes/phone/models` with `{"model": "kokoro"}`; progress
then shows in the node's heartbeat:

```json
{"node": "phone", "model": "kokoro", "status": "downloading"}
```

`PUT /moawee/v1/placement` (`auto` lets the rules below decide; `now` is the
current result):

```json
{"channels": {"stt": {"node": "phone", "now": "phone"},
              "tts": {"node": "auto", "now": "pi-2"},
              "llm": {"node": "auto", "now": "local"}}}
```

`POST /moawee/v1/keys` with `{"name": "handy-desktop"}`; the key is shown
once, `GET` lists names and last use only:

```json
{"id": "k_3", "name": "handy-desktop", "key": "mwc_9fQ…"}
```

## Choosing a node

Two decisions, at two speeds.

**Placement (slow, deliberate).** Which node keeps which channel ready. The
host computes it when a node joins, leaves or changes its models, and the
admin can pin any channel to a node.

1. A channel pinned by the admin goes where it is pinned.
2. Otherwise, biggest model first, each on the **smallest node that has it
   installed, has room for it, and is fast enough** (faster than real time
   for `stt` and `tts`). This keeps the big machine free for big models: the
   point of the whole design.
3. The host sets `warm` on the chosen node's channel. It never sets `locked`:
   locking stays a human decision.

**Routing (per request, instant).** Candidates are nodes that are `online`,
serve the channel and have the model installed. The host itself is one of
them. Then, in order:

1. the placement's node, if it is a candidate;
2. a node where the model is **already loaded** (no loading time);
3. a node where it **fits in free memory**;
4. a node where it fits after unloading models that are neither `locked` nor
   in use;
5. between equals: the node this client's last request for this model went
   to (a chat model keeps its conversation cached), then fewest requests in
   progress, then best measured speed, then lowest network delay.

**Lock and warm are per machine.** They are set per channel on each node, as
spec v2 defines them, and the node enforces them. The host never asks a node
to unload a locked channel; a node that answers `model_locked` or
`insufficient_memory` is simply skipped, and the refusal reaches the client
only when no node is left.

**Measured speed** is not a benchmark to run: the host times real requests
(time to the first piece, tokens per second, or audio seconds per second) and
keeps a moving average per node and model. Until a pair has been measured,
the figures in `catalogue/machines/` apply, then the tier.

**Downloads.** The host may ask a node to fetch a model, but only on an
admin's click, never by itself. The catalogue would need, per file, where to
get it and its SHA-256; the node checks free disk space before and the hash
after. Model ids come from the shared catalogue, so an id means the same
model on every machine.

### Streaming through the host

- The host copies each chunk to the client as it arrives and flushes at
  once, as the gateway already does for chat (`read1` then `flush`). No step
  is ever buffered whole.
- `/v1/pipeline` still runs on the host: it is the only place that sees all
  the steps. Each step goes to its own node. Text arrives token by token from
  the chat node; the host cuts sentences and sends each to the speech node
  while the next is being written.
- When one node can serve every step of a chain, the whole call is handed to
  it: fewer hops, same result.
- Cost: one extra hop per chunk (about a millisecond on a LAN), and the audio
  of a dictation crossing the network twice. Over the Internet the second
  point matters: prefer LAN nodes for `stt`.
- `/v1/realtime` (WebSocket, still open in spec v2) will need the host to
  relay a WebSocket both ways. Worth knowing before choosing how to build it.

## Security

Where things stand today: the gateway speaks plain HTTP; `MOAWEE_CLE` is one
optional shared key, sent in clear; the panel is HTTPS with a home authority
but has no password; and two engine ports (speech 8880, transcription 8882)
listen on the whole network with no key at all.

### Keys

`Authorization: Bearer <key>` everywhere, as OpenAI clients already send it.

| Key | Held by | Opens |
|---|---|---|
| client key `mwc_…` | one per program or device | the OpenAI routes, `/v1/pipeline`, `/v1/capabilities` |
| node key `mwn_…` | one per node | `/moawee/v1/link/*` only |
| pairing code | typed once | `link/join` only, 10 minutes, one use |
| panel password | the admin | the panel, which alone can reach the admin routes |

- 256 random bits per key. The host stores only a SHA-256 of each, in a file
  outside the repository (mode 0600), with a name, a creation date and the
  last use. A stolen file gives no usable key.
- Revoking is deleting one line: immediate, and it affects nobody else.
  A revoked node also loses its pending jobs.
- `MOAWEE_CLE` keeps working as a single client key.
- A node never receives a client key, and a client key never opens a node
  route.
- The panel password is hashed with `hashlib.scrypt` (standard library) and
  only ever travels inside HTTPS.

### Encryption

- The host's gateway gets TLS, with the same home authority as the panel
  (`outils/certificats.py`). The panel already tells TLS from plain HTTP on
  one port by the first byte; the gateway can do the same, so plain HTTP can
  stay available on the LAN while clients move over.
- Nodes pin the host's certificate fingerprint, received in the pairing
  code. They need no authority installed and are protected against a fake
  host.
- With `link`, the host is the only TLS server. Nodes need no certificate.

### What is safe, and what is not

| Setup | Verdict |
|---|---|
| Plain HTTP, shared key, home LAN (stage 1) | Same as today. Stops accidents, not someone listening on the Wi-Fi: the key and the dictated text are readable. Trusted LAN only. |
| TLS on the host, one key per client and node (stage 2) | Safe on a LAN, including a shared one. |
| VPN between your devices (WireGuard, Tailscale), then as on a LAN | The safest way to reach home from outside. Nothing is exposed; a phone on mobile data just works. |
| Host's TLS port opened on the router, keys required | Acceptable with care: a real certificate, a limit on failed keys, and ideally a hardened reverse proxy in front. Python's `http.server`, which the gateway is built on, is documented as not meant for production. |
| Plain HTTP reachable from the Internet | Never. The server refuses to start that way. |
| The panel, an engine port, or a node's own gateway reachable from the Internet | Never. |
| llama.cpp's RPC server on any network you do not fully trust | Never: its authors call it insecure. |

Rules that follow:

- **Fail closed.** In `host` role, the gateway does not start without TLS and
  keys unless it is told in so many words to stay in LAN-only plain mode, and
  in that mode it refuses callers from public addresses.
- **Admin is never on the network.** Admin routes answer the machine itself;
  the panel is the only way in, and the panel is never forwarded.
- **Engine ports bind to `127.0.0.1`** on every machine, before any of this.
- **A node sees what it serves**: the audio and the text. Pair only devices
  you own.
- Nothing about requests is logged, as today.

**Internet by address and port** works as asked, with one condition: a
certificate the clients trust. For a bare IP address, Let's Encrypt has
issued certificates since January 2026, valid 6 days, so renewal must be
automatic. A home address usually changes, so a free dynamic name is more
practical than the bare IP.

## The API

**Can everything fit in OpenAI's standard, with as many channels as wanted?**
For *using* models, yes. For *running the group*, no, and it should not try.

| Need | OpenAI's API | MoaWee |
|---|---|---|
| speech to text | `POST /v1/audio/transcriptions` | in service |
| text to speech | `POST /v1/audio/speech` | in service |
| chat | `POST /v1/chat/completions` (still in the reference; `/v1/responses` is the newer interface) | in service |
| translation | none for text (`/v1/audio/translations` is speech to English only) | chat route with `translation:en`: works in any client |
| images | `POST /v1/images/generations`, `/v1/images/edits`, with streamed partial images | future `image` channel |
| embeddings | `POST /v1/embeddings` | future channel |
| audio while speaking | `/v1/realtime` (WebSocket) | open in spec v2 |
| list models | `GET /v1/models`: `id`, `object`, `created`, `owned_by` | in service, with extra fields |
| what the machine can do, what is loaded, locked, warm | nothing | `/v1/capabilities`, `/v1/channels` |
| several models in one call | nothing | `/v1/pipeline` |
| nodes, placement, keys | nothing (OpenAI's admin API is about its own organisations) | this document |

**The border.**

- `/v1/...`: only routes OpenAI defines, in OpenAI's shape. Extra fields are
  allowed, never a changed meaning. Any OpenAI program works with the address
  and a key.
- `/moawee/v1/...`: everything OpenAI does not define. No risk that a future
  OpenAI route takes the same name, and one prefix to block at a proxy.
  `/v1/pipeline`, `/v1/capabilities` and `/v1/channels` already exist and
  stay where they are for good; they would also answer under `/moawee/v1/`.

This is what comparable servers do: llama.cpp keeps `/props`, `/slots` and
`/models/load` outside `/v1`; llama-swap has `/api/models/unload`; exo has
`/instance` and `/state`; LocalAI has `/api/nodes` and `/api/cluster`.

**Adding a channel** (say `image`) without breaking a client:

1. One entry in the catalogue's `channels`: name, streaming grain, default
   model. Spec v2 already makes the list open.
2. If OpenAI has a route for it, use that route and nothing else
   (`/v1/images/generations`). Only when there is none does MoaWee add one,
   under `/moawee/v1/`.
3. The channel's name works as a model alias (`"model": "image"`), like
   `stt`.
4. It appears in `/v1/capabilities` and `/v1/models`; clients already ignore
   channels and fields they do not know.
5. For the network, nothing: placement and routing work on channels and
   memory, not on what the model does.

**A home-made API key?** No. `Authorization: Bearer` is enough and is the
only thing every OpenAI client can send. What is MoaWee's own is only how
keys are made, scoped, stored and revoked. No custom header is required of a
client.

## What exists already

Looked up in December 2026. Nothing fits as is: the complete systems are
built for GPU servers and need a database, and the light ones only route
chat. The patterns are worth copying.

| Project | What it does | Take from it |
|---|---|---|
| **LocalAI**, distributed mode | Frontends route to workers that register themselves and dial the frontend. Needs PostgreSQL and NATS. | Short-lived, single-use join tokens stored as a hash; a node credential kept after joining; `pending` until approved; "already loaded first, then free memory, then evict idle" placement. Its docs note the peer link is clear text unless TLS is switched on: do the opposite. |
| **LocalAI**, federation | One model name served by several instances; "least busy" or round robin; a failing member is skipped. | The tie-break and the skip-and-retry. |
| **GPUStack** | Server, workers and a gateway; scheduler filters then scores; "binpack" or "spread"; prefers workers that already have the files. Bearer keys with scopes. Containers, GPUs, PostgreSQL. | Filter-then-score; file locality; key scopes; first-chunk and idle-stream timeouts; the join command carrying a certificate checksum. |
| **llama.cpp** RPC | Splits **one** model's weights across hosts. Its README calls it fragile and insecure, documents no authentication or TLS, and says never to run it on an open network. | Not this design: MoaWee places whole small models. Possible later, on a wired trusted LAN, for one model too big for any machine. |
| **llama.cpp** server, router mode | Loads and unloads several models (`/models/load`, `--models-max`, a memory margin). | Could replace part of MoaWee's own swap logic where the engine is llama.cpp. |
| **llama-swap** | A small proxy that starts the right engine per `model`, with `ttl` unloading and preload hooks; proxies audio, images and realtime too; can route to peers. | The static list of peers is stage 1 here. Proof that a tiny proxy is enough. |
| **Olla** | Proxy and load balancer over several backends: health states, circuit breaker, routing only to endpoints that have the model, sticky sessions. | The node states, "3 failures, 30 s rest", sticky routing. |
| **LiteLLM** proxy | Virtual keys per user with limits; router over deployments. | One key per client, revocable. Too heavy to run on a small board. |
| **exo** | Devices find each other and split one model, placement from memory and link speed. Apple-centred; no authentication mentioned. | Automatic discovery, as a later comfort. |
| **Wyoming** (Home Assistant voice) | Small voice services spread over a LAN; each describes its models and languages on request; no authentication, by design, LAN only. | Same idea as `/v1/capabilities`. A bridge from Wyoming to OpenAI-style servers already exists, so Home Assistant could use MoaWee. |

## Stages

Each stage works alone and leaves the previous one working.

0. **Close what is open today** (needed with or without a network): engine
   ports on `127.0.0.1`, a password on the panel.
1. **Two machines, LAN, shared key.** The host gets a list of nodes
   (`name=http://ip:8884`) and reads each one's `/v1/capabilities` every
   10 s. Routing: placement by hand, then "already loaded", then "fits".
   No new route, no new program. Enough to measure whether spreading the
   chain is worth it. Needs only step 1 of the standardisation; a second
   board of the same kind can do it now.
2. **Pairing, keys, TLS, link.** Pairing codes, one key per client and per
   node, TLS on the host, nodes dialling the host. From here nothing travels
   in clear and nodes need no open port.
3. **Automatic placement.** Measured speeds, the placement rules, retry on
   another node, lock and warm per node from the host's panel, `draining`.
4. **Other kinds of node.** The phone and x86 machines (after steps 2 and 3
   of the standardisation), power state, downloads on request.
5. **Internet.** A VPN first: nothing to build. Then, if wanted, the host's
   TLS port opened with a public certificate and a limit on failed keys.

## Open questions

Decisions for the owner.

1. **Which machine is the host?** It must be always on with a fixed address.
   It need not be the strongest.
2. **Internet: VPN, or an open port?** The VPN is safer and needs no code.
   With an open port: a dynamic name, or the bare IP address?
3. **Does a node stay usable directly**, at its own address, or only through
   the host once paired?
4. **New nodes: approved by hand** in the panel, or accepted at once with a
   valid pairing code?
5. **Downloads:** may the host ask a node to download a model? Always on a
   click, or by itself when a channel has no node? From the original source,
   or copied from the host?
6. **Placement default:** the smallest device that is fast enough (keeps the
   big one free), or always the fastest device?
7. **Own routes under `/moawee/v1/`**, with today's three kept as they are,
   or everything under `/v1/`?
8. **Handy and the desktop app** would each send a key and use `https`. How
   long does plain HTTP stay allowed on the LAN?
9. **One model split over several machines** (llama.cpp RPC): left out here.
   Confirm it is not wanted for now.
10. **Automatic discovery** on the LAN (no address to type): wanted later, or
    is address and port enough?

## Sources

- LocalAI: [distributed mode](https://localai.io/docs/administration/distributed-mode/), [federation](https://localai.io/docs/administration/federation/)
- GPUStack: [architecture](https://docs.gpustack.ai/latest/architecture/), [scheduler](https://docs.gpustack.ai/latest/scheduler/), [API keys](https://docs.gpustack.ai/latest/user-guide/api-key-management/)
- llama.cpp: [RPC README](https://github.com/ggml-org/llama.cpp/blob/master/tools/rpc/README.md), [SECURITY.md](https://github.com/ggml-org/llama.cpp/blob/master/SECURITY.md), [server README](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)
- [llama-swap](https://github.com/mostlygeek/llama-swap)
- Olla: [overview](https://thushan.github.io/olla/concepts/overview), [load balancing](https://thushan.github.io/olla/concepts/load-balancing)
- [LiteLLM](https://github.com/BerriAI/litellm)
- [exo](https://github.com/exo-explore/exo)
- [Wyoming protocol](https://github.com/OHF-Voice/wyoming), [wyoming-openai](https://pypi.org/project/wyoming-openai/)
- OpenAI: [API reference overview](https://developers.openai.com/api/reference/overview.md)
- Let's Encrypt: [6-day and IP address certificates](https://letsencrypt.org/2026/01/15/6day-and-ip-general-availability.html)
- Python: [`http.server`](https://docs.python.org/3/library/http.server.html)
