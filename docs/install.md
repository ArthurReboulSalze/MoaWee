# Installing MoaWee

What was really tried, from 23 to 25 December 2026:

| | Windows 11 x86-64 | Debian 13 x86-64 | Orange Pi, Armbian ARM64 | Galaxy A70, Termux ARM64 |
|---|---|---|---|---|
| Gateway and administration page | yes | yes | in service | yes |
| Kept running by the system | not tried | yes, systemd, for a moment | in service, systemd | not tried |
| Connection to LM Studio | its list of models | not tried | – | – |
| Text engine (llama.cpp) | yes, on the processor | yes, on the processor | in service | yes |
| Dictation engine | **not tried** | **not tried** | in service | yes |
| Voice engine (Piper) | **not tried** | yes | in service | yes |
| Graphics card | not tried | not tried | – | – |

"Not tried" means just that: the commands exist and are tested against
pretend engines, but nobody has seen them work there. The first trials on
Debian ran inside Windows (WSL 2), its engines on a real machine. Fedora,
Ubuntu and macOS were not tried.

## The gateway and the page

They need Python 3.9 or later and nothing else. Get the repository, then start
the two programs, each in its own window:

Windows:

    python pipeline\passerelle.py
    python panneau\serveur.py

Linux, without services:

    MOAWEE_PILOTE=1 MOAWEE_LAUNCHER=own python3 pipeline/passerelle.py
    MOAWEE_LAUNCHER=own python3 panneau/serveur.py

`MOAWEE_PILOTE=1` lets the gateway load and unload models;
`MOAWEE_LAUNCHER=own` makes the engines its own processes instead of systemd
services. Without them, a Linux gateway assumes that engines already answer at
their usual ports, and shows four channels even when there is nothing behind.

The page is at `http://127.0.0.1:8890`, the models at
`http://127.0.0.1:8884/v1`. With no model on the machine, the list is empty
and requests are refused with the reason.

**Who can reach it.** The gateway answers the whole local network, without
encryption or password; set `MOAWEE_HOST=127.0.0.1` to keep it to this
machine. The page answers this machine alone on Windows, the local network on
Linux (`MOAWEE_PANEL_HOST` changes it): set its password. More in
[security.md](security.md).

## The quick way: a program that already has models

On the page, under Connections, add LM Studio
(`http://127.0.0.1:1234/v1`, once its local server is on). Its models join the
chat and translation channels. On Windows, 11 models were listed this way; no
answer was asked of one. VoiceStudio, WanGP and FreeVideo connect the same way
and are tested only against programs that imitate them. More in
[connect.md](connect.md#models-of-other-programs).

## MoaWee's own engines

They are not in the repository, nor are the models. MoaWee looks for them in
your home folder (or in the folder `MOAWEE_HOME` names):

| Channel | Program | Models |
|---|---|---|
| chat, translation | `llama.cpp/build/bin/llama-server`, or the `llama-server` of the path | `chat/models`, `plamo/models` |
| dictation | Python environment `transcription/venv`: `transcribe-cpp`, `numpy`, `soundfile`, `soxr` | `transcription/models` |
| voice | Python environment `piper/venv`: Piper, `onnxruntime`, `numpy`, `soundfile`, `soxr` | `piper/voix` |

The exact file names are in [`catalogue/models.json`](../catalogue/models.json).
A program that is elsewhere is given in `.config/moawee/machine.json`, in the
home folder:

    {"llama_server": "C:/path/to/llama-server.exe",
     "python": {"stt": "C:/path/to/python.exe", "tts": "C:/path/to/python.exe"}}

On Windows, set `MOAWEE_PILOTE=1` before starting the gateway:

    set MOAWEE_PILOTE=1
    python pipeline\passerelle.py

(`$env:MOAWEE_PILOTE = "1"` in PowerShell.) LM Studio comes with a
`llama-server.exe`, under `.lmstudio\extensions\backends`. Tried with it: PLaMo
3 Translate 0.8B on the processor alone, 4 threads, loaded in 2.8 s, a
sentence translated in 0.2 to 0.5 s, 708 MB of memory. The engines stop with
the gateway, even when it is ended abruptly.

## Keeping it running on Linux

This is how the Orange Pi runs. Copy `pipeline/`, `panneau/`, `catalogue/`,
`transcription/` and `voix/` to your home folder, and
`systemd/pipeline.service` and `systemd/panneau.service` to
`~/.config/systemd/user/`. In `pipeline.service`, `MemoryMax=3400M` is for a
4 GB board: set what this machine can give, or remove the line. Then:

    systemctl --user daemon-reload
    systemctl --user enable --now pipeline panneau

Add `loginctl enable-linger` to start them with the machine, before anyone
logs in. The other services of `systemd/` (`voix`, `plamo`, `chat`,
`transcription`) are the former way, one service per engine: leave them
disabled.

On Debian the two files are accepted by systemd, and the gateway ran under
these settings; it was not left running, nor started with the machine.

The commands of `bin/` are optional: copy them to `~/.local/bin`, with
`voixctl`, `plamoctl`, `chatctl` and `transcriptionctl` as links to
`serviceictl`.

## Checking

    python -m unittest discover tests

passes on Windows (Python 3.14) and on Debian (Python 3.13). It uses pretend engines: it says that the code runs on
this machine, not that a model does.
