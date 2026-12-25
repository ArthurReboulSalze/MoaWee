"""The machines that work together (docs/network.md), as the page shows and changes them.

The gateway keeps all of it: this file asks, relays, and puts it in the shape of the page.
  GET    /api/machines               this machine's part in the network, its nodes, what each one serves
  POST   /api/machines/code          a pairing code; the first one makes this machine a host
  POST   /api/machines/join          {"code"[, "address"][, "name"]}: this machine works for another
  POST   /api/machines/leave         and stops
  POST   /api/machines/<id>/accept   {["password"]}: lets in a machine that gave the network password, or takes one
                                     found at home that allows it, with its password if it has one
  POST   /api/machines/adoption      {"mode": "off", "open" or "password"[, "password"]}: may another machine
                                     at home take this one?
  PUT    /api/machines/<id>          {"name"}
  PUT    /api/machines/<id>/channels/<channel>
                                     one of {"loaded"}, {"locked"}, {"warm"}, {"off"}, true or false, or {"model"}
  DELETE /api/machines/<id>          its key stops working
  PUT    /api/placement              {"model", "node" or null[, "fallback"][, "then"]}: who serves a model, who comes next
Every change answers {"ok", "sortie"}, a refusal in the gateway's own words.

Without a password on the page, whoever is at home can do all of this, as everything else here: the page
says so, and the owner decides (`protected`).
"""
import threading
import urllib.parse

DELAY = 5           # seconds the gateway may take to say what it knows
LOADING = 240       # a machine that receives a model loads it before it answers
JOINING = 30        # a machine that is taken hears of it within seconds
OLD = "This machine's gateway does not know about other machines yet: update it."
ABSENT = "The gateway is not answering: the machines cannot be read or changed."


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


def texts(value):
    return [one for one in value if isinstance(one, str)] if isinstance(value, list) else []


def channels_kept(cards):
    """The channels of a machine that is away, from the models it had: `past`, for nothing is known of their state."""
    found = {}
    for ident, card in cards.items():
        for channel in card.get("channels") if isinstance(card.get("channels"), list) else []:
            if isinstance(channel, str) and not card.get("connection"):
                found.setdefault(channel, []).append(ident)
    return [{"id": channel, "name": "", "model": models[0], "models": models, "own": models, "connected": False, "past": True,
             **dict.fromkeys(("loaded", "warm", "locked", "off", "managed", "running"), False), "measured": {}}
            for channel, models in found.items()]


def machine_read(node):
    """A node for the page. What it says of itself comes from another machine: nothing is assumed of it."""
    said = table(node.get("capabilities"))
    itself = table(said.get("machine"))
    cards = {card["id"]: card for card in rows(node.get("models")) if text(card.get("id"))}
    channels = []
    for ident, channel in table(said.get("channels")).items():
        channel = table(channel)
        if text(channel.get("model")):
            channels.append({"id": ident, "name": text(channel.get("name")) or ident, "model": channel["model"],
                             "models": [m for m in channel.get("models") or [] if isinstance(m, str)]
                             if isinstance(channel.get("models"), list) else [],
                             # What the machine can switch to by itself: not what its connections serve.
                             "own": [m for m in channel.get("models") or [] if isinstance(m, str)
                                     and m in cards and not cards[m].get("connection")]
                             if isinstance(channel.get("models"), list) else [],
                             "connected": bool(table(cards.get(channel["model"])).get("connection")),
                             **{key: channel.get(key) is True for key in ("loaded", "warm", "locked", "off", "managed", "running")},
                             "measured": dict({key: number(table(channel.get("measured")).get(key))
                                               for key in ("write_tps", "read_tps", "realtime_factor")},
                                              load_s=number(channel.get("load_s")))})
    if not channels and node.get("status") != "online":  # not heard since the gateway started: its models are still known
        channels = channels_kept(cards)
    return {"id": text(node.get("id")), "name": text(node.get("name")) or text(node.get("id")),
            "online": node.get("status") == "online", "joined": text(node.get("joined")),
            **{key: number(node.get(key)) for key in ("rtt_ms", "last_seen_s", "requests")},
            "os": text(itself.get("os")), "cores": number(itself.get("cores")),
            "load": number(itself.get("load")), "memory_mb": number(itself.get("memory_mb")), "memory_free_mb": number(itself.get("memory_free_mb")),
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
                 "adoption": None,
                 "machines": [], "asking": [], "detected": [], "assigned": [], "protected": self.protected()}
        try:
            code, card = self.ask("GET", "/network", delai=DELAY)
            if code == 404:
                return dict(found, status="old", message=OLD)
            if code != 200 or not isinstance(card, dict):
                return dict(found, status="absent", message=ABSENT)
            found.update(role=text(card.get("role")) or "standalone", name=text(card.get("name")),
                         adoption=text(card.get("adoption")) or None)  # None: a gateway from before
            if isinstance(card.get("host"), dict):
                found["host"] = kept(card["host"], "name", "address", "status", "error")
            if isinstance(card.get("joining"), dict):
                found["joining"] = kept(card["joining"], "status", "address", "error")
            if found["role"] == "host":
                nodes = table(self.ask("GET", "/nodes", delai=DELAY)[1])
                placement = table(self.ask("GET", "/placement", delai=DELAY)[1])
                found.update(machines=[machine_read(node) for node in rows(nodes.get("nodes"))],
                             asking=[kept(one, "id", "name") for one in rows(nodes.get("asking"))],
                             detected=[kept(one, "id", "name", "address", "adoption") for one in rows(nodes.get("detected"))],
                             assigned=[dict(kept(one, "model", "node", "fallback"), **({"then": texts(one["then"])} if one.get("then") else {}))
                                       for one in rows(placement.get("assigned"))])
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
            return self.code()
        if method == "POST" and rest == ["join"]:
            return self.join(data)
        if method == "POST" and rest == ["adoption"]:
            return self.adoption(data())
        if method == "POST" and rest == ["leave"]:
            return self.done("POST", "/network/leave", {}, "This machine works on its own again.")
        if method == "POST" and len(rest) == 2 and rest[1] == "accept":
            return self.accept(rest[0], data())
        if method == "PUT" and len(rest) == 3 and rest[1] == "channels":
            return self.channel(rest[0], rest[2], data())
        if method == "PUT" and len(rest) == 1:
            name = data()["name"]
            return self.done("PATCH", self.path(rest[0]), {"name": name}, f"It is now called {name}.")
        if method == "DELETE" and len(rest) == 1:
            return self.done("DELETE", self.path(rest[0]), None, f"{self.names.get(rest[0], rest[0])} is removed: its key no longer works.")
        return None

    @staticmethod
    def path(ident):
        return "/nodes/" + urllib.parse.quote(ident, safe="")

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

    def accept(self, ident, given):
        password = given.get("password", "")
        if not isinstance(password, str):
            raise ValueError("« password » is a text")
        answer, refusal = self.relay("POST", self.path(ident) + "/accept", {"password": password} if password else {}, JOINING)
        return refusal or {"ok": True, "sortie": f"{table(answer).get('accepted') or 'It'} is let in"
                                                 + (" and online." if table(answer).get("node") else ": it joins within seconds.")}

    def adoption(self, given):
        mode, password = given["mode"], given.get("password", "")
        said = {"off": "Another machine needs a code to manage this one.",
                "open": "Any MoaWee on your network may manage this machine now.",
                "password": "A MoaWee on your network that knows the password may manage this machine now."}
        if mode not in said or not isinstance(password, str):
            raise ValueError("expected: « mode », off, open or password, the last with « password »")
        return self.done("PUT", "/network", {"adoption": mode, **({"adoption_password": password} if mode == "password" else {})},
                         said[mode])

    def channel(self, ident, channel, given):
        """One setting of a channel of another machine, which decides: its refusal comes back in its own words."""
        if len(given) != 1 or not all(isinstance(value, str) if key == "model" else type(value) is bool and key in (
                "loaded", "locked", "warm", "off") for key, value in given.items()):
            raise ValueError("expected one of « loaded », « locked », « warm », « off », true or false, or « model »")
        known = self.read()
        there = next((one for one in known["machines"] if one["id"] == ident), None)
        now = next((one for one in there["channels"] if one["id"] == channel), None) if there else None
        used = now and next((one["model"] for one in known["assigned"] if one["node"] == ident and one["model"] in now["models"]), None)
        (key, value), = given.items()
        if key == "model" and used and used != value:
            return {"ok": False, "sortie": f"This machine sends its requests for {self.title(used)} to {there['name']}: "
                                           "take it back before changing the model there."}
        answer, refusal = self.relay("PUT", f"{self.path(ident)}/channels/{urllib.parse.quote(channel, safe='')}", given, LOADING)
        if refusal:
            return refusal
        name, where = now["name"] if now else channel, there["name"] if there else ident
        said = {"model": f"{name} is set to {self.title(value) if key == 'model' else ''} on {where}.",
                "loaded": f"{name} is {'loaded' if value else 'unloaded'} on {where}.",
                "locked": f"{name} is {'locked: it will not be unloaded to make room' if value else 'unlocked'} on {where}.",
                "warm": f"{name} is {'kept warm' if value else 'no longer kept warm'} on {where}.",
                "off": f"{name} is {'closed' if value else 'open again'} on {where}."}[key]
        warnings = table(answer).get("warnings")
        return {"ok": True, "sortie": "\n".join([said, *(str(one) for one in (warnings if isinstance(warnings, list) else []))])}

    def place(self, data):
        model, node = data["model"], data.get("node")
        chosen = {key: data[key] for key in ("fallback", "then") if key in data}  # not said: the gateway decides
        if (not isinstance(model, str) or not (node is None or isinstance(node, str))
                or type(chosen.get("fallback", True)) is not bool or texts(chosen.get("then", [])) != chosen.get("then", [])):
            raise ValueError("expected: « model », « node » (or null), « fallback » true or false and « then », a list of "
                             "machines, if they are given")
        with self.lock:
            known = self.read()
            if known["status"] != "ok":
                return {"ok": False, "sortie": known["message"]}
            before = next((one for one in known["assigned"] if one["model"] == model), None)
            assigned = [one for one in known["assigned"] if one["model"] != model]
            if node is not None:
                there = next((one for one in known["machines"] if one["id"] == node), {"channels": []})
                # A machine keeps one model per channel: the one it had there leaves.
                rivals = {other for channel in there["channels"] if model in channel["models"] for other in channel["models"]}
                assigned = [one for one in assigned if one["node"] != node or one["model"] not in rivals]
                assigned.append({"model": model, "node": node, **chosen})
            _, refusal = self.relay("PUT", "/placement", {"assigned": assigned}, LOADING)
        if refusal:
            return refusal
        if before and node == before["node"] and "fallback" in chosen:
            return {"ok": True, "sortie": f"While {self.names.get(node, node)} is away, "
                                          + ("the next machine that has the model takes over." if chosen["fallback"] else "requests for "
                                             f"{self.title(model)} are refused.")}
        return {"ok": True, "sortie": f"{self.title(model)} is served by "
                                      f"{'this machine again' if node is None else self.names.get(node, node)}."}
