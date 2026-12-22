"""Plays any engine: takes a moment to load, then answers /health on the port it was given, as an option
(llama-server) or in the environment (the voice and transcription servers)."""
import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

port = int(sys.argv[sys.argv.index("--port") + 1] if "--port" in sys.argv else
           os.environ.get("TRANSCRIBE_PORT") or os.environ["VOIX_PORT"])
model = sys.argv[sys.argv.index("-m") + 1] if "-m" in sys.argv else os.environ.get("VOIX", "")
if "Qwen" in model and os.path.getsize(model):
    sys.exit("error: this model file is damaged")  # what a test writes in it
print("loading", model, flush=True)
time.sleep(0.4)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def do_POST(self):
        """The work a benchmark gives a text model: it writes best with two threads, and reads best with all."""
        self.rfile.read(int(self.headers["Content-Length"]))
        write, read = (int(sys.argv[sys.argv.index(name) + 1]) for name in ("-t", "-tb"))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"timings": {"predicted_per_second": 100 / write, "prompt_per_second": 10.0 * read}}).encode())

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", port), Handler).serve_forever()
