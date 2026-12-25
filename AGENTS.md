# Instructions for agents

MoaWee is a server for AI models on small machines: speech to text, translation,
chat and text to speech behind one OpenAI-compatible address, on a home
network. Several machines can share the work. Start here, then open the one
page your task needs.

## How it works

    program ──8884──► gateway ──► engines on this machine (8880 to 8883, local only)
                        │    ├──► connected programs (LM Studio…)
                        │    └──► other machines (8885, encrypted)
    browser ──8890──► administration page ──► asks the gateway

1. A program names a model (`lfm3-1.7b`) or a role (`traduction:en`).
2. The gateway finds who serves it, makes room in memory, starts the engine if
   needed, and passes the answer on as it is produced.
3. A channel (`stt`, `tts`, `translation`, `llm`…) is a kind of work with one
   active model. It can be locked, kept warm or closed.

The whole picture: [docs/architecture.md](docs/architecture.md).

## Where things are

| Path | What |
|---|---|
| `pipeline/passerelle.py` | the gateway: routes, memory, loading |
| `pipeline/launcher.py`, `benchmark.py`, `measures.py` | start the engines; measure them; keep the figures |
| `pipeline/live.py` | audio sent while speaking |
| `pipeline/connections.py`, `studios.py`, `jobs.py` | other programs' models; long work (pictures, videos…) |
| `pipeline/network.py`, `keys.py`, `tls.py` | several machines, keys, encryption |
| `panneau/` | the administration page: `serveur.py` (its API), `index.html` (the page), `access.py` (password), `machines.py`; `machines.js` and `machines.css` (the star of machines, shared with the app) |
| `transcription/server.py`, `voix/server.py` | the speech engines |
| `catalogue/models.json` | every model: files, memory, channels, settings |
| `interface/` | the app: `ui/` (pages), `src/` (Rust), `android/` |
| `bin/`, `systemd/` | commands and services for a Linux machine |
| `tests/`, `tests/panel/` | unit tests; the pages in a real browser |

Names in the older code are French: `passerelle` is the gateway, `panneau` the
administration page, `voix` the voice, `outils` tools.

## What to read

| Your task | Read |
|---|---|
| a route, a field, an error code | [FORMAT.md](FORMAT.md) (version 1), then [docs/spec-v2.md](docs/spec-v2.md) (version 2): the reference for every exchange |
| memory, loading, locked and warm | [spec-v2: Keeping a model in memory](docs/spec-v2.md#keeping-a-model-in-memory) |
| several machines, keys, port 8885 | [docs/network.md](docs/network.md) |
| connect a program, or a program's models | [docs/connect.md](docs/connect.md) |
| install or start it somewhere | [docs/install.md](docs/install.md) |
| the interfaces | [docs/guide.md](docs/guide.md), and [interface/android/README.md](interface/android/README.md) for the phone |
| a figure, or a new measure | [docs/performance.md](docs/performance.md) |
| passwords, certificates, ports | [docs/security.md](docs/security.md) |
| tests, builds, pictures | [docs/development.md](docs/development.md) |
| what is done and what is left | [docs/standardisation.md](docs/standardisation.md) |

## Commands

Start it, each program in its own window:

    python pipeline/passerelle.py                      # the gateway, port 8884
    python panneau/serveur.py                          # the page, port 8890
    MOAWEE_PILOTE=1 MOAWEE_LAUNCHER=own python3 pipeline/passerelle.py
                                                       # it also starts and stops the engines itself
    MOAWEE_LAUNCHER=own python3 panneau/serveur.py     # the page that goes with it, on Linux

They take their settings from the environment
([list](docs/spec-v2.md#settings-of-a-machine)). The page's password:

    python3 panneau/serveur.py --password              # set or replace it (asked for)
    python3 panneau/serveur.py --reset-password        # remove it

The network, on the machine itself, its gateway running:

    python3 pipeline/network.py status                 # this machine's role, its host or its nodes
    python3 pipeline/network.py code [name]            # host: a pairing code, 10 minutes, one use
    python3 pipeline/network.py join <code> [host[:port]] [--name name] [--password]
    python3 pipeline/network.py adoption off|open|password
    python3 pipeline/network.py add <machine> [--password]
    python3 pipeline/network.py revoke <node>          # host: its key stops working
    python3 pipeline/network.py leave                  # the machine is alone again

On a Linux machine, `serviceictl` under the name of a channel (`transcriptionctl`,
`voixctl`, `plamoctl`, `chatctl`) or of the page (`panneauctl`):

    chatctl status|on|off|restart|enable|disable
    chatctl startup yes|no
    chatctl choose lfm|qwen|ministral|gemma            # or a model's name in the catalogue
    voixctl choose jessica|pierre|siwis|tom|kokoro

Look at a running gateway:

    curl http://127.0.0.1:8884/health
    curl http://127.0.0.1:8884/v1/models
    curl http://127.0.0.1:8884/moawee/v1/capabilities  # the machine, its channels, their states

Check a change:

    python -m unittest discover tests
    python tests/panel/run.py [suite…]                 # the pages, in a real browser
    cargo test --manifest-path interface/Cargo.toml
    cargo test --manifest-path interface/android/Cargo.toml

Build the apps: `cargo build --release` in `interface/`, `python build.py` in
`interface/android/` ([what it needs](interface/android/README.md#build)).

## Rules

- MoaWee is a server of its own. Handy is only one of its clients: put nothing
  here that serves Handy alone.
- A model is described in one place: `catalogue/models.json`.
- Everything in the repository is in English. Answer Arthur in French, simply.
- The machine is in service. Reading its state is allowed. Deploying,
  restarting or stopping a service, changing the model: only on request.
- On the Orange Pi (4 GB), no fifth model in memory. Write nothing in the code
  that assumes that board: MoaWee has to run on other machines.
- Run `python -m unittest discover tests` after any change to the gateway.
- Run `python tests/panel/run.py` after any change to the administration page
  or the app's pages: the page in a real browser, in front of pretend machines
  (needs Edge or Chrome, and Node 22).
- Python: the standard library only for `pipeline` and `panneau` (Python 3.9 on
  the machine).
- Error codes, routes and field names never change meaning; the French ones
  (`lourd`, `memoire_mo`, `traduction`…) stay accepted.
- Never a password, key, voice recording or model in the repository.
- In the documents, what is written, what was tried for real and what is only
  planned are never confused. A figure goes with its date and its conditions.
- The repository is the reference. After a deployment, check that the files of
  the machine are identical.
- The care of the board (system, network, hardware) stays in
  `K:\Projects\Maintenance_OrangePi_3W`, the Handy client in
  `K:\Projects\Handy Moawee`.
