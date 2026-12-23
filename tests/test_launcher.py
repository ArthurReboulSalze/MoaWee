"""The launcher, with real processes: small Python programs play the engines."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

DEPOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEPOT / "pipeline"))
import launcher  # noqa: E402

CATALOGUE = json.loads((DEPOT / "catalogue" / "models.json").read_text(encoding="utf-8"))["models"]
# Says on which port it answers, and shows what it was given.
ENGINE = """
import http.server, json, os, sys
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({"pid": os.getpid(), "seen": os.environ.get("SEEN")}).encode())
    def log_message(self, *a): pass
s = http.server.HTTPServer(("127.0.0.1", 0), H)
print("ready", s.server_address[1], flush=True)
s.serve_forever()
"""


def until(true, seconds=10):
    limit = time.monotonic() + seconds
    while not true():
        if time.monotonic() > limit:
            raise AssertionError("never happened")
        time.sleep(0.05)


class Processes(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True) if sys.version_info >= (3, 10) else tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "engines"
        self.what = {unit: ([sys.executable, "-c", ENGINE], {"SEEN": unit}, None) for unit in ("voix.service",)}
        self.launcher = launcher.Launcher(lambda unit: self.what[unit], self.folder)
        self.addCleanup(self.launcher.close)

    def ask(self, unit):
        def words():
            return self.launcher.log(unit).read_text().split()
        until(lambda: len(words()) > 1)
        with urllib.request.urlopen(f"http://127.0.0.1:{words()[1]}", timeout=5) as answer:
            return json.loads(answer.read())

    def gone(self, port):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}", timeout=0.5).close()
            return False
        except OSError:
            return True

    def test_start_stop_restart(self):
        self.launcher.run("start", "voix.service")
        first = self.ask("voix.service")
        self.assertEqual(first["seen"], "voix.service")
        self.launcher.run("start", "voix.service")  # already there: nothing happens
        self.assertEqual(self.ask("voix.service")["pid"], first["pid"])
        self.launcher.run("restart", "voix.service")
        self.assertNotEqual(self.ask("voix.service")["pid"], first["pid"])
        port = self.launcher.log("voix.service").read_text().split()[1]
        self.launcher.run("stop", "voix.service")
        until(lambda: self.gone(port))
        self.assertIsNone(self.launcher.failed("voix.service"))  # asked to stop: not a failure
        self.launcher.run("stop", "voix.service")  # nothing to stop: nothing happens

    def test_an_engine_that_dies_says_why(self):
        self.what["voix.service"] = [sys.executable, "-c", "print('loading'); raise SystemExit('no such voice')"], {}, None
        self.launcher.run("start", "voix.service")
        until(lambda: self.launcher.failed("voix.service"))
        self.assertRegex(self.launcher.failed("voix.service"), r"it stopped with code 1: no such voice \(see .*voix\.log\)")
        self.what["voix.service"] = [sys.executable, "-c", f"raise SystemExit({str(Path.home() / 'x.onnx')!r})"], {}, None
        self.launcher.run("restart", "voix.service")
        until(lambda: self.launcher.failed("voix.service"))
        self.assertNotIn(str(Path.home()), self.launcher.failed("voix.service"))
        self.what["voix.service"] = [str(self.folder / "missing")], {}, None
        with self.assertRaises(OSError):
            self.launcher.run("restart", "voix.service")

    def test_everything_an_engine_starts_ends_with_it(self):
        """As a venv's python.exe on Windows, or a start script: the engine is a child of what was started."""
        self.what["voix.service"] = [sys.executable, "-c", "import subprocess, sys; subprocess.run([sys.executable, '-c', sys.argv[1]])",
                                     ENGINE], {}, None
        self.launcher.run("start", "voix.service")
        self.ask("voix.service")
        port = self.launcher.log("voix.service").read_text().split()[1]
        if launcher.WINDOWS or Path("/proc/self/status").exists():  # two interpreters, more than 5 MB each
            self.assertGreater(self.launcher.memory("voix.service"), 10)
        self.launcher.run("stop", "voix.service")
        self.assertIsNone(self.launcher.memory("voix.service"))
        until(lambda: self.gone(port))

    @unittest.skipUnless(Path("/proc/self/status").exists(), "Linux says what is pinned")
    def test_what_an_engine_pins_is_seen(self):
        pin = "import ctypes; assert ctypes.CDLL(None).mlockall(1 | 4) == 0\n"  # as the speech engines do
        for unit, before in (("voix.service", ""), ("plamo.service", pin)):
            self.what[unit] = [sys.executable, "-c", before + ENGINE], {}, None
            self.launcher.run("start", unit)
            self.ask(unit)
        self.assertEqual(self.launcher.pinned("voix.service"), 0)
        self.assertGreater(self.launcher.pinned("plamo.service"), 3)
        self.assertLessEqual(self.launcher.pinned("plamo.service"), self.launcher.memory("plamo.service"))
        self.assertGreater(launcher.pin_limit_mb(), 0)
        self.launcher.run("stop", "plamo.service")
        self.assertEqual(self.launcher.pinned("plamo.service"), 0)

    def test_a_killed_gateway_leaves_no_engine(self):
        """At once on Windows, when the gateway starts again elsewhere."""
        parent = subprocess.Popen([sys.executable, "-c", f"""
import sys, time; sys.path.insert(0, {str(DEPOT / 'pipeline')!r}); import launcher
l = launcher.Launcher(lambda unit: ([sys.executable, "-c", {ENGINE!r}], {{}}, None), {str(self.folder)!r})
l.run("start", "voix.service"); print("ok", flush=True); time.sleep(60)"""], stdout=subprocess.PIPE)
        self.assertEqual(parent.stdout.readline().strip(), b"ok")
        self.ask("voix.service")
        port = self.launcher.log("voix.service").read_text().split()[1]
        parent.kill()
        parent.wait()
        parent.stdout.close()
        if not launcher.WINDOWS:
            self.assertFalse(self.gone(port))
            self.launcher.sweep()
        until(lambda: self.gone(port))

    @unittest.skipIf(launcher.WINDOWS, "a job object does it there")
    def test_another_process_with_the_same_number_is_left_alone(self):
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.folder.mkdir(parents=True)
        (self.folder / "running.json").write_text(json.dumps({"voix.service": [other.pid, "MOAWEE_ENGINE=another"]}))
        self.launcher.sweep()
        self.assertIsNone(other.poll())


class Commands(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.server = self.home / "llama-server"
        self.server.touch()

    def command(self, name, machine=None, **more):
        machine = dict({"llama_server": str(self.server)}, **(machine or {}))
        return launcher.command(name, CATALOGUE[name], self.home, self.home / "files", 9001, machine, DEPOT, **more)

    def option(self, arguments, name):
        return arguments[arguments.index(name) + 1]

    def test_the_orange_pi_is_started_as_its_scripts_do(self):
        """Its measured figures and the catalogue give the options of chat/demarrer.sh and plamo.service."""
        board = json.loads((DEPOT / "catalogue" / "machines" / "orange-pi-zero-3w.json").read_text(encoding="utf-8"))
        script = (DEPOT / "chat" / "demarrer.sh").read_text(encoding="utf-8")
        unit = (DEPOT / "systemd" / "plamo.service").read_text(encoding="utf-8")
        for name, model in CATALOGUE.items():
            if model["engine"] != "llama.cpp":
                continue
            arguments = self.command(name, board)[0]
            chat = "llm" in model["channels"]
            self.assertEqual(self.option(arguments, "-t"), "6" if name == "ministral-3-3b" else "2")
            self.assertEqual(self.option(arguments, "-tb"), "8")
            for word in [a for a in arguments if a.startswith("--")]:
                self.assertIn(word, script if chat else unit, name)
            self.assertEqual((self.option(arguments, "--port"), self.option(arguments, "--host")), ("9001", "127.0.0.1"))

    def test_without_figures_the_fast_cores_write(self):
        unequal = {0: 1708800, 1: 1708800, 6: 2016000, 7: 2016000}
        self.assertEqual(launcher.writing_threads(list(unequal), unequal.get), 2)
        with mock.patch("platform.machine", return_value="aarch64"):
            self.assertEqual(launcher.writing_threads([0, 1, 2, 3], lambda core: 1500000), 4)
        with mock.patch("platform.machine", return_value="AMD64"):
            self.assertEqual(launcher.writing_threads(list(range(24)), lambda core: 1), 12)

    def test_the_machine_file_decides(self):
        arguments, _, cores = self.command("lfm3-1.7b", {"threads": {"lfm3-1.7b": {"write": 3, "read": 5}}, "cores": {"lfm3-1.7b": [6, 7]}})
        self.assertEqual((self.option(arguments, "-t"), self.option(arguments, "-tb"), cores), ("3", "5", [6, 7]))
        arguments, env, _ = self.command("piper", {"python": {"tts": sys.executable}}, voice="tom")
        self.assertEqual((arguments[0], env["VOIX"], env["VOIX_PORT"]), (sys.executable, "tom", "9001"))
        with self.assertRaisesRegex(launcher.EngineError, "is not there"):
            self.command("lfm3-1.7b", {"llama_server": str(self.home / "nowhere")})

    def test_an_engine_is_told_to_pin_its_memory(self):
        for name, mode in (("lfm3-1.7b", "mlock"), ("gemma-4-e2b", "mmap+mlock")):
            self.assertEqual(self.option(self.command(name, pin=True)[0], "--load-mode"), mode)
            self.assertNotIn("mlock", self.option(self.command(name)[0], "--load-mode"))
        for name in ("piper", "cohere-transcribe-2.0-nano"):
            self.assertEqual((self.command(name, pin=True)[1]["MOAWEE_PIN"], "MOAWEE_PIN" in self.command(name)[1]), ("1", False))

    def test_the_file_is_optional_and_never_fatal(self):
        self.assertEqual(launcher.read_machine(self.home / "none.json"), {})
        for wrong in ("{", "[]"):
            (self.home / "m.json").write_text(wrong)
            self.assertEqual(launcher.read_machine(self.home / "m.json"), {})


if __name__ == "__main__":
    unittest.main()
