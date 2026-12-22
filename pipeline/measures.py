"""What this machine really takes to do things: how long each model takes to load, how fast its disk
reads, and the settings the benchmark kept (benchmark.py). Measured here, never copied from another
machine: a phone's disk reads eight times faster than a board's memory card.

One file, ~/.config/moawee/measures.json (MOAWEE_MEASURES), written by the gateway alone:
  {"storage": {"read_mb_s": 68, "date": "..."},
   "models": {"lfm3-1.7b": {"loads": [15.2, 9.8], "threads": {...}, "write_tps": 8.6, ...}}}
"""
import json
import os
import statistics
import threading
import time
from pathlib import Path

KEPT = 5              # last loading times kept for each model
SAMPLE = 192 * 2**20  # bytes read to know the speed of the disk: 3 s on a memory card


class Measures:
    def __init__(self, path):
        self.path, self.lock = Path(path), threading.Lock()
        try:
            kept = json.loads(self.path.read_text(encoding="utf-8"))
            self.storage, self.models = dict(kept.get("storage") or {}), {
                str(name): dict(model) for name, model in (kept.get("models") or {}).items()}
        except FileNotFoundError:
            self.storage, self.models = {}, {}
        except (OSError, ValueError, TypeError, AttributeError) as error:
            print(f"measures {self.path} not read ({type(error).__name__}: {error}): measured again", flush=True)
            self.storage, self.models = {}, {}

    def save(self):
        """A measure that cannot be kept is lost, no more: it will be taken again."""
        temporary = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_text(json.dumps({"storage": self.storage, "models": self.models}, indent=1) + "\n", encoding="utf-8")
            os.replace(temporary, self.path)
        except OSError as error:
            print(f"measures {self.path} cannot be written ({error})", flush=True)

    def loaded(self, name, seconds):
        """A model has just been loaded, in this time."""
        with self.lock:
            model = self.models.setdefault(name, {})
            model["loads"] = [*model.get("loads", []), round(seconds, 1)][-KEPT:]
            self.save()

    def keep(self, name, **found):
        """What the benchmark found."""
        with self.lock:
            self.models.setdefault(name, {}).update(found)
            self.save()

    def load_s(self, name, size=0):
        """Seconds this machine takes to load a model: as it did the last times, or the least that reading
        `size` bytes can take; None when neither is known."""
        loads = self.models.get(name, {}).get("loads")
        if loads:
            return round(statistics.median(loads), 1)
        speed = self.storage.get("read_mb_s")
        return round(size / 1e6 / speed, 1) if speed and size else None

    def of(self, name):
        """What /v1/models says of a model under « measured »; {} when nothing was measured."""
        model = self.models.get(name, {})
        found = {key: value for key, value in model.items() if key not in ("loads", "tried")}
        return dict({"load_s": self.load_s(name)} if model.get("loads") else {}, **found)

    def read_storage(self, files):
        """Measures the disk on the largest of these files, once: its cached pages are dropped first, or
        the memory would be measured instead. Only where the system lets a program do that (Linux)."""
        if self.storage or not hasattr(os, "posix_fadvise"):
            return
        files = sorted((path.stat().st_size, path) for path in files if path.is_file())
        if not files or files[-1][0] < SAMPLE // 4:
            return
        size, path = files[-1]
        with open(path, "rb", buffering=0) as file:
            os.posix_fadvise(file.fileno(), 0, size, os.POSIX_FADV_DONTNEED)
            os.posix_fadvise(file.fileno(), 0, size, os.POSIX_FADV_SEQUENTIAL)
            read, start = 0, time.monotonic()
            while read < SAMPLE:
                piece = file.read(4 * 2**20)
                if not piece:
                    break
                read += len(piece)
            spent = time.monotonic() - start
        with self.lock:
            self.storage = {"read_mb_s": round(read / 1e6 / max(spent, 1e-3)), "date": time.strftime("%Y-%m-%d")}
            self.save()
