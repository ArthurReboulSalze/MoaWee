import json
import sys
import tempfile
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "pipeline"))
import benchmark  # noqa: E402
import launcher  # noqa: E402

PHONE = {**{core: 1708800 for core in range(6)}, 6: 2016000, 7: 2016000}  # a Galaxy A70
# An engine whose speeds are those of a formula: more threads write slower past two, and read faster.
ENGINE = """
import http.server, json, os, sys, time
w, r, alone = json.loads(sys.argv[2])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self): self.send_response(200); self.end_headers()
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        said = json.dumps({"timings": {"predicted_per_second": 20 / w + (4 if alone else 0), "prompt_per_second": 10 * r}}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(said)
    def log_message(self, *a): pass
http.server.HTTPServer(("127.0.0.1", int(sys.argv[1])), H).serve_forever()
"""


class Benchmark(unittest.TestCase):
    def measure(self, tries, program=ENGINE):
        with HTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as free:
            port = free.server_address[1]
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        now = {}
        engines = launcher.Launcher(lambda unit: ([sys.executable, "-c", program, str(port), json.dumps(
            [now["write"], now["read"], "cores" in now])], {}, None), Path(folder.name))
        self.addCleanup(engines.close)
        return benchmark.run("llama.cpp", port, engines, "benchmark", lambda setting: (now.clear(), now.update(setting)),
                             tries=tries)

    def test_reading_and_writing_are_chosen_apart(self):
        kept, loads = self.measure([{"write": 2, "read": 8}, {"write": 4, "read": 6}, {"write": 8, "read": 4}])
        self.assertEqual((kept["threads"], kept["write_tps"], kept["read_tps"]), ({"write": 2, "read": 8}, 10, 80))
        self.assertEqual((len(loads), len(kept["tried"]), "cores" in kept), (3, 3, False))

    def test_the_fast_cores_alone_win_when_a_request_ends_sooner(self):
        alone = {"write": 2, "read": 2, "cores": [6, 7]}
        # 14 written a second instead of 10, but 20 read instead of 80: 200 / 20 + 60 / 14 is longer.
        self.assertNotIn("cores", self.measure([{"write": 2, "read": 8}, alone])[0])
        kept = self.measure([{"write": 2, "read": 2}, alone])[0]
        self.assertEqual((kept["cores"], kept["write_tps"]), ([6, 7], 14))

    def test_an_engine_that_does_not_start_is_said(self):
        with self.assertRaisesRegex(benchmark.Failed, "no room"):
            self.measure([{"write": 1, "read": 1}], program="raise SystemExit('no room')")

    def test_a_few_settings_only(self):
        phone = benchmark.settings_to_try("llama.cpp", list(PHONE), PHONE.get)
        self.assertEqual(phone, [{"write": 2, "read": 8}, {"write": 4, "read": 6}, {"write": 8, "read": 4},
                                 {"write": 2, "read": 2, "cores": [6, 7]}])
        self.assertEqual(benchmark.settings_to_try("piper", list(PHONE), PHONE.get), [{"read": n} for n in (8, 6, 4, 2)])
        self.assertEqual(benchmark.settings_to_try("piper", [0], lambda core: 1), [{"read": 1}])
        for cores in range(1, 65):
            self.assertLessEqual(len(benchmark.settings_to_try("llama.cpp", list(range(cores)), lambda core: 1)), 4)

    def test_as_fast_with_fewer_threads_is_better(self):
        """As measured on the Orange Pi: the voice gains nothing past four threads, reading does up to eight."""
        def best(**speeds):
            return benchmark.best_of([{"speed": v, "setting": {"read": int(n[1:])}} for n, v in speeds.items()], "speed", "read")
        self.assertEqual(best(_8=6.0, _6=6.3, _4=6.0, _2=5.5)["setting"], {"read": 4})
        self.assertEqual(best(_8=86.6, _6=79.3, _4=66.0)["setting"], {"read": 8})

    def test_there_is_always_something_to_listen_to(self):
        self.assertEqual(benchmark.length(benchmark.tone(8)), 8)


if __name__ == "__main__":
    unittest.main()
