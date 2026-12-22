# Accelerators: the plan

MoaWee runs on processors only today. This is what using a graphics card
involves, written before any code. Lines marked **to check** are not
verified yet: they are the first things to try, not facts.

## Principles

1. **The processor always works.** An accelerator is an option the benchmark
   has to earn: if it is not faster on this machine for this model, it is not
   used.
2. **Ask the engine, not the system.** What counts is what an installed
   engine can really use. Each engine is asked for its devices; the system is
   only probed to explain a missing one ("NVIDIA card found, but this build
   of llama.cpp has no CUDA").
3. **Per engine, per model.** A 1.7B chat model gains a lot from a graphics
   card; a Piper voice already runs faster than real time on two cores. Only
   what makes sense is offered.
4. **Graphics memory is a second budget.** A model loaded on the card uses
   its memory, not the machine's. The loading rules and the tiers count both.

## What each engine can use

| Engine | Channels | Accelerators | Note |
|---|---|---|---|
| llama.cpp | `llm`, `translation` | CUDA (NVIDIA), Vulkan (NVIDIA, AMD, Intel, some ARM), HIP/ROCm (AMD), Metal (Apple) | One build per accelerator. Layers can be split between card and processor when the card's memory is short. |
| transcribe.cpp | `stt` | Vulkan, Metal | **To check:** which accelerators the Python package used here is built with, per platform. |
| onnxruntime (Piper, Kokoro) | `tts` | CUDA, DirectML (Windows, any card), OpenVINO (Intel), CoreML (Apple) | One Python package per accelerator. Expected to stay on the processor for Piper; **to check** for Kokoro. |

AMD on Linux has two roads: ROCm (faster, few supported cards, heavy to
install) and Vulkan (works on almost any card). Vulkan first, ROCm only if
the benchmark shows a gain worth its installation.

On the Orange Pi Zero 3W: **to check** whether the board's graphics chip has
a Vulkan driver that llama.cpp accepts. Expected result: processor only.

## What it involves

**Binaries.** No accelerator works without the matching build of the engine.
llama.cpp publishes builds for Windows (processor, CUDA, Vulkan, HIP) and
Linux (processor, Vulkan); CUDA on Linux is built from source. The install
guide of step 5 picks the build from what the machine has, and never
downloads several gigabytes without asking.

**The catalogue.** A model's `settings` say what it can use
(`"acceleration": ["cuda", "vulkan"]`), not what a machine should use.

**The machine profile.** It records what the engines found (device, memory)
and, per model, the setting the benchmark kept: accelerator, layers on the
card, threads.

**The benchmark.** For each model it tries the processor, then each
accelerator the model and the machine have in common, with all layers on
the card, then fewer if the memory is short. It keeps the fastest that fits
and says by how much.

**Loading rules.** `memory_mb` is charged to the card or to the machine,
depending on where the model is loaded. `exclusive`, `locked` and the
refusals use the right budget and name it in their message.

**Failure.** A model that fails to load on the card is loaded on the
processor, and the administration page says so. A request is never lost to a
driver.

## Order of work

1. The profile and the benchmark on the processor (step 2).
2. Vulkan with llama.cpp on Windows and Linux x86-64: one build covers three
   brands of cards.
3. CUDA with llama.cpp, where Vulkan leaves speed on the table.
4. `stt`, once transcribe.cpp's accelerators are known.
5. ROCm and Metal, when a machine is there to test them.
