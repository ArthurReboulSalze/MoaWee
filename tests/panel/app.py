"""The pages of the desktop app, as files: app.mjs gives them the phone's side."""
import http.server
import os
from functools import partial
from pathlib import Path


SHARED = Path(__file__).resolve().parents[2] / "panneau"  # what interface/tauri.conf.json and android/build.py put with them


class Files(http.server.SimpleHTTPRequestHandler):
    extensions_map = {".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".svg": "image/svg+xml", "": "text/plain"}

    def do_GET(self):
        if self.path == "/health":
            self.path = "/capture.js"
        super().do_GET()

    def translate_path(self, path):
        shared = SHARED / path.lstrip("/")
        return str(shared) if path in ("/machines.css", "/machines.js") else super().translate_path(path)

    def log_message(self, *_):
        pass


UI = Path(__file__).resolve().parents[2] / "interface" / "ui"
http.server.ThreadingHTTPServer(("127.0.0.1", int(os.environ["BENCH_PANEL"])), partial(Files, directory=str(UI))).serve_forever()
