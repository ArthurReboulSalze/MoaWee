"""The pages of the desktop app, as files: app.mjs gives them the phone's side."""
import http.server
import os
from functools import partial
from pathlib import Path


class Files(http.server.SimpleHTTPRequestHandler):
    extensions_map = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml", "": "text/plain"}

    def do_GET(self):
        if self.path == "/health":
            self.path = "/capture.js"
        super().do_GET()

    def log_message(self, *_):
        pass


UI = Path(__file__).resolve().parents[2] / "interface" / "ui"
http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ["BENCH_PANEL"])), partial(Files, directory=str(UI))).serve_forever()
