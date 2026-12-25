# Performance

Every measure MoaWee's pages quote, with its date and what it does not say.
Unless noted, they were made on one **Orange Pi Zero 3W**: 2 Cortex-A76 and 6
small Cortex-A55 cores, 4 GB of RAM, Linux ARM64, models on a microSD card. No
graphics chip was used. Another machine, even another board of the same kind,
will give other figures: the **Benchmark** button of the administration page
measures yours.

## Three models at once

Listening, translating and speaking stay loaded together, with 1.9 GB free.

| Role | Model | Memory | Cores |
|---|---|---|---|
| Listen | Cohere Transcribe 2.0 Nano | 445 MB | all |
| Translate | PLaMo 3 Translate 0.8B | 707 MB | 2 to write, all to read |
| Speak | Piper, voice `jessica` | 431 MB | 4 since its benchmark, all before it |
| Chat, instead of translating | LFM3 1.7B | 1.4 GB | 2 to write, all to read |

The translator and the chat model take turns on this board. A big chat model
(Gemma 4 E2B, Ministral 3 3B) loads alone; transcription and speech come back on
the next request that needs them.

Asked at the same moment, the three share the 8 cores: they finish in 12.2 s,
against 10.5 s one after the other. The gain is elsewhere: no request waits for
a model to load, and a chain overlaps its steps, reading one sentence aloud
while the next is being written.

MoaWee itself is small beside them: on 2026-12-25, on this board, its gateway
held 36 MB of memory and its administration page 23 MB.

### One model for everything

LFM3-Omni-2B listens, answers and speaks by itself. It was tried on this board on
2026-12-21, in its Q4_K_M files, against the models above:

| | LFM3-Omni-2B | One model per job |
|---|---|---|
| Transcribe 68 s of dictation in French | 82 s (84 to 85 s with more cores) | 19 s, nearly the same text |
| First word of the answer to a spoken question | 2.6 to 4.0 s | 1.4 to 2.5 s |
| Right answers to 4 spoken questions | 1 | 4 |
| Read a sentence aloud in French | 27.7 s for 8.5 s of sound | 1.6 s for 9.2 s |
| Memory | 1.8 to 1.9 GB | 1.8 GB to listen and answer |

Dictation was ten real recordings; the questions were read by a synthetic voice,
and four are few. llama.cpp calls its audio input experimental. On a more
powerful machine this was not tried.

## Speed of each model

Measured by hand on 2026-12-21, median of 3. Transcription runs at **3.4× real
time** (17.9 s of audio in 5.3 s), speech at **6.6×** (11.3 s in 1.7 s).

| Text model | Writes (tokens/s) | Reads (tokens/s) | Translates two sentences |
|---|---|---|---|
| PLaMo 3 Translate 0.8B | 18.5 | 54 | 2.9 s |
| LFM3 1.7B | 8.7 | 61 | 5.3 s |
| Qwen3.5 2B | 6.9 | 51 | 5.9 s |
| Gemma 4 E2B ¹ | 5.9 | 98 | 6.7 s |
| Ministral 3 3B ¹ | 3.9 | 29 | 10.8 s |

¹ Loads alone (3.0 and 2.8 GB).

These are speeds. How good each translation is was not scored.

MoaWee's own benchmark, on 2026-12-22, on the same board. It uses other texts
and recordings, so its figures differ a little:

| Model | Loads in | Speed | Memory |
|---|---|---|---|
| Cohere Transcribe 2.0 Nano | 5.7 s | 3.7× real time | 389 MB |
| PLaMo 3 Translate 0.8B | 4.3 s | writes 17.3, reads 86.3 tokens/s | 712 MB |
| LFM3 1.7B | 16.4 s | writes 8.4, reads 64.2 tokens/s | 1.4 GB |
| Piper | 1.8 s | 6.0× real time | 284 MB |

Loading times are the median of the last loads; the microSD card reads 70 MB/s.

## Choosing the cores

Cores were weighed one by one. Writing text is limited by memory, not by
computing: LFM3 writes 6.4 tokens/s on 1 core, **8.6 on 2**, and 7.5 on 8.
Transcription gains from every core (3.7× real time on 8, 2.8× on 4), speech
hardly (6.2× on 8, 6.0× on 4), so the benchmark leaves it 4. When two settings
are within 5 %, the one with fewer threads is kept.

The benchmark tries a few settings and applies the best. To impose others, name
them in [the machine file](architecture.md#settings). `TRANSCRIBE_THREADS`,
`VOIX_THREADS` and `CHAT_THREADS` do it for engines run as systemd services.

## Listening while you speak

Measured on 2026-12-23, in French, **with a synthetic voice**, 132 words in all:

| | Text complete after the last word | Wrong words |
|---|---|---|
| speaking with pauses | 0.8 s at the median (0.5 to 1.3) | none |
| speaking without a pause | 1.5 s at the median (0.7 to 2.0) | none |

It is also in daily use, in French, with a real voice and a real microphone,
through [Handy](connect.md#handy). In its log of 2026-12-25, 24 dictations out
of 24 gave their text, about 1 s after the recording stopped (median 1 s, 2 s at
most, in a log precise to the second); the longest lasted 57 s. This is not the
measure of the table: it counts from the end of the recording, not from the last
word, and nobody counted the wrong words. Other languages are still to be tried.

## Several models in a row

For a short sentence, with the models loaded:

| Path | First result |
|---|---|
| speech → text | 1 s |
| speech → text, sent while you speak ² | text during the speech, the last words 0.8 s after it |
| speech → text → translation | 2 s |
| speech → text → translation → speech | 3 s to the first spoken word |
| speech → text → chat → speech | 1 s to the first word, 7 to 12 s to the first spoken sentence |

² By [its own route](connect.md#dictating-while-you-speak), not `/v1/pipeline`.

From a cold start, the first translation chain takes 22 s.

## Several machines

**Two.** Measured at home on 2026-12-22: a PC asking the Orange Pi, whose work was done
by a Galaxy A70, both on 2.4 GHz Wi-Fi. Medians:

| Request | The Orange Pi alone | The phone, through the Orange Pi |
|---|---|---|
| Transcribe a 5 s sentence | 1.57 s | 1.83 s |
| Say it | 1.56 s | 1.48 s |
| Chat, LFM3 1.7B | 8.4 tokens/s | 9.0 to 10.3 pieces/s, the first after 0.7 to 1.0 s |

With the phone frozen in the middle of a transcription, the Orange Pi took the
work back and answered after 9.8 s in all.

**Four.** On 2026-12-25, with a Windows PC and a Debian computer too, all on their
processors alone:

- three requests at once (speech, translation, transcription) took 3.4 to 4.0 s
  on the Orange Pi alone, and 1.4 to 1.5 s with one machine for each;
- a chain gains little or loses, since each step waits for the one before:
  transcribe, translate and say took 4.2 to 4.4 s on the Orange Pi alone, 3.6 to
  7.0 s on three machines.

The details, the delays seen and what they do not prove:
[network.md](network.md#going-through-the-host).

## Other machines

| Machine | What was measured |
|---|---|
| Windows 11 PC, processor alone, 4 threads | PLaMo loads in 2.8 s and translates a sentence in 0.2 to 0.5 s, in 708 MB |
| Galaxy A70 | the best threads for PLaMo and LFM3: 2 to write, 6 to read ([profile](../catalogue/machines/samsung-galaxy-a70.json)) |
| A graphics card, macOS, another board | nothing yet |

What runs where, and what was not tried: [Installation](install.md).
