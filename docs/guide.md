# User guide

MoaWee has two faces. The **app** is where you use the models: chat, dictate,
translate, listen. The **administration page** is where you look after the
machine: what is loaded, which model does what, which machines help.

The pictures show [sample data](README.md#the-pictures).

## The app

![A chat in the MoaWee app](images/app-chat.png)

It runs on Windows and on Android phones (ARM64, Android 8 or later), with the
same pages. There is no download yet: [build it](development.md#the-desktop-app).
On its first start, open **Settings** and give the name or the address of the
machine that runs MoaWee, on your local network.

| Page | What you do there |
|---|---|
| Status | see the machines and the memory, start and stop models, choose the server's voice |
| Chat | talk with a character, in writing or aloud |
| Dictation | speak, and get the text |
| Translation | type or speak, and read or hear the translation |
| Speech | have a text read aloud, with a choice of voices and speeds |
| Settings | the server's address, the language you speak |

**The microphone.** Hold the button to talk, and release it to send. Or tap it
to lock it, and tap again to stop. Esc cancels. The app sends the recording
once you have finished; text that arrives while you speak is, for now, for
[programs that ask for it](connect.md#dictating-while-you-speak), such as Handy.

**Characters.** In Chat you talk to a character whose name, personality, voice
and colour you choose. Three are there to start with; edit them or write your
own.

**Voice replies.** The character can answer aloud, sentence by sentence. "Hide
the text" is for listening only. Options that a model leaves no room for are
greyed out: a large chat model takes all the memory of a small board, so it
cannot also speak.

![Dictation in the app](images/app-dictation.png)

**The Status page needs HTTPS.** Models work without it, but the app checks
the certificate of the administration page. See
[The page over HTTPS](security.md#the-page-over-https).

## The administration page

![The administration page](images/panel.png)

Open `https://<machine>:8890` in any browser on the network, for instance
`https://orangepizero3w.local:8890`. Before a certificate is installed it is
`http://`, and on Windows it answers that computer only, at
`http://127.0.0.1:8890`.

**Machines** draws them as a star: the main one in the middle, those that help it
around. Choose one to open its settings: [Several machines](machines.md).

**This machine** shows the memory, model by model, then swap, temperature, load
and uptime. A figure the system does not give is left out.

**Channels** are the kinds of work: speech to text, text to speech,
translation, chat. Each has its model and its buttons:

| Button | Does |
|---|---|
| Start, Stop | loads the model now, or frees its memory. The next request loads it again |
| Restart | stops the model, then loads it again |
| Lock | never unloads it to make room for another |
| Keep warm | loads it when the machine starts, and again whenever it fits |
| Close | stops it and refuses its requests, until you open it again |
| Benchmark | tries a few settings on this machine and keeps the best. It takes a minute or two, during which requests wait |

You don't have to start anything by hand: a model loads when something is asked
of it. Lock and warm together mean "always there". When what you ask does not
fit, the page says so with the figures; [how memory is
shared](architecture.md#memory) explains why.

**Connections** bring in the models of other programs, such as LM Studio:
[Models of other programs](connect.md#models-of-other-programs).

**Password.** Until you set one, anybody on your network can use this page.
It is one button, at the top: [The page's password](security.md#the-pages-password).

## On the machine, in a terminal

Optional commands, to copy from `bin/` as said in
[Installation](install.md#keeping-it-running-on-linux). One per channel:

| Command | Channel |
|---|---|
| `transcriptionctl` | speech to text |
| `voixctl` | text to speech |
| `plamoctl` | translation |
| `chatctl` | chat |

    chatctl status          # what it does now, and its memory
    chatctl on              # loads it now
    chatctl off             # stops it
    chatctl restart         # stops it, then loads it again
    chatctl enable          # loads it now, and at every start
    chatctl disable         # stops it; from then on, loaded on demand
    chatctl startup yes     # only sets whether it loads at start (yes or no)
    chatctl choose qwen     # lfm, qwen, ministral or gemma
    voixctl choose siwis    # jessica, pierre, siwis, tom or kokoro

`menu-pi` offers the same with arrow keys, over SSH (`ssh -t`).
