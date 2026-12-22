"""The machines that work together (docs/network.md), as the page shows and changes them.

The gateway keeps all of it: this file asks, relays, and puts it in the shape of the page.
  GET    /api/machines               this machine's part in the network, its nodes, what each one serves
  POST   /api/machines/code          a pairing code; the first one makes this machine a host
  POST   /api/machines/join          {"code"[, "address"][, "name"]}: this machine works for another
  POST   /api/machines/leave         and stops
  POST   /api/machines/<id>/accept   lets in a machine that gave the network password
  PUT    /api/machines/<id>          {"name"}
  DELETE /api/machines/<id>          its key stops working
  PUT    /api/placement              {"model", "node" or null[, "fallback"]}: who serves a model
Every change answers {"ok", "sortie"}, a refusal in the gateway's own words.

Machines are let in only once the page has a password: without one, anybody at home could do it.
"""
import threading
import urllib.parse

DELAY = 5           # seconds the gateway may take to say what it knows
LOADING = 240       # a machine that receives a model loads it before it answers
OLD = "This machine's gateway does not know about other machines yet: update it."
ABSENT = "The gateway is not answering: the machines cannot be read or changed."
PROTECT = "Set a password for this page first: without one, anybody on your network could let a machine in."


def text(value):
    return value if isinstance(value, str) else ""


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def kept(value, *names):
    return {name: value.get(name) for name in names}


def table(value):
    return value if isinstance(value, dict) else {}


def rows(value):
    return [one for one in value if isinstance(one, dict)] if isinstance(value, list) else []


def machine_read(node):
    """A node for the page. What it says of itself comes from another machine: nothing is assumed of it."""
    said = table(node.get("capabilities"))
    itself = table(said.get("machine"))
    channels = []
    for ident, channel in table(said.get("channels")).items():
        channel = table(channel)
        if text(channel.get("model")):
            channels.append({"id": ident, "name": text(channel.get("name")) or ident, "model": channel["model"],
                             "models": [m for m in channel.get("models") or [] if isinstance(m, str)]
                             if isinstance(channel.get("models"), list) else [],
                             "loaded": channel.get("loaded") is True, "warm": channel.get("warm") is True,
                             "measured": dict({key: number(table(channel.get("measured")).get(key))
                                               for key in ("write_tps", "read_tps", "realtime_factor")},
                                              load_s=number(channel.get("load_s")))})
    return {"id": text(node.get("id")), "name": text(node.get("name")) or text(node.get("id")),
            "online": node.get("status") == "online", "joined": text(node.get("joined")),
            **{key: number(node.get(key)) for key in ("rtt_ms", "last_seen_s", "requests")},
            "os": text(itself.get("os")), "cores": number(itself.get("cores")),
            "memory_mb": number(itself.get("memory_mb")), "memory_free_mb": number(itself.get("memory_free_mb")),
            "channels": channels}


class Machines:
    """`ask` calls the gateway and gives (HTTP code, answer), `relay` gives (answer, refusal for the page),
    `failures` are what `ask` raises when nothing answers, `protected` tells whether the page has a password."""

    def __init__(self, ask, relay, failures, protected, title):
        self.ask, self.relay, self.failures, self.protected, self.title = ask, relay, failures, protected, title
        self.names = {}                 # node -> its name, as last read: the channels say who serves them
        self.lock = threading.Lock()    # the gateway takes the whole list of placements: one change at a time

    def read(self):
        found = {"status": "ok", "message": "", "role": "standalone", "name": "", "host": None, "joining": None,
                 "machines": [], "asking": [], "detected": [], "assigned": [], "protected": self.protected()}
        try:
            code, card = self.ask("GET", "/network", delai=DELAY)
            if code == 404:
                return dict(found, status="old", message=OLD)
            if code != 200 or not isinstance(card, dict):
                return dict(found, status="absent", message=ABSENT)
            found.update(role=text(card.get("role")) or "standalone", name=text(card.get("name")))
            if isinstance(card.get("host"), dict):
                found["host"] = kept(card["host"], "name", "address", "status", "error")
            if isinstance(card.get("joining"), dict):
                found["joining"] = kept(card["joining"], "status", "address", "error")
            if found["role"] == "host":
                nodes = table(self.ask("GET", "/nodes", delai=DELAY)[1])
                placement = table(self.ask("GET", "/placement", delai=DELAY)[1])
                found.update(machines=[machine_read(node) for node in rows(nodes.get("nodes"))],
                             asking=[kept(one, "id", "name") for one in rows(nodes.get("asking"))],
                             detected=[kept(one, "name", "address") for one in rows(nodes.get("detected"))],
                             assigned=[kept(one, "model", "node", "fallback") for one in rows(placement.get("assigned"))])
        except self.failures:
            return dict(found, status="absent", message=ABSENT)
        self.names = {one["id"]: one["name"] for one in found["machines"]}
        return found

    def change(self, method, parts, data):
        """What a change answers, or None when there is no such route. `parts`: the path after /api/."""
        if method == "PUT" and parts == ["placement"]:
            return self.place(data())
        if parts[0] != "machines" or not all(parts):
            return None
        rest = parts[1:]
        if method == "POST" and rest == ["code"]:
            return self.guarded(self.code)
        if method == "POST" and rest == ["join"]:
            return self.guarded(self.join, data)
        if method == "POST" and rest == ["leave"]:
            return self.done("POST", "/network/leave", {}, "This machine works on its own again.")
        if method == "POST" and len(rest) == 2 and rest[1] == "accept":
            return self.guarded(lambda: self.done("POST", self.path(rest[0]) + "/accept", {}, "It is let in: it joins within seconds."))
        if method == "PUT" and len(rest) == 1:
            name = data()["name"]
            return self.done("PATCH", self.path(rest[0]), {"name": name}, f"It is now called {name}.")
        if method == "DELETE" and len(rest) == 1:
            return self.done("DELETE", self.path(rest[0]), None, f"{self.names.get(rest[0], rest[0])} is removed: its key no longer works.")
        return None

    @staticmethod
    def path(ident):
        return "/nodes/" + urllib.parse.quote(ident, safe="")

    def guarded(self, action, *given):
        return action(*given) if self.protected() else {"ok": False, "sortie": PROTECT, "code": "password_first"}

    def done(self, method, path, body, sentence, delay=30):
        _, refusal = self.relay(method, path, body, delay)
        return refusal or {"ok": True, "sortie": sentence}

    def code(self):
        answer, refusal = self.relay("POST", "/nodes/codes", {}, 30)
        return refusal or {"ok": True, "sortie": "", **kept(answer, "code", "expires_in_s", "port")}

    def join(self, data):
        given = data()
        body = {key: given[key].strip() for key in ("code", "address", "name") if given.get(key, "").strip()}
        answer, refusal = self.relay("POST", "/network/join", body, 60)
        return refusal or {"ok": True, "sortie": f"This machine now works for {table(answer.get('host')).get('name', 'the other one')}."}

    def place(self, data):
        model, node, fallback = data["model"], data.get("node"), data.get("fallback")
        if not isinstance(model, str) or not (node is None or isinstance(node, str) and type(fallback) is bool):
            raise ValueError("expected: « model », « node » (or null) and, with a node, « fallback » true or false")
        with self.lock:
            known = self.read()
            if known["status"] != "ok":
                return {"ok": False, "sortie": known["message"]}
            assigned = [one for one in known["assigned"] if one["model"] != model]
            if node is not None:
                there = next((one for one in known["machines"] if one["id"] == node), {"channels": []})
                # A machine keeps one model per channel: the one it had there leaves.
                rivals = {other for channel in there["channels"] if model in channel["models"] for other in channel["models"]}
                assigned = [one for one in assigned if one["node"] != node or one["model"] not in rivals]
                assigned.append({"model": model, "node": node, "fallback": fallback})
            _, refusal = self.relay("PUT", "/placement", {"assigned": assigned}, LOADING)
        if refusal:
            return refusal
        return {"ok": True, "sortie": f"{self.title(model)} is served by "
                                      f"{'this machine again' if node is None else self.names.get(node, node)}."}
