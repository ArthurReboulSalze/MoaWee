<p align="center">
  <img src="assets/logo/icon-light-rounded.svg" alt="MoaWee logo" width="150">
</p>

<h1 align="center">MoaWee</h1>

<p align="center"><b>Tiny AI server</b><br>All your AI models in one place, for every app on your network.</p>

<p align="center">
  <img src="https://img.shields.io/badge/in%20service-Orange%20Pi%20Zero%203W-E55875?logo=linux&logoColor=white" alt="In service on an Orange Pi Zero 3W">
  <img src="https://img.shields.io/badge/API-OpenAI%20compatible-1F2126" alt="API: OpenAI compatible">
  <img src="https://img.shields.io/badge/cloud-not%20needed-1F2126" alt="No cloud needed">
</p>

<p align="center">
  <img src="docs/images/app-chat.png" alt="The MoaWee app, in a chat" width="760">
</p>

One model to transcribe your voice, another to translate, one to chat, one to
speak. Each comes with its own program, its own settings and its own address,
and every app has to be connected to each of them.

**MoaWee puts them all behind a single address.** Your computer, your phone and
your programs ask MoaWee. It picks the right model, loads it, makes room for it
in memory, and sends the answer back to whoever asked, anywhere on your network.

It was built and tuned on a **4 GB board smaller than a credit card**, where it
listens, translates and speaks with three models loaded at once. No graphics
card, no subscription, and what you say stays at home.

## What it does for you

- **One address for every kind of model.** Speech-to-text, translation, chat and
  text-to-speech today. Pictures, videos, music and sounds are next.
- **Made for the apps you have.** MoaWee speaks the OpenAI API: a program that
  lets you choose its server address can talk to it.
- **Chains models together.** Speak, have it translated and hear the result: one
  request goes through three models.
- **Writes while you are still talking.** Your speech can be transcribed as you
  say it, so the text is ready about a second after you stop.
- **Looks after the memory.** Models load when they are needed and leave when
  another one needs the room. Keep your favourites always ready, lock the ones
  that must never leave.
- **Welcomes models you already run.** LM Studio, or another OpenAI-compatible
  server, joins the same address.

## Small machines, well used

Big AI usually means a big computer. MoaWee starts from the other end: how much
can a tiny one do when every model is chosen, measured and tuned for it?

On an Orange Pi Zero 3W, with 4 GB of memory and no graphics card used:

| | |
|---|---|
| **3 models** | loaded together, with 1.9 GB still free |
| **3.4× real time** | to transcribe speech: 18 seconds of audio in 5 |
| **About 1 second** | from the end of a live dictation to its whole text |
| **3 seconds** | from a short spoken sentence to the first word of its spoken translation |

Small models also do one thing well. A translation model of 0.8 billion
parameters translates two sentences in 2.9 seconds on this board; a general chat
model twice its size takes 5.3.

[All the measures, and how they were made](docs/performance.md)

## A mesh of small specialists

One small machine is useful. Several, each with its own speciality, get
interesting.

Give dictation to one board, translation to the old phone in the drawer, chat to
the computer that has the memory for it. Your apps still know a single address:
the main machine passes each request to the right specialist. If one goes away,
the next machine you chose takes over, or the main one, when it has the same
model.

```mermaid
flowchart LR
    A[Your apps] --> M((MoaWee))
    P[Your phone] --> M
    M --> S1[A small board<br>listens]
    M --> S2[An old phone<br>translates]
    M --> S3[A bigger computer<br>chats]
```

Adding a machine takes a click or a short code, and everything is then managed
from the main one. It was tried for real with four machines: an Orange Pi, a 2019
Galaxy A70, a Windows PC and a Linux one.

## And it grows with you

The same MoaWee is made to go from a single-board computer to a workstation. A
bigger machine keeps more models loaded, runs larger ones, and can serve the
small ones around it. One click measures a model on the machine and keeps the
settings that suit it: no size is assumed. So far it has run small models, on
processors alone; graphics cards are on the [roadmap](#where-it-stands).

## See it

<table>
  <tr>
    <td width="50%"><img src="docs/images/app-dictation.png" alt="Dictation in the app"><br><b>The app</b>, for Windows: chat, dictation, translation and voice.</td>
    <td width="50%"><img src="docs/images/panel.png" alt="The administration page"><br><b>The control page</b>, in any browser: memory, models and machines at a glance.</td>
  </tr>
  <tr>
    <td align="center"><img src="docs/images/phone.png" alt="The app on a phone" width="240"><br><b>The same app on Android.</b></td>
    <td align="center"><img src="docs/images/machines.png" alt="Several machines managed from one page"><br><b>Several machines</b>, one page.</td>
  </tr>
</table>

The real interfaces, with [sample data](docs/README.md#the-pictures).

## Where it stands

MoaWee is young, and already used every day.

| | |
|---|---|
| **In daily use** | The Orange Pi Zero 3W, and live dictation in French through [our version of Handy](https://github.com/ArthurReboulSalze/Handy/releases/latest) ([which systems](docs/connect.md#handy)) |
| **Works, tried for real** | Four machines behind one address; the app on a Galaxy A70; translation on Windows and Linux PCs, and speech on the Linux one |
| **Written, not tried for real yet** | Chat with LM Studio's models (their list is read); pictures, videos, music and sounds, through WanGP, FreeVideo and VoiceStudio |
| **Next** | Dictation on Windows and Linux PCs, speech on Windows, graphics cards, a one-command installer |
| **Later** | Safe access from the Internet, small companion devices with an avatar |

MoaWee is made for a trusted home network: **don't open it to the Internet
yet**. Away from home, a VPN to your own network is the way for now.

## Get started

On a computer that has LM Studio, with Python 3.9 or later and nothing else to
install:

    python pipeline/passerelle.py
    python panneau/serveur.py

Open `http://127.0.0.1:8890`, add LM Studio under Connections, and its models
join MoaWee's. For MoaWee's own engines, a small board or a phone, follow the
[installation guide](docs/install.md).

## Documentation

| I want to… | Read |
|---|---|
| install it | [Installation](docs/install.md) |
| use it every day | [User guide](docs/guide.md) |
| connect a program | [Connecting a program](docs/connect.md) |
| run several machines | [Several machines](docs/machines.md) |
| know what is protected | [Security](docs/security.md) |
| see the figures | [Performance](docs/performance.md) |
| understand or change the code | [Architecture](docs/architecture.md) and [Development](docs/development.md) |

Everything else is in the [documentation index](docs/README.md). AI agents start
with [AGENTS.md](AGENTS.md).

## Credits

MoaWee stands on [llama.cpp](https://github.com/ggml-org/llama.cpp), Piper,
Cohere Transcribe, PLaMo and others, listed in [THIRD_PARTY.md](THIRD_PARTY.md).
No model is distributed here: each keeps its own license, to read before using
it. PLaMo is free for personal, non-commercial use only.
