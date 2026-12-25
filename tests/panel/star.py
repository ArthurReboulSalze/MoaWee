#!/usr/bin/env python3
"""A fake gateway with as many machines as a test wants, behind the real panel: for the star view.

What it plays is chosen by GET /__show?<name>: alone, one, several, many, order, node, silent. It keeps what it is asked to
change (GET /__asked) and does it, so that a setting shows which machine it reached. The names are made up.
"""
import copy
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote

NAMES = {"stt": "Speech to text", "translation": "Translation", "llm": "Chat", "tts": "Text to speech"}
MODELS = {"stt": ["cohere-transcribe-2.0-nano"], "translation": ["plamo-3-translate"], "llm": ["lfm3-1.7b", "qwen3.5-2b"], "tts": ["piper"]}
WORLD = {"mode": "alone", "nodes": [], "assigned": [], "detected": [], "asking": [], "channels": {}, "asked": [], "host": None}


def channel(ident, **said):
    return dict({"name": NAMES[ident], "model": MODELS[ident][0], "models": MODELS[ident], "managed": True, "running": True, "loaded": False,
                 "warm": False, "locked": False, "off": False, "load_s": None, "measured": {}}, **said)


def node(ident, name, system, channels, status="online", **said):
    return dict({"id": ident, "name": name, "status": status, "joined": "2026-01-05", "rtt_ms": 12.4, "last_seen_s": 2, "requests": 0,
                 "capabilities": {"machine": {"os": system, "cores": 8, "load": 1.2, "memory_mb": 5600, "memory_free_mb": 3120},
                                  "channels": {c: channel(c) for c in channels}},
                 "models": [{"id": m, "channels": [c]} for c in channels for m in MODELS[c]]}, **said)


def show(mode):
    every = list(NAMES)
    phone = node("old-phone", "Old phone", "android", every)
    phone["capabilities"]["channels"]["llm"].update(loaded=True, warm=True, measured={"write_tps": 10.1, "read_tps": 58}, load_s=3.8)
    phone["capabilities"]["channels"]["stt"]["loaded"] = True
    away = node("study-pc", "Study PC", "windows", ["translation", "llm"], "offline", rtt_ms=None, last_seen_s=5400)
    past = node("attic-board", "Attic board", "linux", ["tts"], "offline", rtt_ms=None, last_seen_s=None, capabilities={})
    found = {"id": "f" * 32, "name": "Kitchen tablet", "address": "192.0.2.31", "status": "detected", "adoption": "password", "last_seen_s": 1}
    many = [node(f"machine-{i}", f"Machine number {i}", "linux", every[: 1 + i % 4], "offline" if i in (3, 8) else "online", rtt_ms=None if i in (3, 8) else 4.0 * i)
            for i in range(1, 11)]
    WORLD.update(mode=mode, asked=[], assigned=[], detected=[], asking=[], host=None, nodes=[],
                 channels={c: channel(c, loaded=c in ("stt", "translation")) for c in every})
    if mode == "one":
        WORLD.update(nodes=[phone])
    elif mode == "several":
        phone["requests"] = 1
        WORLD.update(nodes=[phone, away, past], detected=[found], asking=[{"id": "a1", "name": "<b>Bold</b> guest"}],
                     assigned=[{"model": "lfm3-1.7b", "node": "old-phone", "fallback": True},
                               {"model": "plamo-3-translate", "node": "study-pc", "fallback": True}])
    elif mode == "many":
        WORLD.update(nodes=many, assigned=[{"model": "cohere-transcribe-2.0-nano", "node": "machine-1", "fallback": True}])
    elif mode == "order":  # three machines have the chat model, this one included
        phone["capabilities"]["channels"]["llm"].update(loaded=False)
        WORLD.update(nodes=[phone, node("desk-pc", "Desk PC", "windows", ["llm"]), away],
                     assigned=[{"model": "lfm3-1.7b", "node": "old-phone", "fallback": True}])
    elif mode == "node":
        WORLD.update(host={"name": "Living room board", "address": "192.0.2.10", "status": "online", "error": None})


class Gateway(BaseHTTPRequestHandler):
    def answer(self, code, body):
        body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def refuse(self, code, message):
        self.answer(code, {"error": {"message": message, "type": "invalid_request_error", "code": "refused"}})

    def ask(self, method):
        path, _, query = self.path.partition("?")
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size)) if size else {}
        if path == "/__show":
            show(query)
            return self.answer(200, {})
        if path == "/__asked":
            return self.answer(200, WORLD["asked"])
        if path == "/health":
            return self.answer(200, {"status": "ok"})
        if WORLD["mode"] == "silent":
            return self.refuse(503, "stopped")
        parts = [unquote(one) for one in path.removeprefix("/moawee/v1/").split("/")] if path.startswith("/moawee/v1/") else []
        if method != "GET":
            WORLD["asked"].append([method, "/".join(parts), body])
        there = next((n for n in WORLD["nodes"] if len(parts) > 1 and parts[0] == "nodes" and n["id"] == parts[1]), None)
        if parts == ["capabilities"]:
            return self.answer(200, {"channels": WORLD["channels"]})
        if parts == ["connections"]:
            return self.answer(200, {"connections": []})
        if parts == ["network"]:
            role = "node" if WORLD["host"] else "host" if WORLD["nodes"] or WORLD["detected"] else "standalone"
            return self.answer(200, {"role": role, "name": "Shelf board", "host": WORLD["host"], "joining": None, "adoption": "off"})
        if parts == ["nodes"]:
            return self.answer(200, copy.deepcopy({k: WORLD[k] for k in ("nodes", "asking", "detected")}))
        if parts == ["nodes", "codes"]:
            return self.answer(200, {"code": "AAAA-BBBB-CCCC", "expires_in_s": 600, "port": 8885})
        if parts == ["placement"]:
            if method == "PUT":
                WORLD["assigned"] = [dict({"fallback": True}, **one) for one in body["assigned"]]
            return self.answer(200, {"assigned": WORLD["assigned"]})
        if len(parts) == 2 and parts[0] == "channels" and method == "PUT":
            WORLD["channels"][parts[1]].update(body)
            return self.answer(200, WORLD["channels"][parts[1]])
        if there and method == "DELETE":
            WORLD["nodes"].remove(there)
            return self.answer(200, {"deleted": there["id"]})
        if there and method == "PATCH":
            there.update(body)
            return self.answer(200, there)
        if there and len(parts) == 4 and method == "PUT":
            if there["status"] != "online":
                return self.refuse(504, f"{there['name']} is away")
            there["capabilities"]["channels"][parts[3]].update(body)
            return self.answer(200, there["capabilities"]["channels"][parts[3]])
        self.refuse(404, "unknown path")

    def do_GET(self):
        self.ask("GET")

    def do_PUT(self):
        self.ask("PUT")

    def do_POST(self):
        self.ask("POST")

    def do_PATCH(self):
        self.ask("PATCH")

    def do_DELETE(self):
        self.ask("DELETE")

    def log_message(self, *_):
        pass


show("alone")
if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", int(os.environ["BENCH_GATEWAY"])), Gateway).serve_forever()
