# Several machines

Another machine at home that runs MoaWee, a phone for example, can serve some
of the models. Your apps keep talking to the first one, which passes the
requests on.

![Two other machines in the administration page](images/machines.png)

*[Sample data](README.md#the-pictures): two other machines, one translating and
one chatting.*

## Adding a machine

MoaWee must run on both: see [Installation](install.md). Then, in the
administration page, under **Machines**:

1. **On the other machine, once:** *Change*, beside the sentence that says who may
   manage it, and allow it, without a password or with one of its own (12
   characters at least).
2. **On the machine your apps talk to:** *Add a machine*. The other one is
   found on the network; **Add** takes it.
3. **Choose what it does:** click the machine in the star, then *Use it there*,
   next to each model to hand over.

Without step 1, the same window shows a code, good for ten minutes and one
machine, to give on the other one under *Join another machine*.

The same from a terminal, on the machine itself:

    python3 ~/pipeline/network.py adoption open   # on the other one: it may be taken (or: password, off)
    python3 ~/pipeline/network.py add <machine>   # on the main one: takes it (--password if it has one)
    python3 ~/pipeline/network.py code            # on the main one: a code instead
    python3 ~/pipeline/network.py join <code>     # on the other one: uses that code
    python3 ~/pipeline/network.py status          # the role of this machine, and the others

## Managing it from the main machine

The star shows the main machine in the middle and the others around it: what each
one serves, its free memory, and whether it is there. A dashed, grey branch is a
machine that is away. The app shows the same star on its Status page.

Choose a machine to open its settings. Its processor load is there when its
system gives it, and under **Settings** each of its channels can be loaded,
locked, kept warm, given another model, or closed when the machine has too much
to do.

A machine that works for another one answers only that one: it no longer serves
the rest of the network by itself. **Remove**, on the main machine, or
**Leave**, on the other, ends it.

## When a machine is away

Several machines may have the same model: they are asked in the order you chose.
When none of them can answer, the main machine does the work itself if it has
the model, unless you turn that off when you hand the model over, or later under
Settings: requests are then refused instead. A machine that says it is leaving
is replaced at once; one that vanishes, after up to 30 seconds. A text already
being written cannot be resumed, and the program is told so.

A voice chooses the machine too. One that does not have the voice asked for, or
none for the language, is passed over: the next one reads the text, and the first
keeps its other work.

If the **main** machine stops, everything stops, even if the others are fine.
Make it the most reliable one, on a cable if you can.

## What was tried

| | |
|---|---|
| An Orange Pi Zero 3W with a Galaxy A70 (2019, Android) | on 22 December 2026: dictation, speech and chat served by the phone; the phone frozen on purpose in the middle of a transcription, and the Orange Pi finished it |
| An Orange Pi with a Windows PC | on 23 December 2026: the PC taken and managed from the Orange Pi, with its password |
| Four machines at once: an Orange Pi with a Galaxy A70, a Windows PC and a Debian computer | on 25 December 2026: one job each, then one request that crossed all four; a machine killed or frozen on purpose, and the Orange Pi did its work |
| A phone that changes network | on 25 December 2026: the Galaxy A70 changed Wi-Fi, so address, three times; it served speech from its new address after the first change, and was online again after the third. How long it was away was not measured |
| A third machine taking over, instead of the main one | in the automatic tests only, with fake engines |
| A phone asleep for hours | not tried |

Figures: [Performance](performance.md#several-machines).

How it works, its commands and its routes: [network.md](network.md).
