"""Starts and stops the engines where there is no systemd to do it: a phone under Termux, Windows, a
machine without services. The gateway calls run() where it would have called systemctl.

One child process per channel. Nothing is restarted behind the gateway's back: an engine that dies is
loaded again by the next request, or by the watch of the warm channels. The engines stop with the
gateway. If it was killed and could not stop them, they go when it starts again (Linux), or at once
(Windows, where a job object ties them to it).

What an engine is started with comes from the catalogue, and from what this machine says of itself in
~/.config/moawee/machine.json (MOAWEE_MACHINE), every field optional:
  {"llama_server": "path",                         where llama.cpp's server is
   "python": {"stt": "path", "tts": "path"},       the Python that has the packages of that engine
   "threads": {"<model>": {"write": 2, "read": 8}},
   "cores": {"<model>": [6, 7]}}                   run it on these cores only (Linux)
Without figures for a model, the machine's fast cores write and all its cores read. The figures
measured on known boards are in catalogue/machines/.
"""
import json
import math
import os
import platform
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

WINDOWS = os.name == "nt"
PATIENCE = 10  # seconds an engine has to stop by itself


class EngineError(OSError):
    """An engine that cannot be started, in one sentence."""


# ---------------------------------------------------------------- the machine

def available_cores():
    """The cores this process may use, by number. A phone does not give all of them."""
    try:
        return sorted(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return list(range(os.cpu_count() or 1))


def writing_threads(cores=None, frequency=None):
    """Writing an answer is held back by the memory, not by the processor: threads beyond the fast
    cores slow it down. The fast cores where they are of several kinds; on x86, half of them, since
    they go by two on the same unit."""
    cores = available_cores() if cores is None else cores
    try:
        speeds = [(frequency or read_frequency)(core) for core in cores]
        if len(set(speeds)) > 1:
            return max(1, speeds.count(max(speeds)))
    except (OSError, ValueError):
        pass
    x86 = platform.machine().lower() in ("amd64", "x86_64", "i686")
    return max(1, len(cores) // 2 if x86 else len(cores))


def read_frequency(core):
    return int(Path(f"/sys/devices/system/cpu/cpu{core}/cpufreq/cpuinfo_max_freq").read_text())


def read_machine(path):
    """What the machine says of itself; {} without a file. A file that cannot be read is said, not fatal."""
    try:
        said = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(said, dict):
            return said
        problem = "not a JSON object"
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as error:
        problem = error
    print(f"machine file {path} not read ({problem})", flush=True)
    return {}


def pin_limit_mb():
    """MB one program may keep out of swap on this machine: None where this is not known (only Linux says
    it), infinity without a limit."""
    try:
        import resource
        status = Path("/proc/self/status").read_text()
        rights = next(int(line.split()[1], 16) for line in status.splitlines() if line.startswith("CapEff"))
        limit = resource.getrlimit(resource.RLIMIT_MEMLOCK)[0]
    except (ImportError, AttributeError, OSError, ValueError, StopIteration):
        return None
    return math.inf if rights >> 14 & 1 or limit == resource.RLIM_INFINITY else limit // 1048576  # 14: CAP_IPC_LOCK


# ---------------------------------------------------------------- the commands

def executable(said, *places):
    """The first that exists: what the machine file says, then the usual places."""
    if said:
        if not Path(said).is_file():
            raise EngineError(f"{said}, given by the machine file, is not there")
        return str(said)
    return next((str(place) for place in places if place and Path(place).is_file()), None)


def python_of(said, home, folder):
    venv = home / folder / "venv"
    return executable(said, venv / "bin" / "python", venv / "Scripts" / "python.exe") or sys.executable


def command(name, model, home, files, port, machine, code, voice="", pin=False):
    """(arguments, environment, cores) that start a model of the catalogue.
    `files`: the folder of its files. `code`: the folder that holds transcription/ and voix/.
    `pin`: the engine keeps its memory out of swap."""
    engine, settings = model["engine"], model.get("settings", {})
    cores, given = (machine.get("cores") or {}).get(name), (machine.get("threads") or {}).get(name) or {}
    allowed = cores or available_cores()
    pinned = {"MOAWEE_PIN": "1"} if pin else {}
    if engine == "llama.cpp":
        exe = ".exe" if WINDOWS else ""
        server = executable(machine.get("llama_server"), home / "llama.cpp" / "build" / "bin" / f"llama-server{exe}",
                            shutil.which("llama-server"))
        if not server:
            raise EngineError("llama-server was not found: give its place in the machine file, « llama_server »")
        chat = "llm" in model["channels"]
        mode = settings.get("load_mode", "none")
        if pin:
            mode = "mmap+mlock" if "mmap" in mode else "mlock"
        return ([server, "-m", str(files / model["files"][0]), "--alias", "discussion" if chat else name,
                 "--host", "127.0.0.1", "--port", str(port), "-c", str(settings.get("context", 4096)), "--parallel", "1",
                 "-t", str(given.get("write") or writing_threads(allowed)), "-tb", str(given.get("read") or len(allowed)),
                 "--poll", "0", "--jinja", "--cache-ram", "0", "--load-mode", mode,
                 # Fitting the model to a graphics card loads it twice: a small ARM board has none
                 # (PLaMo ready in 3.6 s instead of 5.7 on a Galaxy A70).
                 *(["-fit", "off"] if platform.machine().lower() in ("aarch64", "armv8l") and platform.system() != "Darwin" else []),
                 *(["--reasoning", "off"] if chat else []), *settings.get("args", [])], {}, cores)
    pythons = machine.get("python") or {}
    if engine == "transcribe.cpp":
        env = {"TRANSCRIBE_MODEL": model["files"][0], "TRANSCRIBE_MODELS": str(files), "TRANSCRIBE_PORT": str(port), **pinned}
        if given.get("read"):
            env["TRANSCRIBE_THREADS"] = str(given["read"])
        return [python_of(pythons.get("stt"), home, "transcription"), str(code / "transcription" / "server.py")], env, cores
    if engine in ("piper", "kokoro"):
        env = {"VOIX": voice or next(iter(model["voices"])), "VOIX_PORT": str(port), "MOAWEE_HOME": str(home), **pinned}
        if given.get("read"):
            env["VOIX_THREADS"] = str(given["read"])
        return [python_of(pythons.get("tts"), home, engine), str(code / "voix" / "server.py")], env, cores
    raise EngineError(f"nothing here starts the engine « {engine} »")


# ---------------------------------------------------------------- the processes

class Job:
    """Windows: a process and all it starts, ended together, and with the gateway whatever happens to it.
    A venv's python.exe only starts the real one: ending it alone would leave the engine running."""

    def __init__(self, process):
        import ctypes
        from ctypes import wintypes
        self.api = ctypes.WinDLL("kernel32", use_last_error=True)
        self.api.CreateJobObjectW.restype = wintypes.HANDLE
        self.api.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.api.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.api.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.api.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self.api.CloseHandle.argtypes = [wintypes.HANDLE]

        class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD), ("sets", ctypes.c_size_t * 2),
                        ("count", wintypes.DWORD), ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2),
                        ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]

        limits = Limits(flags=0x2000)  # KILL_ON_JOB_CLOSE: the system closes it with the gateway
        self.handle = self.api.CreateJobObjectW(None, None)
        if not (self.handle and self.api.SetInformationJobObject(self.handle, 9, ctypes.byref(limits), ctypes.sizeof(limits))
                and self.api.AssignProcessToJobObject(self.handle, int(process._handle))):
            problem = ctypes.WinError(ctypes.get_last_error())
            process.kill()
            raise problem

    def memory(self):
        """Bytes in memory for all the processes of the job."""
        import ctypes
        from ctypes import wintypes

        class List(ctypes.Structure):  # JOBOBJECT_BASIC_PROCESS_ID_LIST
            _fields_ = [("assigned", wintypes.DWORD), ("listed", wintypes.DWORD), ("ids", ctypes.c_size_t * 64)]

        class Counters(ctypes.Structure):  # PROCESS_MEMORY_COUNTERS
            _fields_ = [("size", wintypes.DWORD), ("faults", wintypes.DWORD), ("peak", ctypes.c_size_t),
                        ("working", ctypes.c_size_t), ("others", ctypes.c_size_t * 6)]

        self.api.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                       ctypes.c_void_p]
        self.api.OpenProcess.restype = wintypes.HANDLE
        self.api.K32GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        found, total = List(), 0
        if not self.api.QueryInformationJobObject(self.handle, 3, ctypes.byref(found), ctypes.sizeof(found), None):
            return 0
        for pid in found.ids[:found.listed]:
            process = self.api.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
            if process:
                counters = Counters(size=ctypes.sizeof(Counters))
                if self.api.K32GetProcessMemoryInfo(process, ctypes.byref(counters), counters.size):
                    total += counters.working
                self.api.CloseHandle(process)
        return total

    def end(self):
        self.api.TerminateJobObject(self.handle, 1)
        self.api.CloseHandle(self.handle)


class Launcher:
    """run("start" | "stop" | "restart", unit), as systemctl would. `what(unit)` gives its command.
    What may run together is the gateway's business."""

    def __init__(self, what, folder):
        self.what, self.folder = what, Path(folder)
        self.running = {}       # unit -> (process, its job on Windows)
        self.lock = threading.RLock()
        self.mark = "MOAWEE_ENGINE=" + secrets.token_hex(8)  # tells our engines from any other process

    def run(self, action, unit):
        with self.lock:
            if action in ("stop", "restart"):
                self.stop(unit)
            if action in ("start", "restart"):
                self.start(unit)

    def alive(self, unit):
        return unit in self.running and self.running[unit][0].poll() is None

    def start(self, unit):
        if self.alive(unit):
            return
        self.running.pop(unit, None)
        arguments, env, cores = self.what(unit)
        name, _, value = self.mark.partition("=")
        options = {"creationflags": 0x08000000} if WINDOWS else {"start_new_session": True}  # no window; its own group
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(self.log(unit), "wb") as log:
            process = subprocess.Popen(arguments, env=dict(os.environ, PYTHONUNBUFFERED="1", **env, **{name: value}),
                                       cwd=str(self.folder), stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                                       **options)
        self.running[unit] = process, Job(process) if WINDOWS else None
        if cores and hasattr(os, "sched_setaffinity"):
            try:
                os.sched_setaffinity(process.pid, cores)
            except OSError as error:
                print(f"{unit}: cannot be kept on cores {cores} ({error})", flush=True)
        if not WINDOWS:
            try:  # when the memory runs out, the system ends an engine rather than anything else
                Path(f"/proc/{process.pid}/oom_score_adj").write_text("500")
            except OSError:
                pass
            self.remember()

    def stop(self, unit):
        process, job = self.running.pop(unit, (None, None))
        if not process:
            return
        if job:
            job.end()
        elif process.poll() is None:
            self.end(process.pid, lambda: process.poll() is None)
        try:
            process.wait(PATIENCE)
        except subprocess.TimeoutExpired:
            print(f"{unit}: does not stop", flush=True)
        if not WINDOWS:
            self.remember()

    @staticmethod
    def end(pid, alive):
        """Asks a process and those it started to stop, then makes them."""
        for sign in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(pid, sign)
            except (ProcessLookupError, PermissionError):
                return
            limit = time.monotonic() + PATIENCE
            while alive():
                if time.monotonic() > limit:
                    break
                time.sleep(0.05)
            else:
                return

    def failed(self, unit):
        """Why an engine that was started is gone, with its last words; None while it runs."""
        with self.lock:
            if unit not in self.running or self.alive(unit):
                return None
            code = self.running[unit][0].returncode
        try:
            lines = [line.strip() for line in self.log(unit).read_text(encoding="utf-8", errors="replace").splitlines()]
        except OSError:
            lines = []
        last = next((line for line in reversed(lines) if line), "it said nothing")
        said = f"it stopped with code {code}: {last[:300]} (see {self.log(unit)})"
        return said.replace(str(Path.home()), "~")  # clients read it: not the name of the machine's user

    def memory(self, unit):
        """MB an engine holds now, with what it started; None when it does not run or cannot be read."""
        with self.lock:  # stopped meanwhile, its job would be closed
            if not self.alive(unit):
                return None
            if WINDOWS:
                return self.running[unit][1].memory() // 1048576 or None
        return self.held(unit, lambda said: said.get("VmRSS", 0)) // 1024 or None

    def pinned(self, unit):
        """MB of it that cannot go to swap (Linux)."""
        if WINDOWS or not self.alive(unit):
            return 0
        # What is pinned counts whole areas, also the part no memory was given to yet.
        return self.held(unit, lambda said: min(said.get("VmLck", 0), said.get("VmRSS", 0))) // 1024

    def held(self, unit, count):
        """The kB that `count` finds in /proc/<pid>/status, for an engine and what it started."""
        with self.lock:
            if not self.alive(unit):
                return 0
            total, group = 0, self.running[unit][0].pid
        for folder in Path("/proc").glob("[0-9]*"):
            try:
                if os.getpgid(int(folder.name)) == group:
                    lines = (line.split() for line in (folder / "status").read_text().splitlines())
                    total += count({one[0][:-1]: int(one[1]) for one in lines if len(one) == 3 and one[2] == "kB"})
            except (OSError, ValueError):
                continue
        return total

    def log(self, unit):
        return self.folder / (unit.partition(".")[0] + ".log")

    def close(self):
        with self.lock:
            for unit in list(self.running):
                self.stop(unit)

    # --- engines a killed gateway left behind (Linux)

    def remember(self):
        kept = {unit: [process.pid, self.mark] for unit, (process, _) in self.running.items() if process.poll() is None}
        try:
            (self.folder / "running.json").write_text(json.dumps(kept), encoding="utf-8")
        except OSError as error:
            print(f"{self.folder / 'running.json'} cannot be written ({error})", flush=True)

    def sweep(self):
        """Ends the engines that a gateway which could not stop them left running. The number of a process
        may have been given to another since: only one that carries the mark is touched."""
        if WINDOWS:
            return
        try:
            left = json.loads((self.folder / "running.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        for unit, (pid, mark) in left.items():
            def ours():
                try:
                    return mark.encode() in Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
                except OSError:
                    return False
            if ours():
                print(f"{unit}: left running by the last gateway, stopped", flush=True)
                self.end(pid, ours)
        self.remember()
