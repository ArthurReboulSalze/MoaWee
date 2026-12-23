"""Speech to text while the user is still speaking (docs/spec-v2.md, "Speech to text while speaking").

`Cutter` cuts the audio at the speaker's pauses, `Session` has each passage transcribed as soon as it is
closed, and the one being spoken now and then for a preview, `Sessions` holds those that are open.
The model itself is behind one function, given a WAV file and answering its text: any model of the stt
channel will do, on this machine or another. Standard library only, Python 3.9.
"""
import array
import collections
import io
import json
import math
import re
import secrets
import sys
import threading
import time
import wave

from connections import Error

FRAME = 0.02            # seconds looked at together
PAUSE = 0.7             # seconds of silence that close a passage...
LEAST = 5.0             # ...of at least this many seconds: the model needs some words around to write well
LONG_PAUSE = 1.6        # a shorter passage waits for this much silence
LONGEST = 25.0          # nobody pauses: cut anyway, where it is quietest
BEFORE, AFTER = 0.4, 0.3  # seconds of silence kept around a passage
BREATH = 0.24           # a silence that may become a pause: worth a preview, which is the final text if it does

IDLE = 60               # seconds without audio that close a session, and that a closed one is kept
AHEAD = 15 * 60         # seconds of audio that may wait to be transcribed
OPEN = 8                # sessions at once
TRIES = 3
PATIENCE = 2.0          # seconds a preview may hold back a final text
WAIT = 1.0              # seconds of work a passage may leave for the end: what the user waits once silent.
#                         A slow machine cuts sooner for it, at a breath when no pause comes
SHORTEST = 3.0          # ...but never passages shorter than this, whatever the machine: they are badly written


def decibels(samples):
    """Level of some 16-bit samples, 0 at the loudest. -90 stands for nothing at all."""
    power = sum(map(int.__mul__, samples, samples)) / len(samples) if samples else 0
    return max(-90.0, 10 * math.log10(power / 2 ** 30)) if power else -90.0


class Passage:
    """A stretch of audio to transcribe: its samples, its place in seconds, and where its voice ends."""

    def __init__(self, number, pcm, start, end, voice_end):
        self.number, self.pcm, self.start, self.end, self.voice_end = number, pcm, start, end, voice_end

    def wav(self, rate):
        whole = io.BytesIO()
        with wave.open(whole, "wb") as file:
            file.setnchannels(1)
            file.setsampwidth(2)
            file.setframerate(rate)
            file.writeframes(self.pcm)
        return whole.getvalue()


class Cutter:
    """Cuts a stream of 16-bit samples at the pauses. What is voice is judged against the last seconds:
    the quietest moments are the room, the loudest the speaker, whatever the microphone."""

    def __init__(self, rate, pause=PAUSE, least=LEAST, long_pause=LONG_PAUSE, longest=LONGEST):
        self.rate, self.pause, self.least, self.long_pause, self.longest = rate, pause, least, long_pause, longest
        self.enough = longest                   # seconds of voice after which a breath will do: see `hurry`
        self.frame = 2 * int(rate * FRAME)      # bytes
        self.step = max(1, rate // 8000)        # the level needs no more than 8000 samples a second
        self.rest = b""                         # less than a frame
        self.recent = collections.deque(maxlen=int(15 / FRAME))
        self.threshold = -50.0
        self.seen = 0
        self.number = 0
        self.first = 0                          # the frame `sound` starts at
        self.restart(bytearray(), [])

    def hurry(self, pace):
        """Fits the passages to a machine that takes `pace` seconds for a second of audio."""
        self.enough = min(self.longest, max(SHORTEST, WAIT / pace))

    def restart(self, sound, levels):
        self.sound, self.levels = sound, levels
        self.voice, self.last, self.run = None, None, 0  # first and last frames with a voice, frames in a row

    def feed(self, pcm):
        """Adds samples; the passages they close."""
        closed, whole = [], self.rest + pcm
        end = len(whole) - len(whole) % self.frame
        for at in range(0, end, self.frame):
            passage = self.add(whole[at:at + self.frame])
            if passage:
                closed.append(passage)
        self.rest = whole[end:]
        return closed

    def add(self, frame):
        samples = array.array("h", frame)
        if sys.byteorder == "big":
            samples.byteswap()
        level = decibels(samples[::self.step])
        self.recent.append(level)
        self.seen += 1
        if self.seen % 10 == 0 or self.seen < 10:
            order = sorted(self.recent)
            room = max(order[len(order) // 10], -70.0)
            self.threshold = room + max(6.0, (order[len(order) * 95 // 100] - room) / 4)
        here = len(self.levels)
        self.sound += frame
        self.levels.append(level)
        self.run = self.run + 1 if level > self.threshold else 0
        if self.run >= 3:  # 60 ms: a click is not a voice
            self.voice = here - 2 if self.voice is None else self.voice
            self.last = here
        if self.voice is None:
            spare = here + 1 - round(BEFORE / FRAME)
            if spare > 0:  # silence so far: only its end is kept
                self.drop(spare)
            return None
        spoken, quiet = (self.last - self.voice) * FRAME, (here - self.last) * FRAME
        if quiet >= (BREATH if spoken >= self.enough else self.pause if spoken >= self.least else self.long_pause):
            return self.cut(self.last + 1 + round(AFTER / FRAME))
        if (here + 1) * FRAME >= min(self.longest, 2 * self.enough):
            return self.cut(self.quietest())
        return None

    def drop(self, frames):
        del self.sound[:frames * self.frame]
        del self.levels[:frames]
        self.first += frames

    def quietest(self):
        """Where to cut when nobody pauses: the quietest fifth of a second of the last third."""
        around = 5
        places = range(len(self.levels) * 2 // 3, len(self.levels) - around)
        return min(places, key=lambda i: sum(self.levels[i - around:i + around + 1]))

    def passage(self, end):
        return Passage(self.number, bytes(self.sound[:end * self.frame]), round(self.first * FRAME, 2),
                       round((self.first + end) * FRAME, 2), self.first + self.last)

    def cut(self, end):
        end = min(end, len(self.levels))
        passage = self.passage(end)
        rest, levels = self.sound[end * self.frame:], self.levels[end:]
        self.number += 1
        self.first += end
        self.restart(rest, levels)
        if passage.voice_end >= self.first:  # cut in the middle of a voice: the rest has one
            passage.voice_end = self.first - 1
            self.voice, self.last = 0, len(levels) - 1
        return passage

    def current(self):
        """(the passage being spoken, the seconds since its last voice), or None while nobody speaks."""
        if self.voice is None:
            return None
        return self.passage(len(self.levels)), (len(self.levels) - 1 - self.last) * FRAME

    def flush(self):
        """The last passage, when no more audio will come, or None."""
        if self.voice is None:
            return None
        self.sound += self.rest + b"\0" * (self.frame - len(self.rest))
        self.levels.append(self.levels[-1])
        self.rest = b""
        return self.cut(min(len(self.levels), self.last + 1 + round(AFTER / FRAME)))


def tidy(text):
    """What a model writes for a passage, without the dots it puts where the speaker breathed."""
    return re.sub(r"\s+", " ", re.sub(r"^\s*(\.{3}|…)\s*", "", text)).strip()


def glue(before, text):
    """The text of a passage as it follows what comes before: no space between two Chinese or Japanese ones."""
    tight = r"[\u3000-\u30ff\u3400-\u9fff\uff00-\uffef]"
    return text if not before or re.match(tight, text) and re.search(tight + "$", before) else " " + text


class Session:
    def __init__(self, hear, rate=16000, partials=True, gone=lambda session: None, idle=IDLE, paces=None, model=""):
        self.id = secrets.token_urlsafe(18)
        self.hear, self.rate, self.partials, self.gone, self.idle = hear, rate, partials, gone, idle
        self.changed = threading.Condition()
        self.cutter = Cutter(rate)
        self.received = 0           # bytes
        self.half = b""             # a sample cut in two by the client
        self.waiting = collections.deque()
        self.events, self.numbered = [], 0
        self.text, self.error = "", None
        self.closed = self.over = self.dropped = False
        self.touched = time.monotonic()
        self.preview = None         # (passage, its text): the last one computed
        self.breath = None          # the same, the last one that ended at a breath
        self.paces, self.model = {} if paces is None else paces, model
        self.pace = self.paces.get(model, 0.3)  # seconds of work for a second of audio, as last seen
        if model in self.paces:
            self.cutter.hurry(self.pace)
        threading.Thread(target=self.work, daemon=True).start()

    # --- what the client does

    def add(self, pcm, at=None):
        with self.changed:
            if self.closed:
                raise Error(409, "session_closed", "this session is closed: open another one")
            if at is not None:
                if at > self.received:
                    raise Error(409, "audio_gap", f"{self.received} bytes were received, and this piece starts at {at}")
                pcm = pcm[self.received - at:]
            late = sum(len(passage.pcm) for passage in self.waiting) / 2 / self.rate
            if late > AHEAD:
                raise Error(413, "audio_too_far_ahead", f"{round(late / 60)} minutes of audio are not transcribed yet")
            self.received += len(pcm)
            self.touched = time.monotonic()
            pcm = self.half + pcm
            even = len(pcm) - len(pcm) % 2
            self.half = pcm[even:]
            self.waiting.extend(self.cutter.feed(pcm[:even]))
            self.changed.notify_all()
            return self.received

    def close(self):
        """No more audio. What was heard is still transcribed: see `result`."""
        with self.changed:
            if not self.closed:
                self.closed = True
                last = self.cutter.flush()
                if last:
                    self.waiting.append(last)
                self.changed.notify_all()

    def result(self):
        """Waits for the end: the whole text, or the error that stopped it."""
        with self.changed:
            while not self.over:
                self.changed.wait()
            if self.dropped:
                raise Error(404, "session_not_found", "this session was dropped")
            if self.error:
                raise self.error
            return {"text": self.text, "duration_s": self.seconds()}

    def drop(self):
        with self.changed:
            self.closed = self.over = self.dropped = True
            self.waiting.clear()
            self.changed.notify_all()
        self.gone(self)

    def follow(self, after, wait):
        """The events after the one numbered `after`: ([(number, event)], is that the end)."""
        with self.changed:
            self.changed.wait_for(lambda: self.over or self.events and self.events[-1][0] > after, wait)
            return [event for event in self.events if event[0] > after], self.over

    def seconds(self):
        return round(self.received / 2 / self.rate, 2)

    # --- the work, in the session's own thread

    def tell(self, kind, **data):
        """Under `changed`. A preview is forgotten once something replaces it."""
        self.events = [event for event in self.events if event[1]["type"] != "transcript.text.partial"]
        self.numbered += 1
        self.events.append((self.numbered, dict(data, type=kind)))
        self.changed.notify_all()

    def work(self):
        try:
            while self.step():
                pass
        except Error as error:
            self.fail(error)
        except Exception as error:  # nothing unexpected may leave a client waiting
            print(f"live: {type(error).__name__}: {error}", flush=True)
            self.fail(Error(500, "internal_error", "internal error"))
        time.sleep(self.idle)  # kept a while for a client that comes back
        self.gone(self)

    def fail(self, error):
        with self.changed:
            self.closed = self.over = True
            self.error = error
            self.waiting.clear()
            self.tell("error", error=error.body())

    def step(self):
        """One passage, one preview, or a wait. False when it is over."""
        with self.changed:
            if self.over:
                return False
            if self.waiting:
                passage, final = self.waiting[0], True
            elif self.closed:
                self.over = True
                self.tell("transcript.text.done", text=self.text, duration_s=self.seconds())
                return False
            else:
                (passage, quiet), final = self.worth_a_preview() or (None, 0), False
                if not passage:
                    left = self.touched + self.idle - time.monotonic()
                    if left > 0:
                        self.changed.wait(left)
                        return True
        if not passage:
            self.close()
            return True
        if final:
            passage = self.shorter(passage)
        known = self.preview and self.preview[0]
        if final and known and (known.number, known.voice_end) == (passage.number, passage.voice_end):
            text = self.preview[1]  # nothing was said since: the preview heard it all
        else:
            text = self.transcribe(passage, final)
        with self.changed:
            if self.over:
                return False
            if final:
                if self.waiting[0] is passage:
                    self.waiting.popleft()
                if text:
                    piece = glue(self.text, text)
                    self.text += piece
                    self.tell("transcript.text.delta", delta=piece, start=passage.start, end=passage.end)
            elif text is not None:
                changed = text and (not self.preview or self.preview[1] != text)
                self.preview = passage, text
                if quiet >= BREATH:
                    self.breath = self.preview
                if changed and self.cutter.number == passage.number:  # else its final text comes next
                    self.tell("transcript.text.partial", text=text)
        return True

    def shorter(self, passage):
        """The user has stopped and waits: when the last passage would take too long, what was heard up to its
        last breath is kept as it is, and only the rest is left to transcribe."""
        known, text = self.breath or (None, "")
        if not (text and self.closed and known.number == passage.number and known.voice_end < passage.voice_end
                and (passage.end - passage.start) * self.pace > WAIT):
            return passage
        rest = Passage(passage.number, passage.pcm[len(known.pcm):], known.end, passage.end, passage.voice_end)
        with self.changed:
            if not self.waiting:  # dropped meanwhile
                return passage
            self.waiting[0] = rest
            piece = glue(self.text, text)
            self.text += piece
            self.breath = None
            self.tell("transcript.text.delta", delta=piece, start=known.start, end=known.end)
        return rest

    def worth_a_preview(self):
        """(the passage being spoken, the seconds since its last voice), if it is time to look at it again."""
        now = self.partials and self.cutter.current()
        if not now:
            return None
        passage, quiet = now
        known = self.preview[0] if self.preview and self.preview[0].number == passage.number else None
        if known and known.voice_end == passage.voice_end:
            return None
        cost = (passage.end - passage.start) * self.pace
        new = (passage.voice_end - known.voice_end) * FRAME if known else passage.end - passage.start
        # A breath may be the pause: then this is the final text, ready ahead of time.
        # In the middle of a sentence it can only be a preview: a cheap one, as the end may come while it runs.
        if quiet >= BREATH and cost <= PATIENCE or cost <= PATIENCE / 3 and new >= max(1.0, 1.5 * cost):
            return passage, quiet
        return None

    def transcribe(self, passage, final):
        """The text of a passage. A preview that fails is only missing (None); a final one is tried again."""
        sound = passage.wav(self.rate)
        for left in reversed(range(TRIES if final else 1)):
            started = time.perf_counter()
            try:
                text = tidy(self.hear(sound))
                self.pace = max(0.001, (time.perf_counter() - started) / max(1.0, passage.end - passage.start))
                self.paces[self.model] = self.pace
                with self.changed:
                    self.cutter.hurry(self.pace)
                return text
            except Error as error:
                if not final:
                    self.partials = False  # the final text will say what is wrong, if it lasts
                    return None
                if not left or error.http < 500:
                    raise
                print(f"live: {error.code}: tried again", flush=True)
                time.sleep(1)


class Sessions:
    """The open sessions, and their routes. `hear(model, language, clean)` gives the function that transcribes."""

    def __init__(self, hear):
        self.hear, self.open, self.lock = hear, {}, threading.Lock()
        self.paces = {}  # model asked for -> its pace, for the next session to start with

    def forget(self, session):
        with self.lock:
            self.open.pop(session.id, None)

    def create(self, data):
        rate, partials, clean = data.get("rate", 16000), data.get("partials", True), data.get("clean", False)
        model, language = ("" if data.get(key) is None else data[key] for key in ("model", "language"))
        if (type(rate) is not int or not 8000 <= rate <= 48000 or type(partials) is not bool or type(clean) is not bool
                or not isinstance(model, str) or not isinstance(language, str)):
            raise Error(400, "invalid_body", "expected: « rate » from 8000 to 48000, « partials » and « clean » true or "
                                             "false, « model » and « language » as text, all of them optional")
        hear = self.hear(model, language, clean)
        with self.lock:
            if sum(not session.over for session in self.open.values()) >= OPEN:
                raise Error(429, "too_many_sessions", f"{OPEN} sessions are open already: close one")
            session = Session(hear, rate, partials, self.forget, paces=self.paces, model=model)
            self.open[session.id] = session
        return {"id": session.id, "rate": rate, "expires_in_s": session.idle}

    def find(self, ident):
        session = self.open.get(ident)
        if not session:
            raise Error(404, "session_not_found", "no such session: it was closed, or got no audio for a while")
        return session


def event(number, data):
    return f"id: {number}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n".encode()
