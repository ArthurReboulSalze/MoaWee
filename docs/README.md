# Documentation

New here? The [README](../README.md) says what MoaWee is. This page says where
everything else is written.

## Using it

| Page | What it answers |
|---|---|
| [Installation](install.md) | what is needed, on which systems it was tried, how to start it and keep it running |
| [User guide](guide.md) | the app, the administration page, the commands on the machine |
| [Connecting a program](connect.md) | the address and the model names to give a program; using the models of LM Studio and others; chaining models |
| [Several machines](machines.md) | giving part of the work to another board, a phone or a computer |
| [Security](security.md) | who can reach what, keys, passwords, HTTPS, known issues |
| [Performance](performance.md) | every measure, with its date, how it was made and what it does not say |

## Understanding and changing it

| Page | What it answers |
|---|---|
| [Architecture](architecture.md) | the programs, the ports, how a request travels, how memory is shared, where files are |
| [Development](development.md) | tests, building the apps, the logo, these pictures |
| [The Android app](../interface/android/README.md) | how it is built without Android Studio |
| [AGENTS.md](../AGENTS.md) | the starting point and the rules for AI agents |
| [Third-party components](../THIRD_PARTY.md) | what MoaWee uses, and under which licenses |

## References

These say exactly how things behave. When another page disagrees with one of
them, the reference is right.

| Page | What it is |
|---|---|
| [FORMAT.md](../FORMAT.md) | the exchange format, version 1: what programs send and receive |
| [Interface, version 2](spec-v2.md) | channels, live dictation, jobs, connections, states, measures |
| [Network](network.md) | several machines behind one address: design, routes, security |
| [Accelerators](acceleration.md) | the plan for graphics cards; nothing of it is written yet |
| [The plan](standardisation.md) | what is written, what was tried for real, what is left |

## What is left to do

[The plan](standardisation.md) has the details. Mainly:

- **Dictation:** how many words are wrong with a real voice, and other
  languages than French.
- **Always ready:** a locked channel that answers as fast after hours of
  silence (`awake`). Written, off, and not measured yet.
- **Other machines:** dictation on Windows and Linux x86-64, speech on Windows,
  graphics cards, other boards, each measured and tuned core by core.
- **Several machines:** four work together; choosing the best of those that have
  a model is still to be written, and how fast a phone answers after hours asleep
  is not known.
- **Pictures, videos, music, sounds:** the first trials with the real programs.
- **Access from outside:** a VPN for now; the encrypted port later.
- **Installing:** one command instead of a guide.
- **Later:** small companion devices with an avatar, and a more advanced
  chatbot structure.

## The pictures

The pictures of these pages show the real interfaces in front of **sample
data**: the conversations, the texts and the machines are made up. The speeds
and the memory shown for each channel are those of an Orange Pi Zero 3W.
[How they are made](development.md#the-pictures).
