# Development

The rules every change follows are in [AGENTS.md](../AGENTS.md); the shape of
the whole is in [Architecture](architecture.md).

## Tests

    python -m unittest discover tests
    cargo test --manifest-path interface/Cargo.toml
    cargo test --manifest-path interface/android/Cargo.toml
    python tests/panel/run.py

| Command | Covers | Needs |
|---|---|---|
| `unittest` | the gateway, the launcher, the network, the page's server | Python; a few are skipped where the system lacks something (`openssl`, Linux) |
| `cargo test` | the Rust of the apps | Rust |
| `tests/panel/run.py` | the administration page and the app's pages, clicked in a real browser | Edge or Chrome, and Node 22 or later |

They use pretend engines, programs and machines: no model, no server and no
network are needed. They say that the code works, not that a model does. The
last one takes the names of the suites to run, `python tests/panel/run.py app`
for instance; `run.py` lists them.

## The desktop app

Built on the computer that uses it, not on the server. Tried on Windows; it
needs [Rust](https://rustup.rs/):

    cd interface
    cargo build --release
    .\target\release\moawee-interface.exe

It is written in Rust with [Tauri](https://tauri.app/); its pages are in
`interface/ui`, plain HTML, CSS and JavaScript.

## The Android app

The same pages and the same Rust, built without the Android SDK:
[interface/android](../interface/android/README.md).

## Measuring

- The **Benchmark** button of the administration page, or
  `POST /moawee/v1/benchmarks`: speed, threads and loading time of a model.
- `python outils/live_quality.py`: live dictation, with a synthetic voice. It
  loads the machine for a while, and stops by itself when memory gets short or
  the processor hot.

Report results in [Performance](performance.md), with their date and what they
do not say.

## The pictures

`docs/images` is drawn by a command, so that the pictures follow the interface:

    python tests/panel/run.py images

It opens the real pages in a browser nobody sees and gives them the sample data
written in [`tests/panel/images.mjs`](../tests/panel/images.mjs). Never put a
real conversation, name or address there. Look at each picture before
committing it.

`docs/images/mesh.svg`, the diagram that opens the README, is drawn by hand: edit
the file itself.

## Logo

The logo is in [`assets/logo`](../assets/logo): versions for light and dark
backgrounds (SVG and PNG), the symbol alone, and the app icon (`icon.svg`,
`icon-rounded.svg`, `icon-light-rounded.svg`, PNGs from 32 to 1024 px,
`moawee.ico`).
