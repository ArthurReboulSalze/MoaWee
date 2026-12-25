# Third-party components

What MoaWee uses that it did not write, and under which license. MoaWee has
no license of its own yet; this list is what a choice has to be compatible
with. Read on the Orange Pi and from `cargo metadata` on 22/12/2026.

**Nothing below is in this repository.** The repository holds MoaWee's own
code, its catalogue and its logo. Engines, Python packages and models are
installed on each machine by its owner. The one thing that carries
third-party code when it is distributed is the desktop app's executable.

## Engines and libraries the server calls

| Component | Used by | License | How MoaWee uses it |
|---|---|---|---|
| llama.cpp (`llama-server`) | `llm`, `translation` | MIT | separate program, over HTTP |
| transcribe-cpp 0.6.0, transcribe-cpp-native | `stt` | MIT | imported by `transcription/server.py` |
| piper-tts 1.9.2 | `tts` | **GPL-3.0-or-later** | imported by `voix/server.py` |
| phonemizer 3.6.0 | `tts` (through Piper and Kokoro) | GPL-3.0-or-later | dependency |
| espeak-ng (through espeakng-loader 0.2.4) | `tts` | GPL-3.0-or-later | dependency; the loader's package states no license |
| kokoro-onnx 0.6.1 | `tts` | MIT according to its project; **the installed package states none: to check** | imported by `voix/server.py` |
| onnxruntime 1.32.0 | `tts` | MIT | imported by `voix/server.py`, with its reports to Microsoft [turned off](docs/security.md#who-can-reach-it) |
| numpy | `stt`, `tts` | BSD-3-Clause and others, all permissive | imported |
| soundfile (libsndfile) | `stt`, `tts` | BSD-3-Clause (LGPL-2.1-or-later) | imported |
| soxr (libsoxr) | `stt` | LGPL-2.1-or-later | imported |
| Python standard library | gateway, panel | PSF-2.0 | the gateway and the panel use nothing else |

The other packages in the voice environments (transformers, huggingface_hub,
tokenizers, g2pw, pyopenjtalk and their dependencies) come with Piper and are
under MIT, BSD, Apache-2.0 or MPL-2.0.

## The desktop app

Its executable is built from 432 Rust crates, Tauri among them, compiled
into it. All are under permissive licenses (MIT, Apache-2.0, BSD, ISC, Zlib,
Unicode-3.0, Unlicense, CC0), except five under MPL-2.0. It shows its
interface in the system's WebView2 (Microsoft), which is not distributed
with it.

## What this means for MoaWee's own license

- **Nothing found is incompatible with the GPL version 3.** MIT, BSD,
  Apache-2.0, ISC, Zlib, Unicode-3.0, MPL-2.0 and LGPL code can all be
  combined into a GPL-3.0 work.
- **The voice server already depends on GPL-3.0-or-later code**: it imports
  `piper_tts`, which brings phonemizer and espeak-ng. Distributed together
  with them, `voix/server.py` has to be under a license compatible with
  theirs. The GPL version 3 is; a license that forbids what the GPL allows
  would not be.
- Apache-2.0 code is compatible with the GPL version 3, not with version 2:
  "version 3" matters.

## Models

Models are data, not code, and none is distributed here. Each keeps its own
terms, which no license of MoaWee's can widen. Read them before using a
model, and before any commercial use in particular:

| Model | Terms |
|---|---|
| PLaMo 3 Translate | PLaMo Community License: free for personal, non-commercial use |
| LFM3, Qwen3.5, Ministral 3, Gemma 4, Cohere Transcribe 2.0 Nano, Kokoro | **to check** on each model's page and record here |
| Piper voices | one license per voice, that of its recordings; some forbid commercial use: **to check** for each voice in the catalogue |
