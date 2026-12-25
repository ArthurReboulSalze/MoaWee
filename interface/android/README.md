# MoaWee on Android

The app of [`interface/`](..), for an ARM64 phone (Android 8 or later): same pages, same Rust. A thin Java
window shows `interface/ui`, and everything on the network goes through `libmoawee.so`, which compiles the same
[`serveur.rs`](../src/serveur.rs) as the desktop app. It is a remote control: the models stay on the server.

| File | |
| --- | --- |
| `src/lib.rs` | the Rust library: answers the pages' requests, called from Java |
| `java/` | the window, the microphone's permission, and the bridge between the pages and Rust |
| `../ui/android.js` | gives the pages, over that bridge, what Tauri gives them on a computer |
| `stubs/` | the few Android classes the Java code uses, empty, to compile without the SDK |
| `build.py`, `Sign.java` | the build |

The pages are served from inside the app and can load nothing from outside. The app asks for the microphone the
first time you dictate, and stops listening when it leaves the screen.

## Build

Neither the Android SDK nor the NDK is needed. What is:

- Rust with its Android library: `rustup target add aarch64-linux-android`;
- Python with the `ziglang` package, the C compiler: `python -m pip install ziglang`;
- a JDK (17 or later);
- four files, named in a `tools.json` beside `build.py`:

      {"aapt2": "…/aapt2", "apksig": "…/apksig-9.5.3.jar", "framework": "…/framework-res.apk", "r8": "…/r8-9.6.3.jar"}

  `aapt2`, `apksig` and `r8` are published by Google on its Maven repository. `framework-res.apk` is on any
  phone: `adb pull /system/framework/framework-res.apk`.

Then, from this folder:

    cargo test
    python build.py
    adb install out/moawee.apk

The first build makes a signing key, `~/.moawee/android/key.p12`, with its password beside it. **Keep a copy of
both**: Android updates an app only with the key that signed it. Neither belongs in the repository.

The certificate of the [panel's authority](../../docs/security.md#the-page-over-https) goes into the app when it is at
`~/.moawee/ca/ca.crt`, so an app built here trusts this home's servers: build your own. Without it, the models
work, and the Status page does not.

## Check

`python tests/panel/run.py app` drives the pages at a phone's size, with the bridge and the microphone played by
the browser. On the phone, the network, the microphone and the sound are to be tried by hand. Tried on a Galaxy
A70 (Android 15): status, translation, speech and dictation.

Remove it with `adb uninstall com.moawee.app`.
