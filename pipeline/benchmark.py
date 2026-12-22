"""The benchmark of one model on this machine: it starts the model's engine with a few settings, gives each
the same work, and keeps the fastest. A handful of starts, a minute or two on a small board.

What is worth trying comes from the machine (launcher.py): its fast cores, half of its cores, all of
them, and, where the cores are of several kinds, the fast ones alone. For a text model reading and
writing are two settings that do not depend on each other: each start tries one of both.
"""
import io
import json
import struct
import time
import urllib.request
import wave

import launcher

WRITTEN = 48        # tokens written at each try
READY = 180         # seconds an engine may take to load
TEXT = ("The harbour was quiet that morning. A few boats came back from the night with their nets still wet, "
        "and the gulls followed them to the quay, where two old men were already mending ropes and talking "
        "about the weather. ") * 6
SENTENCE = ("Bonjour, ceci est une phrase de mesure. Elle dure quelques secondes, le temps de savoir à quelle "
            "vitesse cette machine parle et écoute.")
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Failed(Exception):
    pass


def settings_to_try(kind, cores=None, frequency=None):
    """[{"write": threads, "read": threads}] and maybe, last, the fast cores alone ({"cores": [...]})."""
    cores = launcher.available_cores() if cores is None else cores
    fast, total = launcher.writing_threads(cores, frequency), len(cores)
    writes = sorted({fast, min(total, 2 * fast), max(1, total // 2), total, *([total // 4] if total > 8 else [])})
    reads = sorted({max(1, total // 2), max(1, 3 * total // 4), total}, reverse=True)
    if kind != "llama.cpp":  # one setting: the threads of the calculation
        return [{"read": n} for n in sorted({fast, *reads}, reverse=True)]
    tries = [{"write": writes[min(i, len(writes) - 1)], "read": reads[min(i, len(reads) - 1)]}
             for i in range(max(len(writes), len(reads)))]
    try:
        speeds = {core: (frequency or launcher.read_frequency)(core) for core in cores}
        best = [core for core in cores if speeds[core] == max(speeds.values())]
        if len(best) < total:
            tries.append({"write": len(best), "read": len(best), "cores": best})
    except (OSError, ValueError):
        pass
    return tries


def tone(seconds=8, rate=16000):
    """Something to listen to on a machine that has no voice: the length of the audio is what counts."""
    file = io.BytesIO()
    with wave.open(file, "wb") as sound:
        sound.setnchannels(1), sound.setsampwidth(2), sound.setframerate(rate)
        sound.writeframes(b"".join(struct.pack("<h", 6000 if i // 40 % 2 else -6000) for i in range(seconds * rate)))
    return file.getvalue()


def length(audio):
    """Seconds of a WAV file."""
    with wave.open(io.BytesIO(audio)) as sound:
        return sound.getnframes() / sound.getframerate()


def ask(port, path, body, mime="application/json"):
    data = body if isinstance(body, bytes) else json.dumps(body).encode()
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data, {"Content-Type": mime})
    with OPENER.open(request, timeout=READY) as answer:
        return answer.read()


def work(kind, port, audio):
    """One try at an engine that is ready: {"write_tps", "read_tps"} or {"realtime_factor"}."""
    if kind == "llama.cpp":
        said = json.loads(ask(port, "/completion", {"prompt": TEXT, "n_predict": WRITTEN, "cache_prompt": False,
                                                    "temperature": 0, "ignore_eos": True}))["timings"]
        return {"write_tps": said["predicted_per_second"], "read_tps": said["prompt_per_second"]}
    start = time.monotonic()
    if kind == "transcribe.cpp":
        ask(port, "/v1/audio/transcriptions?language=fr", audio, "audio/wav")
        return {"realtime_factor": length(audio) / (time.monotonic() - start)}
    spoken = ask(port, "/v1/audio/speech", {"input": SENTENCE, "response_format": "wav"})
    return {"realtime_factor": length(spoken) / (time.monotonic() - start), "audio": spoken}


def until_ready(port, failed):
    limit = time.monotonic() + READY
    while time.monotonic() < limit:
        problem = failed()
        if problem:
            raise Failed(problem)
        try:
            with OPENER.open(f"http://127.0.0.1:{port}/health", timeout=2) as answer:
                if answer.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.1)
    raise Failed(f"not ready after {READY} s")


def best_of(results, speed, threads):
    """The fastest, or the one with fewer threads when it is as fast to 5 %: the cores left serve the others."""
    top = max(one[speed] for one in results)
    return min((one for one in results if one[speed] >= 0.95 * top), key=lambda one: (one["setting"][threads], -one[speed]))


def run(kind, port, engines, unit, configure, audio=None, tries=None):
    """Tries the settings on `engines`, a Launcher that starts `unit` as configure(setting) last said. Returns
    what is worth keeping: {"threads", maybe "cores", the speeds, "memory_mb"} and [the loading times]."""
    results, loads = [], []
    for setting in tries or settings_to_try(kind):
        configure(setting)
        start = time.monotonic()
        try:
            engines.run("start", unit)
            until_ready(port, lambda: engines.failed(unit))
            loads.append(time.monotonic() - start)
            both = [work(kind, port, audio or tone()) for _ in range(2)]  # the better of two: the least disturbed
            results.append(dict({key: max(one[key] for one in both) for key in both[0] if key != "audio"},
                                setting=setting, memory=engines.memory(unit)))
        except (OSError, ValueError, LookupError) as error:
            raise Failed(f"{type(error).__name__}: {error}") from None
        finally:
            engines.run("stop", unit)
    memory = max((one["memory"] or 0 for one in results), default=0)
    kept = {"memory_mb": memory} if memory else {}
    if kind != "llama.cpp":
        best = best_of([one for one in results if "cores" not in one["setting"]], "realtime_factor", "read")
        kept.update(threads={"read": best["setting"]["read"]}, realtime_factor=round(best["realtime_factor"], 1))
        alone = None
    else:
        free = [one for one in results if "cores" not in one["setting"]]
        writes, reads = best_of(free, "write_tps", "write"), best_of(free, "read_tps", "read")
        kept.update(threads={"write": writes["setting"]["write"], "read": reads["setting"]["read"]},
                    write_tps=round(writes["write_tps"], 1), read_tps=round(reads["read_tps"], 1))
        alone = None
        for one in results:  # the fast cores alone, if an ordinary request ends sooner: 200 tokens read, 60 written
            if "cores" in one["setting"] and (200 / one["read_tps"] + 60 / one["write_tps"]
                                              < 200 / reads["read_tps"] + 60 / writes["write_tps"]):
                alone = one["setting"]["cores"]
                kept.update(threads={key: one["setting"][key] for key in ("write", "read")},
                            write_tps=round(one["write_tps"], 1), read_tps=round(one["read_tps"], 1))
    if alone:
        kept["cores"] = alone
    return dict(kept, tried=[dict(one["setting"], **{key: round(value, 1) for key, value in one.items()
                                                     if key in ("write_tps", "read_tps", "realtime_factor")})
                             for one in results]), loads
