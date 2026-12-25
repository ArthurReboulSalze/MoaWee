<p align="center">
  <img src="assets/logo/icon-light-rounded.svg" alt="MoaWee logo" width="130">
</p>

<h1 align="center">MoaWee</h1>

<p align="center"><b>Tiny AI server</b><br>From a credit-card board to a workstation: every machine you own, one AI.</p>

<p align="center">
  <img src="docs/images/mesh.svg" alt="A tiny board listens, an old phone translates, a laptop speaks and a workstation runs bigger models. MoaWee gathers them and answers your computer, your phone and your programs at one address." width="880">
</p>

Most AI bets on one giant model, in one giant machine, usually someone else's.

**MoaWee bets on a team.** Every machine you own can join: a board smaller than a
credit card, the phone in the drawer, a laptop, a workstation. Each one runs the
models that fit it, small specialists on the small ones, bigger models on the big
ones. MoaWee links them into a mesh that your apps see as **one AI server**, at
one address, in your own home.

Start with a single machine, of any size. Add the others when you want more.

## One program, every size of machine

MoaWee assumes no size. One click measures a model on the machine it runs on and
keeps the settings that suit it, so the same program is at home at both ends:

| On… | MoaWee… | So far |
|---|---|---|
| **a tiny board** | keeps three small specialists loaded at once: it listens, translates and speaks | in daily use |
| **an old phone** | turns it into a node that takes over part of the work | tried: dictation, translation, voice, chat |
| **a laptop or a PC** | does the same work faster, and adds its memory to the mesh | tried: translation and voice |
| **a workstation** | keeps more models loaded, runs larger ones, and brings in the models of LM Studio or another OpenAI-compatible server | a Ryzen 9 PC served as a node; larger models and graphics cards are [next](#where-it-stands) |

A mesh can be all small, all big, or mixed. A workstation can lend its strength
to the small machines around it, and a tiny board can be the front door of a big
one.

**Why "tiny", then?** Because MoaWee is light, about 60 MB of memory for the
server and its control page, and because it was tuned where nothing can be
wasted. What runs well on a tiny board only runs better with more.

## The proof, starting with the smallest

| | |
|---|---|
| **A whole voice system on a tiny board** | An Orange Pi Zero 3W, smaller than a credit card, with 4 GB of memory, runs speech-to-text, translation and text-to-speech smoothly. The three models stay loaded together, with 1.9 GB still free |
| **Where an all-in-one model can't** | On that board, an "omni" model that listens, answers and speaks by itself took 82 s to transcribe 68 s of dictation. The small model that only listens took 19 s |
| **3 seconds** | From a short spoken sentence to the first word of its spoken translation, on that board alone |
| **Over 2× faster together** | Three requests at once: 1.5 s with three machines, 3.4 s or more on the board alone |
| **Old hardware keeps up** | A sentence translated in 1.1 s by the board, 1.0 s by a 2019 phone, 0.6 s by a computer with a 2015 laptop chip |
| **4 machines, 1 address** | Those three and a Windows PC, tried together at home |

No graphics card was used for any of it, and no cloud.
[Every measure, and how it was made](docs/performance.md)

## Why a team of specialists works

**A specialist needs less.** To translate two sentences, a translation model of
0.8 billion parameters takes 2.9 seconds on the board. A general chat model twice
its size takes 5.3, and twice the memory.

**A team works in parallel.** While one machine transcribes, another translates
and a third speaks. Nobody waits for the big model to be free.

**It grows piece by piece.** Need more? Add a machine, small or big. The hardware
you already own counts.

**It bends instead of breaking.** When a machine leaves, the next one that has the
model does its work, or the main one.

## How the mesh works

1. **One main machine is the front door.** Your apps know its address and nothing
   else. It can be the smallest of them all.
2. **The others join as nodes,** in one click or with a short code. They need
   MoaWee and your network; the link between machines is encrypted.
3. **You give each one its job.** Dictation here, translation there, the larger
   models on the machine that has the memory for them. Several can share a job,
   in the order you choose.
4. **Every request finds its specialist.** MoaWee picks the machine, loads the
   model, makes room in memory, and sends the answer back to whoever asked.
5. **Requests can cross several models.** Speak French, hear English: one request
   goes through listening, translation and voice.

Everything is run from the centre. One page shows the whole mesh; click a machine
to see its memory, load a model, lock it or keep it ready.

<p align="center">
  <img src="docs/images/machines.png" alt="The mesh in the control page: a main board, a desk computer and an old phone, with the settings of the phone open" width="820">
</p>

## What your apps get

- **One address for every kind of model.** Speech-to-text, translation, chat and
  text-to-speech today. Pictures, videos, music and sounds are next.
- **The API they already speak.** MoaWee is OpenAI-compatible: a program that lets
  you choose its server address can talk to it.
- **Text while you are still talking.** Speech can be transcribed as you say it,
  so it is ready about a second after you stop.
- **Models that are ready.** They load when needed and leave when another needs
  the room. Keep your favourites warm, lock the ones that must never leave.
- **Room for what you already run.** LM Studio, or another OpenAI-compatible
  server, joins the same address.

<table>
  <tr>
    <td width="68%"><img src="docs/images/app-dictation.png" alt="Dictation in the app"><br><b>The app</b>, for Windows: dictation, translation, voice and chat.</td>
    <td align="center"><img src="docs/images/phone.png" alt="The app on a phone" width="220"><br><b>The same on Android.</b></td>
  </tr>
</table>

The real interfaces, with [sample data](docs/README.md#the-pictures).

## Where it stands

MoaWee is young, and already used every day.

| | |
|---|---|
| **In daily use** | The Orange Pi Zero 3W, and live dictation in French through [our version of Handy](https://github.com/ArthurReboulSalze/Handy/releases/latest) ([which systems](docs/connect.md#handy)) |
| **Works, tried for real** | Four machines behind one address, the main one doing the work of a machine that stops; the app on a Galaxy A70; translation on Windows and Linux PCs, and speech on the Linux one |
| **Written, not tried for real yet** | The order between several machines that share a job; chat with LM Studio's models (their list is read); pictures, videos, music and sounds, through WanGP, FreeVideo and VoiceStudio |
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
