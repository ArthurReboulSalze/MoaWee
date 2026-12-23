"""Is a text heard while the user speaks as good as the one of the whole recording? Measured on synthetic speech.

    python outils/live_quality.py [--gateway http://127.0.0.1:8884] [--folder /tmp/live] [--only fr] [--pause 0.7 ...]
    python outils/live_quality.py --live      # through the sessions, at the speed of speech
    python outils/live_quality.py --delays    # from the last word to the text, for 5, 15 and 30 seconds of speech

Every line gives the free memory and the temperature, where the machine tells them. The measure stops by
itself below 500 MB or above 75 degrees, and rests between two recordings (--rest, seconds).

The sentences below are ours, spoken by the gateway's own voices, with pauses between and inside sentences,
in silence, in a noisy room and from far away. Each recording is transcribed whole, then cut by live.Cutter,
and both texts are compared with what was said: words alone, then words with their capitals and punctuation.
Needs numpy and soxr, which the transcription service has.
"""
import argparse
import io
import json
import re
import sys
import threading
import time
import urllib.request
import wave
from pathlib import Path

import numpy as np
import soxr

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import live  # noqa: E402

RATE = 16000
# (language, voice, [(what is said, seconds of silence after it)])
SPOKEN = {
    "fr-letter": ("fr", "siwis", [
        ("Bonjour Madame.", 0.9), ("Je vous écris au sujet de la réunion de jeudi prochain.", 0.8),
        ("Je ne pourrai pas être présent le matin,", 1.0), ("parce que je dois passer à la mairie,", 0.5),
        ("mais je peux venir en début d'après-midi.", 0.9), ("Est-ce que cela vous convient ?", 1.2),
        ("Si ce n'est pas possible,", 0.9), ("nous pouvons aussi nous parler au téléphone vendredi.", 0.8),
        ("Merci d'avance pour votre réponse.", 0.6), ("Bonne journée.", 0.5)]),
    "fr-notes": ("fr", "upmc", [
        ("Alors, pour le jardin,", 1.1), ("il faut d'abord retourner la terre près du mur,", 0.8),
        ("puis planter les tomates et les courgettes.", 1.0), ("Les fraises,", 0.9),
        ("on les mettra plutôt à l'ombre du cerisier.", 0.8), ("Ah oui,", 0.8), ("et penser à acheter un arrosoir,", 0.7),
        ("parce que l'ancien est percé.", 1.4), ("Sinon,", 1.0), ("la barrière du fond ne ferme plus très bien.", 0.9),
        ("Je demanderai à mon voisin s'il peut me prêter ses outils.", 0.5)]),
    "fr-story": ("fr", "tom", [
        ("Le train est parti avec une heure de retard,", 0.4), ("et tout le monde attendait sur le quai dans le froid.", 0.7),
        ("Une vieille dame a sorti un thermos de son sac et a proposé du café à ses voisins.", 0.7),
        ("Petit à petit,", 0.4), ("les gens ont commencé à parler entre eux,", 0.4),
        ("à raconter où ils allaient et pourquoi.", 0.8),
        ("Quand le train est enfin arrivé, personne n'était plus vraiment pressé de monter.", 0.5)]),
    "en-work": ("en", "en-us", [
        ("Hello everyone.", 0.8), ("Here is what we decided this morning.", 0.9), ("The new version goes out on Monday,", 1.0),
        ("but only if the tests pass on both machines.", 0.8), ("Until then,", 0.9), ("please do not change the settings,", 0.6),
        ("even if something looks wrong.", 1.0), ("Write it down and send it to me instead.", 0.8),
        ("I will look at every message before the end of the week.", 0.5)]),
}
ROOMS = {"quiet": (1.0, None), "noisy": (0.5, 15), "far": (0.03, 25)}  # gain, dB of the voice over the noise


def ask(url, body=None, mime="application/json", method=None):
    request = urllib.request.Request(url, data=body, headers={"Content-Type": mime}, method=method)
    with urllib.request.urlopen(request, timeout=300) as answer:
        return answer.read()


def spoken(gateway, language, voice, text):
    body = {"model": "tts", "input": text, "voice": voice, "lang": language, "response_format": "wav"}
    with wave.open(io.BytesIO(ask(gateway + "/v1/audio/speech", json.dumps(body).encode()))) as file:
        sound = np.frombuffer(file.readframes(file.getnframes()), "<i2").astype(np.float32) / 32768
        sound = soxr.resample(sound, file.getframerate(), RATE)
    loud = np.flatnonzero(np.abs(sound) > 0.01)  # the voice's own silences would add to ours
    return sound[loud[0]:loud[-1] + 1]


def recording(gateway, folder, name):
    """The recording in a quiet room, kept in the folder: made once."""
    path = folder / f"{name}.npy"
    if not path.is_file():
        language, voice, said = SPOKEN[name]
        pieces = [np.zeros(int(0.6 * RATE), np.float32)]
        for text, pause in said:
            pieces += [spoken(gateway, language, voice, text), np.zeros(int(pause * RATE), np.float32)]
        np.save(path, np.concatenate(pieces))
    return np.load(path)


def heard_in(sound, room):
    """The same recording from another room: quieter, over a noise that is louder in the low sounds."""
    gain, ratio = ROOMS[room]
    sound = sound * gain
    if ratio is not None:
        noise = np.cumsum(np.random.default_rng(1).standard_normal(len(sound)))
        noise = noise - np.convolve(noise, np.ones(400) / 400, "same") + np.random.default_rng(2).standard_normal(len(sound))
        voice = np.sqrt(np.mean(sound[np.abs(sound) > 0.02 * gain] ** 2))
        sound = sound + noise * voice / np.sqrt(np.mean(noise ** 2)) / 10 ** (ratio / 20)
    return (np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes()


def distance(said, heard):
    """Words to change, add or remove to go from one to the other."""
    row = list(range(len(heard) + 1))
    for i, word in enumerate(said, 1):
        before, row[0] = row[0], i
        for j, other in enumerate(heard, 1):
            before, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, before + (word != other))
    return row[-1]


def words(text):
    return re.findall(r"\w+", text.lower())


def written(text):
    return re.sub(r"\s+([?!:;])", r"\1", text.replace("’", "'")).split()


def transcriber(gateway, language):
    def hear(sound):
        edge = "moawee-quality"
        body = b"".join(f'--{edge}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n'.encode() + value + b"\r\n"
                        for name, value in (("language", language.encode()), ("file", sound))) + f"--{edge}--\r\n".encode()
        return json.loads(ask(gateway + "/v1/audio/transcriptions", body, f"multipart/form-data; boundary={edge}"))["text"]
    return hear


def in_pieces(pcm, hear, options):
    pace, options = options.get("pace"), {name: value for name, value in options.items() if name != "pace"}
    cutter, text, lengths = live.Cutter(RATE, **options), "", []
    if pace:
        cutter.hurry(pace)
    passages = [p for at in range(0, len(pcm), 6400) for p in cutter.feed(pcm[at:at + 6400])]
    passages += [p for p in (cutter.flush(),) if p]
    for passage in passages:
        part = live.tidy(hear(passage.wav(RATE)))
        text += live.glue(text, part) if part else ""
        lengths.append(round(passage.end - passage.start, 1))
    return text, lengths


def while_speaking(gateway, pcm, language):
    """The same through a session, at the speed of speech: (text, seconds from the last sound to the text,
    seconds to the first preview, number of previews, the delay of each final passage)."""
    base = gateway + "/moawee/v1/transcriptions"
    ident = json.loads(ask(base, json.dumps({"language": language}).encode()))["id"]
    started, seen = time.monotonic(), []

    def read():
        with urllib.request.urlopen(f"{base}/{ident}/events", timeout=300) as stream:
            for line in stream:
                if line.startswith(b"data: "):
                    seen.append((time.monotonic() - started, json.loads(line[6:])))
    reader = threading.Thread(target=read)
    reader.start()
    for at in range(0, len(pcm), 6400):  # 0.2 s
        time.sleep(max(0, started + (at + 6400) / 2 / RATE - time.monotonic()))
        ask(f"{base}/{ident}/audio?at={at}", pcm[at:at + 6400], "application/octet-stream")
    ended = time.monotonic()
    text = json.loads(ask(f"{base}/{ident}/close", b""))["text"]
    waited = time.monotonic() - ended
    reader.join()
    previews = [when for when, event in seen if event["type"].endswith("partial")]
    delays = [round(when - event["end"], 1) for when, event in seen if event["type"].endswith("delta")]
    return text, round(waited, 2), round(previews[0], 1) if previews else None, len(previews), delays


def in_two_seconds(pcm, hear):
    """Pieces of two seconds cut anywhere, at the speed of speech: what a client without sessions does.
    Seconds from the last sound to the text."""
    started = time.monotonic()
    for at in range(0, len(pcm), 4 * RATE):
        piece = pcm[at:at + 4 * RATE]
        time.sleep(max(0, started + (at + len(piece)) / 2 / RATE - time.monotonic()))
        hear(live.Passage(0, piece, 0, 0, 0).wav(RATE))
    return round(time.monotonic() - started - len(pcm) / 2 / RATE, 2)


def health():
    """What the machine says of itself, and whether to go on."""
    try:
        free = next(int(line.split()[1]) // 1024 for line in open("/proc/meminfo") if line.startswith("MemAvailable"))
        zones = [int(path.read_text()) / 1000 for path in Path("/sys/class/thermal").glob("thermal_zone*/temp")]
    except (OSError, ValueError, StopIteration):
        return "", True
    hot = max(zones, default=0)
    return f"[{free} MB free, {hot:.0f} C]", free >= 500 and hot <= 75


def delays(gateway, rest, only=""):
    for name in (name for name in ("fr-letter", "fr-story", "en-work") if name.startswith(only)):
        language, voice, said = SPOKEN[name]
        sentences = [spoken(gateway, language, voice, text) for text, _ in said]
        for pause in (0.9, 0.0):  # without a pause, only the breath of each sentence is left
            whole = np.concatenate([part for sound in sentences for part in (sound, np.zeros(int(pause * RATE)))])
            whole = np.concatenate([whole] * 3)
            for seconds in (5, 15, 30):
                pcm, state = heard_in(whole[:seconds * RATE], "quiet"), health()
                if not state[1]:
                    raise SystemExit(f"stopped to spare the machine {state[0]}")
                live_delay = while_speaking(gateway, pcm, language)[1]
                pieces = in_two_seconds(pcm, transcriber(gateway, language))
                print(f"{name:10} {seconds:3} s {'pauses' if pause else 'no pause':9} session {live_delay:5.2f} s   "
                      f"two-second pieces {pieces:5.2f} s   {health()[0]}", flush=True)
                time.sleep(rest)


def main():
    options = argparse.ArgumentParser()
    options.add_argument("--gateway", default="http://127.0.0.1:8884")
    options.add_argument("--folder", type=Path, default=Path("/tmp/moawee-live"))
    options.add_argument("--only", default="", help="recordings whose name starts so")
    options.add_argument("--rooms", default=",".join(ROOMS))
    options.add_argument("--live", action="store_true")
    options.add_argument("--texts", action="store_true", help="show what was heard")
    for name in ("pause", "least", "long_pause", "longest", "pace"):
        options.add_argument("--" + name, type=float)
    options.add_argument("--delays", action="store_true")
    options.add_argument("--rest", type=float, default=5)
    given = options.parse_args()
    if given.delays:
        return delays(given.gateway, given.rest, given.only)
    cuts = {name: getattr(given, name) for name in ("pause", "least", "long_pause", "longest", "pace") if getattr(given, name)}
    given.folder.mkdir(parents=True, exist_ok=True)
    total = np.zeros(6, int)
    for name, (language, _, said) in SPOKEN.items():
        if not name.startswith(given.only):
            continue
        truth, clean = " ".join(text for text, _ in said), recording(given.gateway, given.folder, name)
        for room in given.rooms.split(","):
            pcm, hear = heard_in(clean, room), transcriber(given.gateway, language)
            kept = given.folder / f"{name}-{room}.txt"  # the whole recording does not change with the settings
            if not kept.is_file():
                with io.BytesIO() as file:
                    with wave.open(file, "wb") as out:
                        out.setparams((1, 2, RATE, 0, "NONE", ""))
                        out.writeframes(pcm)
                    kept.write_text(hear(file.getvalue()), encoding="utf-8")
            whole = kept.read_text(encoding="utf-8")
            if given.live:
                text, *more = while_speaking(given.gateway, pcm, language)
            else:
                text, more = in_pieces(pcm, hear, cuts)
            counts = [len(words(truth)), distance(words(truth), words(whole)), distance(words(truth), words(text)),
                      len(written(truth)), distance(written(truth), written(whole)), distance(written(truth), written(text))]
            total += counts
            print(f"{name:10} {room:6} words: whole {counts[1]}, live {counts[2]} of {counts[0]}   "
                  f"written: whole {counts[4]}, live {counts[5]} of {counts[3]}   {more} {health()[0]}", flush=True)
            time.sleep(given.rest)
            if not health()[1]:
                raise SystemExit(f"stopped to spare the machine {health()[0]}")
            if given.texts:
                print("  whole:", whole, "\n  live: ", text, flush=True)
    print(f"total             words: whole {total[1]}, live {total[2]} of {total[0]}   written: whole {total[4]}, live {total[5]} of {total[3]}")


if __name__ == "__main__":
    main()
