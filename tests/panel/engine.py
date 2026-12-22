"""Plays any engine: takes a moment to load, then answers /health on the port it was given, as an option
(llama-server) or in the environment (the voice and transcription servers)."""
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

    def log_message(self, *args):
        pass


HTTPServer(("127.0.0.1", port), Handler).serve_forever()
