#!/usr/bin/env python3
"""Several MoaWee machines behind one address (docs/network.md): a host, and the nodes that serve it.

A node calls its host, never the reverse. It opens encrypted connections to the host's port 8885,
its lines, and turns them round: the host then writes ordinary HTTP requests on them, which the
node's own gateway answers as if they came in by its port. The host needs nothing else: it opens no
connection to a node, and a node opens no port.

This module keeps the role of the machine, its pairing, its nodes or its host. The gateway
(passerelle.py) asks it four things: whether a request may pass (`check`), who answers MoaWee's
routes about keys, nodes and the network (`route`), which models are served elsewhere (`elsewhere`)
and what to say of the machine (`about`). A machine that is alone is not changed by any of them.

Standard library only, Python 3.9. As a command, on the machine itself, its gateway running:

    network.py code [name]            on the host: a pairing code, valid 10 minutes, used once
    network.py join <code> [host[:port]] [--name name] [--password]
                                      on the node; without an address, the host is looked for at home
    network.py adoption off|open|password
                                      on the machine that may become a node: may a host at home take it
                                      without a code, without a password or with this machine's own?
    network.py add <machine> [--password]
                                      on the host: takes a machine that allows it
    network.py status                 this machine's role, its host or its nodes
    network.py revoke <node>          on the host: this node's key stops working
    network.py leave                  the machine is alone again
"""
import collections
import hashlib
import hmac
import http.client
import ipaddress
import json
import os
import re
import secrets
import select
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

import connections
import keys
import tls
from connections import Error

PORT = int(os.environ.get("MOAWEE_TLS_PORT", "8885"))  # TCP, encrypted; UDP, to be found at home
BEAT = 10          # seconds between two signs of life of a node
AWAY = 30          # seconds without one before it is offline
WORKING = 2        # seconds between two of them while a node works on a request
SILENT = 8         # seconds without one before a request that another machine can do is taken back
LINES = 2          # idle lines a node keeps open to its host
MOST_LINES = 16    # lines of a node, busy ones included
IDLE = 300         # seconds an idle line is kept before it is renewed
WAIT_LINE = 5      # seconds a request waits for a line when all are busy
CODE_LIFE = 600    # seconds a pairing code works
TRIES = 10         # wrong codes or passwords from one address within CODE_LIFE before it is no longer heard
ASK_AGAIN = 5      # seconds between two questions of a node that waits to be accepted, or to be taken
ANSWERED = 15      # seconds a host waits for the machine it takes to join
ADOPTIONS = ("off", "open", "password")  # may a host at home take this machine: no, yes, with its password
SHORTEST = 12      # characters of a network password, or of a machine's own
LOADING = 240      # seconds a node has to load the model of a channel it is told to lock
MAX_BODY = 500_000
MAX_MODELS = 500
ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"  # 32 signs, without those mistaken for another
ROLES = ("standalone", "host", "node")


# ---------------------------------------------------------------- small things

def this_machine(handler):
    """The request comes from the machine itself, by its plain port."""
    if from_host(handler):
        return False
    try:
        address = ipaddress.ip_address(handler.client_address[0])
    except ValueError:
        return False
    return (getattr(address, "ipv4_mapped", None) or address).is_loopback


def from_host(handler):
    """The request came by a line, from the host this node is paired with. Told by the object that
    runs the handler, which only this module makes: nothing a client sends can imitate it."""
    return isinstance(handler.server, Link)


def stretch(password, fingerprint):
    """What a machine keeps of the network password: slow to guess, and worth nothing with another host."""
    return hashlib.scrypt(password.encode(), salt=b"moawee " + fingerprint.encode(), n=2 ** 14, r=8, p=1,
                          dklen=32).hex()


def secret(stretched, code):
    """The secret of one pairing: the network password if there is one, and the code if there is one.
    The fingerprint of the host is in it, so a machine that poses as the host cannot use the proof."""
    return hmac.new(bytes.fromhex(stretched), re.sub(r"[^0-9A-Z]", "", code.upper()).encode(), "sha256").digest()


def proof(of, side, *said):
    """Proves the secret without saying it, for one side and for what goes with it."""
    return hmac.new(of, json.dumps([side, *said]).encode(), "sha256").hexdigest()


def own_key(password, salt):
    """What a machine keeps of its own password, the one a host must know to take it."""
    return hashlib.scrypt(password.encode(), salt=b"moawee adoption " + bytes.fromhex(salt), n=2 ** 14, r=8, p=1,
                          dklen=32).hex()


def adopting(own, fingerprint):
    """The secret between a machine that may be taken and one host: the fingerprint of that host is in it."""
    return hmac.new(bytes.fromhex(own), b"adoption " + fingerprint.encode(), "sha256").digest()


def heard_as(badge):
    """The id under which one host hears a machine that may be taken. The machine gives the badge behind it to
    that host, on an encrypted line: whoever only heard the id cannot come in its place. Each host has its own
    (Network.badge_for), so a false host is shown nothing that another one would accept."""
    return hashlib.sha256(str(badge).encode("utf-8", "replace")).hexdigest()[:32]


def same(one, other):
    return isinstance(one, str) and hmac.compare_digest(one.encode("utf-8", "replace"), other.encode())


def shown(name):
    """A name heard from a machine nobody knows yet, fit to be shown."""
    return "".join(sign for sign in str(name)[:60] if sign.isprintable())


def new_code():
    signs = "".join(secrets.choice(ALPHABET) for _ in range(12))  # 60 bits
    return "-".join(signs[i:i + 4] for i in range(0, 12, 4))


def short_name(name, taken):
    """An id made from a display name, unique: « My phone » -> my-phone, then my-phone-2."""
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:28] or "node"
    return next(ident for ident in (base, *(f"{base}-{n}" for n in range(2, 10_000))) if ident not in taken)


def split_address(given):
    """(host, port) of an address typed by hand, with or without its port."""
    try:
        parts = urlsplit("//" + given.strip().rpartition("://")[2])
        if parts.hostname and parts.port != 0 and not (parts.path.strip("/") or parts.username):
            return parts.hostname, parts.port or PORT
    except (AttributeError, ValueError):
        pass
    raise Error(400, "invalid_body", "« address » is where the host answers, such as 192.168.1.40 or "
                f"192.168.1.40:{PORT}")


def cards_of(models):
    """A node's models by name, as its own /v1/models gives them, without what is only true on it."""
    kept = {}
    for model in models if isinstance(models, list) else ():
        channels = model.get("channels") if isinstance(model, dict) else None
        # The role entries of version 1 have no channels: they stand for models that are listed too.
        if (isinstance(channels, list) and all(isinstance(c, str) for c in channels) and model.get("installed")
                and isinstance(model.get("id"), str) and 0 < len(model["id"]) <= 200 and len(kept) < MAX_MODELS):
            kept[model["id"]] = {field: value for field, value in model.items()
                                 if field not in ("active", "locked", "warm")}
    return kept


# ---------------------------------------------------------------- the host

def order_of(one):
    """The nodes that serve an assigned model, in the order they are asked."""
    return [one["node"], *one.get("then", ())]


def assignment(order, fallback):
    return {"node": order[0], "fallback": fallback, **({"then": order[1:]} if order[1:] else {})}


def remaining(assigned, nodes):
    """The assignments without the nodes that are no longer there: the next one of a model comes first."""
    left = {model: ([ident for ident in order_of(one) if ident in nodes], one["fallback"] is True)
            for model, one in assigned.items()}
    return {model: assignment(*kept) for model, kept in left.items() if kept[0]}


def speaks(card, voice="", language=""):
    """Can a node's model read a text with this voice, or in this language? What lists no voice is not judged."""
    voices = card.get("voices")
    if not isinstance(voices, dict) or not voices:
        return True
    if voice:
        return voice in voices
    return not language or any(isinstance(one, dict) and one.get("language") == language for one in voices.values())


def holds(line):
    """Is an idle line still open? A node says nothing on it: something to read is its end."""
    try:
        return not select.select([line], [], [], 0)[0]
    except (OSError, ValueError):
        return False


def comes_from(line):
    """The address at the other end of a line."""
    try:
        return line.getpeername()[0]
    except OSError:
        return None


def await_answer(line, timeout):
    """Waits for the first bytes of an answer. Windows does not wake a read whose line is cut by another
    thread: this looks every second whether it was."""
    end = time.monotonic() + timeout
    while not select.select([line], [], [], min(1, max(0, end - time.monotonic())))[0]:
        if time.monotonic() >= end:
            raise socket.timeout("no answer in time")
    if line.fileno() < 0:
        raise ConnectionError("its line was cut")


class Node:
    """A paired node: what is kept of it, and its state now."""

    def __init__(self, ident, name, sha256, joined, models=None):
        self.id, self.name, self.sha256, self.joined = ident, name, sha256, joined
        self.models = models or {}   # kept, so that its models are known by name while it is away
        self.capabilities = {}
        self.seen = None             # when it last gave a sign of life
        self.rtt_ms = None
        self.unsaved = False         # its models changed and the file does not say so yet
        self.out = False             # it failed a request: replaced where it can be, until its next sign of life
        self.gone = False            # its lines all closed, as when it stops: away before its silence says so
        self.idle = collections.deque()
        self.busy = {}               # line -> (since when, may the request be taken back)
        self.quick = False           # it gives signs of life every WORKING seconds while it works

    @property
    def online(self):
        return self.seen is not None and time.monotonic() - self.seen < AWAY

    @property
    def present(self):
        return self.online and not self.gone

    @property
    def entry(self):
        """The node as the gateway handles whatever serves a model elsewhere."""
        return {"id": self.id, "name": self.name, "node": True}

    def stored(self):
        return {"id": self.id, "name": self.name, "sha256": self.sha256, "joined": self.joined,
                "models": list(self.models.values())}

    def card(self):
        return {"id": self.id, "name": self.name, "status": "online" if self.present else "offline",
                "joined": self.joined, "rtt_ms": self.rtt_ms if self.present else None,
                "last_seen_s": None if self.seen is None else round(time.monotonic() - self.seen),
                "requests": len(self.busy), "capabilities": self.capabilities,
                "models": list(self.models.values())}


class Answer(connections.Answer):
    """A node's open answer. Its line is given back once everything is read, and closed otherwise:
    that is what stops the node's model when the client leaves."""

    def __init__(self, host, node, line, response):
        super().__init__(node.entry, response)
        self.host, self.node, self.line = host, node, line

    def __exit__(self, *error):
        whole = self.response.isclosed() and not self.response.will_close
        self.response.close()
        self.host.release(self.node, self.line, whole)

    def guarded(self, read, *arguments):
        try:
            return read(*arguments)
        except (OSError, ValueError, http.client.HTTPException) as error:
            raise lost(self.node, error) from None


def failed(node, http, code, message):
    """A node that did not do its work, as opposed to one that refused it: another may do it instead."""
    error = Error(http, code, message)
    error.node = node.id
    return error


def lost(node, error):
    return failed(node, 502, "node_lost", f"{node.name} stopped answering ({str(error) or type(error).__name__})")


class Host:
    """The nodes of a host, kept in a JSON file, and their lines. It offers the gateway what
    connections.Connections does: a node's models are served elsewhere, like a connection's."""

    def __init__(self, network):
        self.network, self.path = network, network.folder / "nodes.json"
        self.changed = threading.Condition(threading.RLock())
        self.nodes = {}
        self.assigned = {}   # model -> {"node", "fallback"[, "then"]}: where the user put it, and who comes next
        self.codes = []      # (secret, when it ends, name) of each code not used yet: never on the disk
        self.wrong = {}      # address -> when each of its last wrong codes or passwords came
        self.asking = {}     # nonce -> a node that proved the network password and waits for a click
        self.heard = {}      # (address, id) -> a machine looking for a host at home
        self.invited = {}    # id -> a machine the administrator takes, until it joins
        self.stopped = threading.Event()
        self.read()
        self.server = tls.Server((network.address, network.port), self.handler(), network.folder)
        self.fingerprint = self.server.fingerprint
        for work in (self.server.serve_forever, self.watch, self.be_found):
            threading.Thread(target=work, daemon=True).start()

    def close(self):
        self.stopped.set()
        self.server.shutdown()
        self.server.server_close()
        for node in list(self.nodes.values()):
            self.cut(node)

    # --- the file

    def read(self):
        try:
            whole = json.loads(self.path.read_text(encoding="utf-8"))
            for kept in whole["nodes"]:
                self.nodes[kept["id"]] = Node(kept["id"], kept["name"], kept["sha256"], kept["joined"],
                                              cards_of(kept["models"]))
            self.assigned = remaining({one["model"]: one for one in whole.get("assigned", [])}, self.nodes)
        except FileNotFoundError:
            pass
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
            print(f"nodes file {self.path} not read ({type(error).__name__}: {error}): its nodes are refused",
                  flush=True)

    def save(self, nodes, assigned=None):
        assigned = remaining(self.assigned if assigned is None else assigned, nodes)
        try:
            keys.write_private(self.path, {"nodes": [node.stored() for node in nodes.values()],
                                           "assigned": [dict(one, model=model) for model, one in assigned.items()]})
        except OSError as error:
            raise Error(500, "nodes_not_saved", f"the nodes file {self.path} cannot be written ({error})") from None
        self.nodes, self.assigned = nodes, assigned

    # --- pairing

    def code(self, data):
        """A new pairing code. Only the secret made from it is kept, for ten minutes."""
        name = keys.label(data["name"], "which machine the code is for") if data.get("name") else None
        code = new_code()
        self.network.spec()  # known from now on: a machine that joins does not wait for it
        with self.changed:
            self.codes = [kept for kept in self.codes if kept[1] > time.monotonic()][-9:]
            self.codes.append((secret(self.network.password(self.fingerprint), code),
                               time.monotonic() + CODE_LIFE, name))
        return {"code": code, "expires_in_s": CODE_LIFE, "port": self.network.port, "fingerprint": self.fingerprint,
                "password": self.network.has_password}

    def join(self, data, address=None):
        """(status, answer) for a machine that wants in. It proves a code, which works once, or, when the
        host has a network password, that password alone: then it waits for the administrator's click.
        `address`: where it calls from. One that is often wrong is guessing, and is no longer heard."""
        nonce, given, name = data.get("nonce"), data.get("proof"), keys.label(data.get("name"), "which machine this is")
        if not isinstance(nonce, str) or not 16 <= len(nonce) <= 128:
            raise Error(400, "invalid_body", "« nonce » is a random text of 16 signs at least")
        with self.changed:
            now = time.monotonic()
            self.codes = [kept for kept in self.codes if kept[1] > now]
            self.asking = {n: a for n, a in self.asking.items() if now - a["at"] < AWAY}
            self.patient(address)
            used = next((kept for kept in self.codes if same(given, proof(kept[0], "node", nonce, name))), None)
            of = used[0] if used else None
            if not used and self.network.has_password:
                alone = secret(self.network.password(self.fingerprint), "")
                of = alone if same(given, proof(alone, "node", nonce, name)) else None
            invited = None if of else self.invited.get(heard_as(data.get("adoption")))
            if invited and same(given, proof(invited["of"], "node", nonce, name)):
                of = invited["of"]
            if not of:
                self.wrong.setdefault(address, []).append(now)
                raise Error(403, "pairing_refused", "this code is wrong, already used or older than ten minutes, "
                            "or the network password is missing or wrong")
            spec = self.network.spec()
            said = data.get("capabilities") if isinstance(data.get("capabilities"), dict) else {}
            if said.get("spec") != spec:
                raise Error(409, "spec_mismatch", f"this host speaks version {spec} of the "
                            f"interface and {name} version {said.get('spec')}: update the older one")
            if not used and not invited:
                waiting = self.asking.setdefault(nonce, {"name": name, "accepted": False, "capabilities": said})
                waiting["at"] = now
                if not waiting["accepted"]:
                    return 202, {"status": "asking"}
            name = used and used[2] or name
            key = keys.make(keys.NODE)
            node = Node(short_name(name, self.nodes), name, keys.digest(key), time.strftime("%Y-%m-%d"),
                        cards_of(data.get("models")))
            node.capabilities, node.seen = said, now
            self.save(dict(self.nodes, **{node.id: node}))
            if used:
                self.codes.remove(used)
            self.asking.pop(nonce, None)
            if invited:
                self.heard = {of: one for of, one in self.heard.items() if one["id"] != heard_as(data["adoption"])}
                del self.invited[heard_as(data["adoption"])]  # once, even before the click has ended
                invited["node"] = node.id
                self.changed.notify_all()
        print(f"network: {node.name} is paired", flush=True)
        return 200, {"node": node.id, "name": node.name, "key": key, "status": "online", "heartbeat_s": BEAT,
                     "proof": proof(of, "host", nonce, node.id, key)}

    def patient(self, address):
        """Refuses an address that was often wrong lately: it is guessing."""
        now = time.monotonic()
        self.wrong = {a: left for a, times in self.wrong.items() if (left := [at for at in times if now - at < CODE_LIFE])}
        if len(self.wrong.get(address, ())) >= TRIES:
            raise Error(429, "too_many_tries", "too many wrong codes or passwords came from this machine: "
                        "wait ten minutes")

    def invite(self, data, address=None):
        """For the machine the administrator takes, and it alone: the proof that this host may take it. It
        answers « refused » when that is not its password."""
        nonce = data.get("nonce")
        with self.changed:
            self.patient(address)
            mine = self.invited.get(heard_as(data.get("adoption")))
            if not mine or not isinstance(nonce, str) or not 16 <= len(nonce) <= 128:
                self.wrong.setdefault(address, []).append(time.monotonic())
                raise Error(403, "not_invited", "this host does not take this machine now")
            if data.get("refused") is True:
                mine["wrong"] = True
                self.changed.notify_all()
                return {"refused": True}
            return {"proof": proof(mine["of"], "invite", nonce, self.fingerprint)}

    def accept(self, ident, data=None):
        """One click for a machine that proved the network password, or that lets a host take it."""
        with self.changed:
            for nonce, waiting in self.asking.items():
                if nonce[:12] == ident:
                    waiting["accepted"] = True  # it asks again within seconds, and gets its key then
                    return {"accepted": waiting["name"]}
            found = next((one for one in self.heard.values() if one["id"] == ident and one["adoption"]
                          and time.monotonic() - one["at"] < AWAY), None)
        if not found:
            raise Error(404, "node_not_found", "no machine is waiting under this name")
        return self.adopt(dict(found), (data or {}).get("password") or "")

    def adopt(self, found, password):
        """Takes a machine heard at home that allows it. The answer to its next question says that this host
        wants it. It calls, checks that the host knows its password, then joins as it would with a code."""
        name, ident = found["name"], found["id"]
        if found["adoption"] == "password" and not (password and isinstance(password, str)):
            raise Error(400, "password_needed", f"{name} asks for its own password")
        self.network.spec()
        of = adopting(own_key(password if found["adoption"] == "password" else "", found["salt"]), self.fingerprint)
        mine = {"of": of, "wrong": False, "node": None}
        end = time.monotonic() + ANSWERED
        with self.changed:
            self.invited[ident] = mine
            try:
                while not (mine["node"] or mine["wrong"]) and time.monotonic() < end:
                    self.changed.wait(end - time.monotonic())
            finally:
                if self.invited.get(ident) is mine:
                    del self.invited[ident]
            if mine["node"]:
                return {"accepted": self.get(mine["node"]).name, "node": mine["node"]}
        if mine["wrong"]:
            raise Error(403, "wrong_password", f"{name} refused: this is not its password")
        raise Error(504, "node_offline", f"{name} did not join in {ANSWERED} s: it was switched off, or it no longer "
                                         "lets a machine take it")

    def answer_to(self, said, address):
        """Notes a machine that looks for a host, and gives what to add to the answer: that this host wants it,
        when the administrator asked for it. Anybody may hear it: it proves nothing, and nothing is proved here."""
        ident = said.get("id") if re.fullmatch(r"[0-9a-f]{32}", str(said.get("id"))) else ""
        if said.get("adoption") and not ident:
            return {}  # it says its id for this host next, now that it knows which one answers
        takes = (said.get("adoption") if ident and said.get("adoption") in ADOPTIONS[1:]
                 and re.fullmatch(r"[0-9a-f]{32}", str(said.get("salt"))) else None)
        with self.changed:
            if len(self.heard) >= 50 and (address, ident) not in self.heard:
                self.heard.pop(min(self.heard, key=lambda one: self.heard[one]["at"]))
            self.heard[address, ident] = {"name": shown(said.get("name")), "at": time.monotonic(), "id": ident,
                                          "address": address, "adoption": takes, "salt": said.get("salt") if takes else None}
            return {"wants": True} if takes and ident in self.invited else {}

    def known(self, headers):
        """The node a request's key belongs to."""
        sha = keys.digest(keys.bearer(headers))
        for node in list(self.nodes.values()):
            if hmac.compare_digest(node.sha256, sha):
                return node
        raise Error(401, "invalid_api_key", "missing or wrong key")

    def beat(self, node, data, address=None):
        """A sign of life: what the node says of itself now. `fresh`: it had to call again, and its idle
        lines are worth nothing. When it calls from another address, those in use lead nowhere either."""
        rtt = data.get("rtt_ms")
        with self.changed:
            if self.nodes.get(node.id) is not node:  # revoked meanwhile
                raise Error(401, "invalid_api_key", "missing or wrong key")
            if data.get("fresh") is True:
                for line in [*node.idle, *(line for line in node.busy if address and comes_from(line) != address)]:
                    tls.cut(line)
                node.idle.clear()
            node.out, node.gone, node.quick = False, False, data.get("quick") is True
            node.seen, node.rtt_ms = time.monotonic(), rtt if isinstance(rtt, (int, float)) else None
            if isinstance(data.get("capabilities"), dict):
                node.capabilities = data["capabilities"]
            if isinstance(data.get("models"), list):
                before, node.models = node.models, cards_of(data["models"])
                if {n: m["channels"] for n, m in before.items()} != {n: m["channels"] for n, m in node.models.items()}:
                    node.unsaved = True  # only a change of models is worth a write
                if node.unsaved:
                    try:
                        self.save(self.nodes)
                        node.unsaved = False
                    except Error as error:
                        print(f"echec : {error.message}", flush=True)
            self.changed.notify_all()
        return {"status": "online", "heartbeat_s": BEAT}

    # --- lines

    def keep(self, node, line):
        """A new line of a node, ready for a request."""
        with self.changed:
            if self.nodes.get(node.id) is node and len(node.idle) + len(node.busy) < MOST_LINES + LINES:
                node.idle.append(line)
                node.gone = False
                return self.changed.notify_all()
        tls.cut(line)

    def prune(self, node):
        """Drops the idle lines that the node has closed. When that was all it had, it has stopped."""
        dead = [line for line in node.idle if not holds(line)]
        for line in dead:
            node.idle.remove(line)
            tls.cut(line)
        if dead:
            self.left_with_nothing(node)

    def left_with_nothing(self, node):
        if not node.idle and not node.busy:
            node.gone = True
            self.changed.notify_all()  # who waits for a line may go elsewhere

    def take(self, node, again=False):
        """An idle line that still holds, waiting a little for one when all are busy."""
        end = time.monotonic() + WAIT_LINE
        with self.changed:
            while node.online and self.nodes.get(node.id) is node:
                self.prune(node)
                if node.idle:
                    line = node.idle.popleft()
                    node.busy[line] = (time.monotonic(), again)
                    return line
                if again and node.gone:  # it has stopped, and another can do it: nothing to wait for
                    break
                left = end - time.monotonic()
                if left <= 0:
                    if node.gone:  # it left, and did not come back in the meantime
                        break
                    raise failed(node, 503, "node_offline", f"{node.name} is paired but opened no line in {WAIT_LINE} s: "
                                 "it is busy, or the network between them is failing")
                self.changed.wait(left)
        raise self.away(node)

    def there(self, node):
        """A request can be sent to this node now: one that has just stopped is known by its lines."""
        with self.changed:
            self.prune(node)
            return node.online and not node.out and bool(node.idle or node.busy)

    def replaced(self, error):
        """After a request failed on a node: may the gateway do it again, elsewhere this time?"""
        node = self.nodes.get(getattr(error, "node", None))
        if not node or not any(node.id in order_of(one) and one["fallback"] for one in list(self.assigned.values())):
            return False
        node.out = True
        return True

    def release(self, node, line, whole):
        with self.changed:
            held = line in node.busy
            node.busy.pop(line, None)
            if whole and held:
                node.idle.append(line)
                return self.changed.notify_all()
            if held:
                self.left_with_nothing(node)
        tls.cut(line)

    @staticmethod
    def cut(node):
        """Closes the lines of a node. A request that waits on one fails at once instead of waiting."""
        for line in [*node.idle, *node.busy]:
            tls.cut(line)
        node.idle.clear()

    @staticmethod
    def away(node):
        since = "" if node.seen is None else f", last heard {round(time.monotonic() - node.seen)} s ago"
        return failed(node, 503, "node_offline", f"{node.name} is not connected{since}")

    def absent(self, channel):
        """Nothing serves a channel now: raises the reason when that is a node that is away."""
        able = [node for node in list(self.nodes.values())
                if any(channel in model["channels"] for model in node.models.values())]
        if able and not any(node.online and not node.out for node in able):
            raise self.away(max(able, key=lambda node: node.seen or 0))

    def watch(self):
        """A machine that falls asleep or loses its network says nothing: its silence is what tells."""
        while not self.stopped.wait(min(1, SILENT / 4)):
            now = time.monotonic()
            with self.changed:
                for node in self.nodes.values():
                    self.prune(node)
                    if not node.online and (node.idle or node.busy):
                        self.cut(node)
                    for line, (since, again) in list(node.busy.items()) if node.quick else ():
                        if again and now - max(since, node.seen) > SILENT:  # someone waits, and another can do it
                            tls.cut(line)

    def ask(self, node, method, path, body=None, mime="application/json", timeout=connections.SHORT,
            again=False):
        """Sends a node a request on one of its lines, and returns its open answer. `again`: the request can
        be done elsewhere, so a node that falls silent before it answers is not waited for."""
        started = time.monotonic()
        while True:
            line = self.take(node, again)
            try:
                client = http.client.HTTPConnection("node")
                client.auto_open, client.sock = 0, line  # this line or nothing
                line.settimeout(timeout)
                client.request(method, path, body, {"Content-Type": mime} if body is not None else {})
                await_answer(line, timeout)
                response = client.getresponse()
                break
            except (OSError, ValueError, http.client.HTTPException) as error:
                self.release(node, line, False)
                # A line that closed as it was taken: nothing was done with the request, another serves it.
                if isinstance(error, socket.timeout) or time.monotonic() - started > 1:
                    raise (lost(node, error) if node.online else self.away(node)) from None
        with self.changed:
            if line in node.busy:  # it answers: from now on the client has a part of it
                node.busy[line] = (started, False)
        answer = Answer(self, node, line, response)
        if response.status < 400:
            return answer
        with answer:  # a node is a MoaWee: its refusals are already said as they should be
            try:
                said = json.loads(answer.read())["error"]
                error = Error(response.status, str(said["code"]), str(said["message"]), said.get("type"))
                # Its engine did not do the work, as when the machine is being stopped: that is no refusal.
                if response.status in (502, 503) and said["code"] in ("service_error", "service_unavailable"):
                    error.node = node.id
            except (ValueError, LookupError, TypeError, AttributeError):
                error = Error(502, "node_lost", f"{node.name} answered HTTP {response.status}")
        raise error

    # --- what connections.Connections offers, for the gateway

    def all(self):
        return self.nodes

    def find(self, name, voice="", language=""):
        """(node, its model's name) for a name as clients give it, on a node that is there if one is."""
        name = str(name).strip().lower()
        placed = self.placed(name, voice, language)
        if placed:
            return placed
        found = [(node, model) for node in list(self.nodes.values()) for model in node.models if model.lower() == name]
        found.sort(key=lambda one: (not one[0].online, one[0].out, not speaks(one[0].models[one[1]], voice, language),
                                    one[0].models[one[1]].get("loaded") is not True))
        return (found[0][0].entry, found[0][1]) if found else None

    def placed(self, name, voice="", language=""):
        """(node, its model's name) when the user put a model on nodes: the first of them that can answer
        serves it, even when the host has the model too. A node without the voice asked for, or without one
        for the language, is passed over: nothing failed there. None: not assigned, or none of its nodes can
        answer and another machine may."""
        for model, one in list(self.assigned.items()):
            if model.lower() != str(name).strip().lower():
                continue
            nodes = [self.nodes[ident] for ident in order_of(one) if ident in self.nodes]
            if nodes and not one["fallback"]:  # this node or nothing
                if not speaks(nodes[0].models.get(model, {}), voice, language):
                    raise Error(503, "service_unavailable", f"{nodes[0].name} has no voice « {voice or language} », and "
                                "no other machine may take over")
                return dict(nodes[0].entry, again=False), model
            for node in nodes:
                card = node.models.get(model, {})  # without a channel, its owner closed the one it served there
                if card.get("channels") and speaks(card, voice, language) and self.there(node):
                    return dict(node.entry, again=True), model
        return None

    def listed(self, channel=None):
        """(node, model entry, its channels) for each model of the nodes that are there, once each."""
        found, given = [], set()
        for node in sorted(list(self.nodes.values()), key=lambda node: node.id):
            for name, card in node.models.items() if node.online and not node.out else ():
                if name not in given and card["channels"] and (channel is None or channel in card["channels"]):
                    given.add(name)
                    loaded = card.get("loaded")
                    found.append((node.entry, {"id": name, "loaded": loaded if type(loaded) is bool else None,
                                               "card": card}, card["channels"]))
        return found

    def channels_of(self, entry, model):
        node = self.nodes.get(entry["id"])
        return node.models.get(model, {}).get("channels", []) if node else []

    def loaded(self, entry, model):
        node = self.nodes.get(entry["id"])
        return bool(node and node.online and node.models.get(model, {}).get("loaded") is True)

    def lists(self, entry, model):
        node = self.get(entry["id"])
        if not node.online:
            raise self.away(node)
        return model in node.models

    def open(self, entry, path, body=None, mime="application/json", timeout=connections.SHORT, root=None):
        return self.ask(self.get(entry["id"]), "GET" if body is None else "POST", "/v1" + path, body, mime, timeout,
                        again=entry.get("again", False))

    # --- administration

    def get(self, ident):
        node = self.nodes.get(ident)
        if not node:
            raise Error(404, "node_not_found", f"this host has no node « {ident} »")
        return node

    def cards(self):
        """Every node, then the machines that ask to join and those only heard at home."""
        now = time.monotonic()
        with self.changed:
            asking = [{"id": nonce[:12], "name": waiting["name"], "status": "asking",
                       "capabilities": waiting["capabilities"]}
                      for nonce, waiting in self.asking.items() if now - waiting["at"] < AWAY]
            # One that may be taken says so every few seconds, one that was only looked for once does not.
            heard = [{"id": one["id"] or None, "name": one["name"], "address": one["address"], "status": "detected",
                      "adoption": one["adoption"], "last_seen_s": round(now - one["at"])}
                     for one in self.heard.values() if now - one["at"] < (3 * ASK_AGAIN if one["adoption"] else CODE_LIFE)]
            return {"nodes": [node.card() for node in self.nodes.values()], "asking": asking, "detected": heard}

    def rename(self, ident, data):
        with self.changed:
            node, before = self.get(ident), self.get(ident).name
            node.name = keys.label(data.get("name"), "how to show the node")
            try:
                self.save(self.nodes)
            except Error:
                node.name = before
                raise
            return node.card()

    def set_channel(self, ident, channel, data):
        """A channel's states and model on a node. The node decides, and its answer comes back as it is,
        refusals included."""
        node = self.get(ident)
        with self.ask(node, "PUT", "/moawee/v1/channels/" + quote(channel, safe=""), json.dumps(data).encode(),
                      timeout=LOADING) as answer:
            try:
                said = json.loads(answer.read())
            except ValueError:
                raise Error(502, "node_lost", f"{node.name} did not answer in JSON") from None
        with self.changed:  # known now, without waiting for its next sign of life
            channels = node.capabilities.get("channels")
            if isinstance(channels, dict) and channel in channels and isinstance(said, dict) and "model" in said:
                node.capabilities = dict(node.capabilities, channels=dict(channels, **{channel: {
                    field: value for field, value in said.items() if field != "warnings"}}))
        return said

    def placement(self):
        return {"assigned": [dict(one, model=model) for model, one in self.assigned.items()]}

    def place(self, data):
        """Puts models on nodes. The whole list is given; a model that is not in it is served as if there
        were no choice. Each node loads what it receives and keeps it in memory, or refuses, and then
        nothing changes on the host. Those that come next load it at the first request they get: only the
        first one holds its memory for it."""
        wanted, held, before = {}, set(), self.assigned
        if not isinstance(data.get("assigned"), list) or set(data) != {"assigned"}:
            raise Error(400, "invalid_body", "expected: « assigned », a list of « model », « node », « fallback », "
                                             "« then »")
        for one in data["assigned"]:
            if (not isinstance(one, dict) or not isinstance(one.get("model"), str) or not isinstance(one.get("node"), str)
                    or type(one.get("fallback", False)) is not bool or one["model"] in wanted):
                raise Error(400, "invalid_body", "each model is given once, with « model », « node », and "
                                                 "« fallback » true or false")
            then, known = one.get("then"), before.get(one["model"])
            if then is not None and (not isinstance(then, list) or not all(isinstance(ident, str) for ident in then)
                                     or len({one["node"], *then}) != 1 + len(then)):
                raise Error(400, "invalid_body", "« then » is the list of the nodes that come next, each one once")
            # Not said: what the user chose for this model before, else another machine takes over.
            fallback = one.get("fallback", known["fallback"] if known else True)
            if then and not fallback:
                raise Error(400, "invalid_body", "« then » needs « fallback »: without it, no other machine takes over")
            for ident in (one["node"], *(then or ())):
                # One that was already next and lost the model is only passed over: it blocks no other choice.
                if one["model"] not in self.get(ident).models and not (known and ident in known.get("then", ())):
                    raise Error(404, "model_not_found", f"{self.get(ident).name} has no model « {one['model']} »")
            if then is None and known and fallback:
                then = [ident for ident in order_of(known) if ident != one["node"] and ident != known["node"]]
            node = self.get(one["node"])
            card = node.models.get(one["model"], {})
            for channel in () if card.get("connection") else card.get("channels", ()):
                if (node.id, channel) in held:
                    raise Error(400, "invalid_body", f"{node.name} keeps one model per channel: two are given for {channel}")
                held.add((node.id, channel))
            wanted[one["model"]] = assignment([node.id, *(then or ())], fallback)
        for model, one in wanted.items():
            if before.get(model, {}).get("node") != one["node"]:
                self.hold(one["node"], model, True)
        with self.changed:
            self.save(self.nodes, wanted)
        for model, one in before.items():
            if one["node"] in self.nodes and wanted.get(model, {}).get("node") != one["node"]:
                try:
                    self.hold(one["node"], model, False)
                except Error as error:  # the choice is made all the same: that node only keeps a model for nothing
                    print(f"network: {error.message}", flush=True)
        return self.placement()

    def hold(self, ident, model, warm):
        """A node keeps a model in memory, or no longer does. What its own connections serve is not its to hold."""
        node = self.get(ident)
        card = node.models.get(model, {})
        for channel in () if card.get("connection") else card.get("channels", ()):
            now = (node.capabilities.get("channels") or {}).get(channel) or {}
            if warm and now.get("model") != model:  # a channel keeps one model in memory, its active one
                self.set_channel(ident, channel, {"model": model})
            self.set_channel(ident, channel, {"warm": warm})

    def revoke(self, ident):
        """Its key stops working and its lines are cut: at once, and nobody else is concerned."""
        with self.changed:
            node = self.get(ident)
            self.save({other: kept for other, kept in self.nodes.items() if other != ident})
            self.cut(node)
            self.changed.notify_all()
        return {"revoked": ident}

    # --- the encrypted port

    def handler(self):
        """What answers on the encrypted port: the nodes' routes, and nothing else."""
        host = self

        class Door(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = tls.STRANGER
            disable_nagle_algorithm = True

            def log_message(self, *args):
                pass

            def version_string(self):
                return "MoaWee"

            def body(self):
                try:
                    size = int(self.headers.get("Content-Length", ""))
                except ValueError:
                    size = 0
                if not 0 < size <= MAX_BODY:
                    raise Error(413, "body_too_large", "a JSON body is expected, not too long")
                try:
                    data = json.loads(self.rfile.read(size))
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    raise Error(400, "invalid_body", "a JSON object is expected")
                return data

            def give(self, status, answer):
                answer = json.dumps(answer).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(answer)))
                if self.close_connection:
                    self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(answer)

            def do_POST(self):
                if host.stopped.is_set():  # no longer a host: a node that is still connected finds out
                    return tls.cut(self.connection)
                try:
                    if self.path == "/moawee/v1/link/join":  # this one and the next need no key
                        return self.give(*host.join(self.body(), self.client_address[0]))
                    if self.path == "/moawee/v1/link/adopt":
                        return self.give(200, host.invite(self.body(), self.client_address[0]))
                    node = host.known(self.headers)
                    self.server.known(self.connection)
                    self.connection.settimeout(60)
                    if self.path == "/moawee/v1/link/heartbeat":
                        return self.give(200, host.beat(node, self.body(), self.client_address[0]))
                    if self.path == "/moawee/v1/link/leave":
                        return self.give(200, host.revoke(node.id))
                    if self.path != "/moawee/v1/link/line":
                        raise Error(404, "not_found", "unknown path")
                    self.send_response(101)
                    self.send_header("Connection", "Upgrade")
                    self.send_header("Upgrade", "moawee-line")
                    self.end_headers()
                    self.close_connection = True
                    self.connection.kept = lambda line: host.keep(node, line)
                except Error as error:
                    self.refuse(error)
                except Exception as error:  # an unexpected request must not go without an answer
                    print(f"echec : {type(error).__name__}: {error}", flush=True)
                    self.refuse(Error(500, "internal_error", "internal error"))

            def refuse(self, error):
                self.close_connection = True  # the body may not have been read
                try:
                    self.give(error.http, {"error": error.body()})
                except OSError:
                    pass

            def do_GET(self):
                self.refuse(Error(401, "invalid_api_key", "missing or wrong key"))

            do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = do_GET
        return Door

    # --- being found at home

    def be_found(self):
        """Answers the machines that look for a host at home. Nothing secret is said, and being heard
        gives no right: only pairing does."""
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as door:
                door.bind((self.network.address, self.network.port))
                door.settimeout(1)
                while not self.stopped.is_set():
                    try:
                        question, address = door.recvfrom(2000)
                        said = json.loads(question)
                        if said.get("moawee") != "looking for a host" or not connections.is_local(address[0]):
                            continue
                        more = self.answer_to(said, address[0])
                        door.sendto(json.dumps({"moawee": "host", "name": self.network.name, "port": self.network.port,
                                                "fingerprint": self.fingerprint, **more}).encode(), address)
                    except (OSError, ValueError, AttributeError, RecursionError):  # silence, or nothing for us
                        pass
        except OSError as error:
            print(f"network: this host cannot be found by itself ({error}): nodes need its address", flush=True)


class Elsewhere:
    """The connections of a machine and its nodes, as one. A name both have is the connection's."""

    def __init__(self, relies, host):
        self.relies, self.host = relies, host

    def side(self, entry):
        return self.host if entry.get("node") else self.relies

    def all(self):
        return {**self.host.all(), **self.relies.all()}

    def find(self, name, voice="", language=""):
        return self.relies.find(name) or self.host.find(name, voice, language)

    def listed(self, channel=None):
        own = self.relies.listed(channel)
        given = {f"{connection['id']}/{model['id']}" for connection, model, _ in own}
        return own + [one for one in self.host.listed(channel) if one[1]["id"] not in given]

    def channels_of(self, entry, model):
        return self.side(entry).channels_of(entry, model)

    def loaded(self, entry, model):
        return self.side(entry).loaded(entry, model)

    def lists(self, entry, model):
        return self.side(entry).lists(entry, model)

    def open(self, entry, *arguments, **named):
        return self.side(entry).open(entry, *arguments, **named)


# ---------------------------------------------------------------- the node

def post(sock, path, data, key=None):
    """(status, JSON answer) of one request to a host, on an open connection that stays open."""
    client = http.client.HTTPConnection("host")
    client.auto_open, client.sock = 0, sock
    client.request("POST", path, json.dumps(data).encode(),
                   {"Content-Type": "application/json", **({"Authorization": "Bearer " + key} if key else {})})
    response = client.getresponse()
    answer = json.loads(response.read(MAX_BODY))
    if not isinstance(answer, dict):
        raise ValueError("not a MoaWee host")
    return response.status, answer


def look(name, port=PORT, seconds=1.5):
    """The hosts that answer at home, one per key."""
    found = {}
    for one in answers(name, port, seconds):
        found.setdefault(one["fingerprint"], one)
    return list(found.values())


def answers(name, port, seconds=1.5):
    """Every answer to « who is a host? », once each, in the order they came."""
    return list({(one["name"], one["address"], one["port"], one["fingerprint"]): one
                 for one in heard_at_home({"name": name}, port, seconds)}.values())


def everyone():
    """The addresses that reach every machine at home."""
    try:
        own = {found[4][0] for found in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)}
    except OSError:
        own = set()
    # Where the system does not say its addresses (a phone), the broadcast goes out by the default network.
    return {"255.255.255.255", *(address.rpartition(".")[0] + ".255" for address in own
                                 if connections.is_local(address) and not address.startswith("127."))}


def heard_at_home(said_too, port, seconds, id_for=None):
    """Asks « who is a host? » and gives the answers as they come. The question goes to every network of
    the machine. What is answered proves nothing: any device can give the name and the fingerprint of a host.
    `id_for`: gives the id to say to each host that answers, which is then asked again, alone."""
    question = json.dumps({"moawee": "looking for a host", **said_too}).encode()
    targets = everyone()
    count, met = 0, set()
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for target in targets:
            try:
                sock.sendto(question, (target, port))
            except OSError:
                pass
        end = time.monotonic() + seconds
        while time.monotonic() < end and count < 50:
            sock.settimeout(max(0.01, end - time.monotonic()))
            try:
                answer, address = sock.recvfrom(2000)
                said = json.loads(answer)
                if said.get("moawee") == "host" and re.fullmatch(r"[0-9a-f]{64}", str(said.get("fingerprint"))):
                    one = {"name": shown(said.get("name")), "address": address[0], "port": int(said["port"]),
                           "fingerprint": said["fingerprint"]}
                    wants = said.get("wants") is True
                    if id_for and (address, said["fingerprint"]) not in met:
                        met.add((address, said["fingerprint"]))
                        sock.sendto(json.dumps({"moawee": "looking for a host", **said_too,
                                                "id": id_for(said["fingerprint"])}).encode(), address)
                else:
                    continue
            except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
                continue
            count += 1
            yield dict(one, wants=True) if wants else one


class Link:
    """A node's side: its sign of life, and the lines on which its host's requests come in."""

    def __init__(self, network):
        self.network, self.host = network, dict(network.settings["host"])
        self.status, self.why = "connecting", None
        self.stopped = threading.Event()
        self.wake = threading.Event()    # something happened to a line: give a sign of life now
        self.again = threading.Event()   # a channel was changed: say it now, not in BEAT seconds
        self.lock = threading.Lock()
        self.open, self.ready = set(), set()  # every line, and those that wait for a request or are being opened
        self.calls = 0                   # how many times the host had to be called again
        self.work = 0                    # requests this machine is working on
        self.said = None                 # what the machine says of itself, read apart: an engine may be slow
        self.handler = self.answering(network.handler)
        for work in (self.describe, self.live):
            threading.Thread(target=work, daemon=True).start()

    def answering(self, handler):
        """The gateway's own handler, on a line: it tells when the line is taken, for another to be opened."""
        link = self

        class Line(handler):
            timeout = IDLE
            disable_nagle_algorithm = True

            def parse_request(self):
                self.taken = True
                link.take(self.connection)
                return super().parse_request()

            def handle_one_request(self):
                self.taken = False
                try:
                    super().handle_one_request()
                finally:
                    if self.taken and not link.give_back(self.connection):
                        self.close_connection = True
        return Line

    def take(self, line):
        with self.lock:
            self.ready.discard(line)
            self.work += 1
        self.wake.set()  # from now on, signs of life come more often: a client waits
        self.supply()

    def give_back(self, line):
        """A request is over: may its line serve again? Not if the host was called again meanwhile: the
        line may lead nowhere, and would wait in the place of a good one."""
        with self.lock:
            self.work -= 1
            good = line in self.open and line.calls == self.calls
            if good:
                self.ready.add(line)
            return good

    def supply(self):
        """Opens lines until enough of them wait."""
        while True:
            with self.lock:
                if self.stopped.is_set() or len(self.ready) >= LINES or len(self.open) >= MOST_LINES:
                    return
                place = object()
                self.open.add(place)
                self.ready.add(place)
            threading.Thread(target=self.line, args=(place,), daemon=True).start()

    def connect(self):
        return tls.connect(self.host["address"], self.host["port"], self.host["fingerprint"])

    def line(self, place):
        """One line, from its opening to its end."""
        sock, started = None, time.monotonic()
        try:
            sock = self.connect()
            sock.sendall(("POST /moawee/v1/link/line HTTP/1.1\r\nHost: host\r\nConnection: Upgrade\r\n"
                          f"Upgrade: moawee-line\r\nAuthorization: Bearer {self.host['key']}\r\n"
                          "Content-Length: 0\r\n\r\n").encode())
            head = b""  # sign by sign: what follows is already the host's first request
            while not head.endswith(b"\r\n\r\n") and len(head) < 4000:
                sign = sock.recv(1)
                if not sign:
                    raise ConnectionError("the host closed the line")
                head += sign
            if head.split(b" ")[1:2] != [b"101"]:
                raise ConnectionError("the host refused the line")
            with self.lock:
                if self.stopped.is_set():
                    raise ConnectionError("the node left its host")
                sock.calls = self.calls
                for lines in (self.open, self.ready):
                    lines.add(sock)
                    lines.discard(place)
            self.handler(sock, ("host", 0), self)
            tls.finish(sock)
        except Exception as error:  # whatever a line runs into, the next sign of life opens another
            if sock:
                tls.cut(sock)
            if not isinstance(error, (OSError, ValueError)):
                print(f"echec : line: {type(error).__name__}: {error}", flush=True)
        finally:
            with self.lock:
                self.open -= {place, sock}
                self.ready -= {place, sock}
            if time.monotonic() - started > 1:  # its end was not a refusal
                self.wake.set()  # a client that left, its age, or the host that stops: the answer will tell

    def cut(self, idle=False):
        """Closes the lines, or only those that wait for a request. They stop counting at once: on Windows
        a thread that reads one may not notice before IDLE."""
        with self.lock:
            lines = {line for line in (self.ready if idle else self.open) if isinstance(line, socket.socket)}
            self.open -= lines
            self.ready -= lines
        for line in lines:
            tls.cut(line)

    def stop(self):
        self.stopped.set()
        self.wake.set()
        self.again.set()
        self.cut()

    def describe(self):
        changed = False
        while not self.stopped.is_set():
            try:
                self.said = self.network.describe()
            except Exception as error:
                print(f"echec : profile: {type(error).__name__}: {error}", flush=True)
            if changed:
                self.wake.set()
            changed = self.again.wait(BEAT)
            self.again.clear()

    def live(self):
        """A sign of life every BEAT seconds, for ever. Without an answer the lines are given up, since a
        host that restarted knows none of them, and the host is looked for: its address may have changed."""
        sock, failed, rtt, fresh = None, 0, None, True
        while not self.stopped.is_set():
            if self.said is None:  # the first profile
                self.stopped.wait(0.1)
                continue
            try:
                if not sock:
                    sock, fresh = self.connect(), True
                started = time.monotonic()
                capabilities, models = self.said
                status, answer = post(sock, "/moawee/v1/link/heartbeat",
                                      {"capabilities": capabilities, "models": models, "rtt_ms": rtt, "quick": True,
                                       "fresh": fresh},
                                      self.host["key"])
                if status == 401:  # nothing opens by itself: the machine stays closed until it leaves
                    self.status, self.why = "revoked", "the host no longer accepts this machine"
                    print("network: the host revoked this machine", flush=True)
                    self.cut()
                    return tls.finish(sock)
                if status != 200:
                    raise ConnectionError(f"the host answered {status}")
                rtt = round((time.monotonic() - started) * 1000, 1)
                if self.status != "online":
                    print(f"network: connected to {self.host['name']}", flush=True)
                self.status, self.why, failed, fresh = "online", None, 0, False
                self.supply()
                self.wake.wait(min(BEAT, WORKING) if self.work else BEAT)
                self.wake.clear()
            except (OSError, ValueError, http.client.HTTPException) as error:
                if sock:
                    tls.cut(sock)
                sock, failed = None, failed + 1
                self.status, self.why = "unreachable", str(error) or type(error).__name__
                with self.lock:
                    self.calls += 1
                self.cut(idle=True)  # they went the same way as this connection
                if failed > 1:  # once, the requests in hand may still go through
                    self.cut()
                    self.search()
                self.stopped.wait(min(failed, BEAT))
        if sock:
            tls.finish(sock)

    def search(self):
        """The host may have another address. An answer is not enough, its fingerprint is no secret: the
        address is kept once the host's key was found there."""
        try:
            for found in answers(self.network.name, self.network.port):
                if found["fingerprint"] != self.host["fingerprint"] or (
                        (found["address"], found["port"]) == (self.host["address"], self.host["port"])):
                    continue
                try:
                    tls.finish(tls.connect(found["address"], found["port"], self.host["fingerprint"], timeout=3))
                except OSError:
                    continue
                self.host.update(address=found["address"], port=found["port"])
                return self.network.keep(host=dict(self.host))
        except (OSError, Error) as error:
            print(f"echec : {error}", flush=True)

    def leave(self):
        """Tells the host, if it answers, and stops."""
        self.stop()
        if self.status == "revoked":
            return
        try:
            sock = self.connect()
            try:
                post(sock, "/moawee/v1/link/leave", {"leave": True}, self.host["key"])
            finally:
                tls.finish(sock)
        except (OSError, ValueError, http.client.HTTPException):
            pass  # it will show the node as offline until it is revoked there

    def card(self):
        return {"name": self.host["name"], "address": self.host["address"], "port": self.host["port"],
                "node": self.host["node"], "status": self.status, "error": self.why}


# ---------------------------------------------------------------- the machine

class Network:
    """The place of this machine in the network: alone, a host, or a node."""

    def __init__(self, folder, handler, describe, shared_key=lambda: "", address="0.0.0.0", port=None):
        """`handler`: the gateway's request handler. `describe`: gives what the machine says of itself,
        (its capabilities, the list of its models). `shared_key`: gives MOAWEE_CLE, "" without one."""
        self.folder, self.handler, self.describe = Path(folder) / "network", handler, describe
        self.address, self.port = address, PORT if port is None else port
        self.path = self.folder / "network.json"
        self.keys = keys.Keys(self.folder / "keys.json", shared_key)
        self.lock = threading.RLock()
        self.host = self.link = None
        self.trying = None  # a pairing that waits for a click on the host
        self.offering = None  # set to stop the thread that says this machine may be taken
        self.badge = secrets.token_hex(16)  # never said: see badge_for(). A new one once a host took this machine
        self.settings, self.speaks = {}, None
        try:
            self.settings = dict(json.loads(self.path.read_text(encoding="utf-8")))
            self.role = self.settings.get("role", "standalone")
            if self.role not in ROLES or self.role == "node" and not all(
                    self.settings["host"].get(field) for field in ("address", "port", "fingerprint", "key")):
                raise ValueError("wrong role")
        except FileNotFoundError:
            self.role = "standalone"
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
            # It may have been a node, closed to everyone: it does not open because its file is damaged.
            sys.exit(f"the network file {self.path} cannot be read ({type(error).__name__}: {error}): repair it, "
                     "or delete it for a machine on its own")

    @property
    def name(self):
        given = re.sub(r"\.(local|lan|home|localdomain)$", "", socket.gethostname())
        return self.settings.get("name") or (given if given not in ("", "localhost") else "moawee")  # as on a phone

    @property
    def has_password(self):
        return bool(self.settings.get("password"))

    def password(self, fingerprint):
        """The stretched network password; without one, the same work on nothing."""
        return self.settings.get("password") or stretch("", fingerprint)

    def spec(self):
        """The version of the interface this machine speaks, asked once: its profile asks the engines."""
        if self.speaks is None:
            self.speaks = self.describe()[0].get("spec")
        return self.speaks

    def keep(self, **changes):
        """Writes the settings; None removes one."""
        with self.lock:
            settings = {field: value for field, value in dict(self.settings, **changes).items() if value is not None}
            try:
                keys.write_private(self.path, settings)
            except OSError as error:
                raise Error(500, "network_not_saved", f"{self.path} cannot be written ({error})") from None
            self.settings, self.role = settings, settings.get("role", "standalone")

    def start(self):
        """Takes the place kept in the settings, when the gateway starts. A host whose port cannot be
        opened serves alone rather than not at all, and says so."""
        try:
            if self.role == "host":
                self.host = self.be_host()
            elif self.role == "node":
                self.link = Link(self)
        except Error as error:
            print(f"network: {error.message}", flush=True)
        self.offer()

    def be_host(self):
        try:
            return Host(self)
        except OSError as error:
            raise Error(503, "port_unavailable",
                        f"the encrypted port {self.port} cannot be opened ({error})") from None

    def stop(self):
        with self.lock:
            if self.offering:
                self.offering.set()
            if self.host:
                self.host.close()
            if self.link:
                self.link.stop()
            self.host = self.link = None

    # --- what the gateway asks

    def check(self, handler, admin=False):
        """Lets a request through, or raises its refusal. A node answers its host and itself only."""
        if from_host(handler):
            return
        if self.role == "node" and not this_machine(handler):
            raise Error(403, "node_only", "this machine is a node: it serves its host only, ask the host")
        self.keys.check(handler.headers, admin)

    def elsewhere(self, relies):
        """The models served elsewhere: the connections alone, or with the nodes when there are some."""
        return Elsewhere(relies, self.host) if self.host and self.host.nodes else relies

    def placed(self, model, voice="", language=""):
        """What serves a model the user put on a node, as (node, model): see Host.placed."""
        return self.host.placed(model, voice, language) if self.host else None

    def replaced(self, error):
        """A node failed: may the request be done again without it? See Host.replaced."""
        return bool(self.host and self.host.replaced(error))

    def absent(self, channel):
        """For a machine that has no model of its own for a channel: see Host.absent."""
        if self.host:
            self.host.absent(channel)

    def changed(self):
        """A channel of this machine was changed: its host hears it now, not at the next look."""
        link = self.link
        if link:
            link.again.set()

    def about(self):
        if self.role == "host":
            return {"role": "host", "nodes": len(self.host.nodes) if self.host else 0}
        return {"role": "node"} if self.role == "node" else {}

    def route(self, method, path):
        """What answers one of MoaWee's routes about keys, nodes and the network, or None."""
        parts = [unquote(part) for part in path.strip("/").split("/")]
        if parts[:2] != ["moawee", "v1"]:
            return None
        parts = parts[2:]
        one = parts[1] if len(parts) > 1 else None
        found = {
            ("GET", "keys"): lambda data: self.keys.cards(),
            ("POST", "keys"): self.keys.add,
            ("DELETE", "keys", one): lambda data: self.keys.remove(one),
            ("GET", "network"): lambda data: self.card(),
            ("PUT", "network"): self.change,
            ("GET", "network", "hosts"): lambda data: {"hosts": look(self.name, self.port)},
            ("POST", "network", "join"): self.join,
            ("POST", "network", "leave"): lambda data: self.leave(),
            ("GET", "nodes"): lambda data: self.hosting().cards(),
            ("GET", "placement"): lambda data: self.hosting().placement(),
            ("PUT", "placement"): lambda data: self.hosting().place(data),
            ("POST", "nodes", "codes"): lambda data: self.become_host().code(data),
            ("PATCH", "nodes", one): lambda data: self.hosting().rename(one, data),
            ("DELETE", "nodes", one): lambda data: self.hosting().revoke(one),
            ("POST", "nodes", one, "accept"): lambda data: self.hosting().accept(one, data),
            ("PUT", "nodes", one, "channels", parts[-1]): lambda data: self.hosting().set_channel(one, parts[-1], data),
        }.get((method, *parts))
        if not found:
            return None

        def answer(handler):
            if not this_machine(handler):
                raise Error(403, "local_only", "keys and nodes are managed from the machine itself only: "
                                               "use its administration page")
            if handler.headers.get("Content-Length", "0").strip() == "0":
                data = {}
            else:
                data = handler.json()
            handler.corps_lu = True
            handler.envoyer(200, found(data))
        return answer

    # --- administration

    def card(self):
        return {"role": self.role, "name": self.name, "port": self.port, "has_password": self.has_password,
                "adoption": self.adoption,
                "fingerprint": self.host.fingerprint if self.host else None,
                "host": self.link.card() if self.link else None, "joining": self.trying}

    def hosting(self):
        if not self.host:
            raise Error(409, "not_a_host", "this machine is not a host" if self.role != "host" else
                        "this host could not open its encrypted port: see its log")
        return self.host

    def become_host(self):
        """The first pairing code makes a machine a host: its encrypted port opens then, not before."""
        with self.lock:
            if self.role == "node":
                raise Error(409, "already_a_node", "this machine is a node, and a node has no nodes: "
                                                   "let it leave its host first")
            if not self.host:
                host = self.be_host()
                try:
                    self.keep(role="host")
                except Error:
                    host.close()
                    raise
                self.host = host
            return self.host

    def change(self, data):
        """The machine's name, whether it is a host, its network password (null removes it), and whether a
        host at home may take it without a code (`adoption`)."""
        unknown = sorted(set(data) - {"name", "role", "password", "adoption", "adoption_password"})
        if unknown or not data:
            raise Error(400, "invalid_body", "expected: « name », « role » (host or standalone), « password » and/or "
                                             "« adoption » (off, open or password)")
        adoption = self.adoption_given(data)
        name = keys.label(data["name"], "how the other machines see this one") if "name" in data else None
        role, password = data.get("role"), data.get("password")
        if role not in (None, "host", "standalone"):
            raise Error(400, "invalid_body", "« role » is host or standalone: a machine becomes a node by joining")
        if password is not None and (not isinstance(password, str) or len(password) < SHORTEST):
            raise Error(400, "password_too_short", f"the network password has {SHORTEST} characters at least: a machine that "
                        "poses as this host could try to guess it at leisure")
        with self.lock:
            if self.role == "node" and (role or "password" in data):
                raise Error(409, "already_a_node", "this machine is a node: let it leave its host first")
            if role == "standalone" and self.host and self.host.nodes:
                raise Error(409, "has_nodes", "this host still has nodes: revoke them first")
            if name:
                self.keep(name=name)
            if "adoption" in data:
                self.keep(adoption=adoption)
                self.offer()
            if role == "host" or password:
                self.become_host()
            if "password" in data:
                self.keep(password=stretch(password, self.hosting().fingerprint) if password else None)
            if role == "standalone":
                if self.host:
                    self.host.close()
                self.host = None
                self.keep(role=None, password=None)
            return self.card()

    # --- being taken by a host at home

    @property
    def adoption(self):
        """May a host at home take this machine without a code? Never, unless its owner said so."""
        kept = self.settings.get("adoption")
        return kept["mode"] if isinstance(kept, dict) and kept.get("mode") in ADOPTIONS and kept.get("own") else "off"

    @staticmethod
    def adoption_given(data):
        """What to keep of it: never the password itself."""
        mode, password = data.get("adoption"), data.get("adoption_password")
        if "adoption_password" in data and mode != "password" or "adoption" in data and mode not in ADOPTIONS:
            raise Error(400, "invalid_body", "« adoption » is off, open or password, the last with « adoption_password »")
        if mode == "password" and not (isinstance(password, str) and SHORTEST <= len(password) <= 200):
            raise Error(400, "password_too_short", f"this machine's password has {SHORTEST} to 200 characters")
        if mode not in ADOPTIONS[1:]:
            return None
        salt = secrets.token_hex(16)
        return {"mode": mode, "salt": salt, "own": own_key(password if mode == "password" else "", salt)}

    @property
    def free(self):
        """Nobody holds this machine: it is alone, or its host no longer wants it."""
        return self.role == "standalone" or self.role == "node" and bool(self.link) and self.link.status == "revoked"

    def offer(self):
        """Says at home that this machine may be taken, for as long as its owner lets it."""
        with self.lock:
            if self.offering:
                self.offering.set()
            self.offering = None
            if self.adoption != "off":
                self.offering = threading.Event()
                threading.Thread(target=self.wait_for_a_host, args=(self.offering, self.settings["adoption"]),
                                 daemon=True).start()

    def badge_for(self, fingerprint):
        """What tells this machine apart for one host, and is worth nothing at another."""
        return hmac.new(self.badge.encode(), fingerprint.encode(), "sha256").hexdigest()

    def wait_for_a_host(self, over, kept):
        """Asks who is a host every few seconds, and calls the one that wants this machine: it proves first that
        it may take it. Too many wrong proofs: someone guesses, and none is called for a while."""
        wrong = []
        while not over.is_set():
            if not self.free:
                over.wait(1)
                continue
            asked = time.monotonic()
            said = {"name": self.name, "adoption": kept["mode"], "salt": kept["salt"]}
            try:
                for host in heard_at_home(said, self.port, ASK_AGAIN, lambda found: heard_as(self.badge_for(found))):
                    if over.is_set() or not self.free:
                        break
                    wrong = [at for at in wrong if time.monotonic() - at < CODE_LIFE]
                    if not host.get("wants") or len(wrong) >= TRIES:
                        continue
                    self.knock(host["address"], host["port"], self.name, lambda found: adopting(kept["own"], found),
                               secrets.token_hex(16), host)
                    break
            except Error as error:
                if error.code == "wrong_password":
                    wrong.append(time.monotonic())
                print(f"network: {error.message}", flush=True)
            except Exception as error:  # whatever is heard at home, this machine goes on offering itself
                print(f"network: not offered now ({type(error).__name__}: {error})", flush=True)
            over.wait(max(0, ASK_AGAIN - (time.monotonic() - asked)))

    def join(self, data):
        """Pairs this machine with a host, by a code and, if the host has one, its network password. The
        password alone asks the host's administrator, and the answer comes later."""
        code, password = data.get("code") or "", data.get("password") or ""
        name = keys.label(data.get("name") or self.name, "how the host shows this machine")
        if not (isinstance(code, str) and isinstance(password, str) and (code.strip() or password)):
            raise Error(400, "invalid_body", "« code » is the pairing code the host gave, such as J7KQ-2M9X-TR4C")
        with self.lock:
            if self.role != "standalone":
                raise Error(409, "already_paired", "this machine is a host" if self.role == "host" else
                            "this machine is already a node: let it leave its host first")
            if self.trying and self.trying["status"] == "asking":
                raise Error(409, "already_asking", "this machine is already waiting for a host's answer")
            if data.get("address"):
                address, port = split_address(data["address"])
            else:
                found = look(name, self.port)
                if len(found) != 1:
                    raise Error(404, "host_not_found", "no host answered on this network: give its address" if not found
                                else "several hosts answered, give the address of one: "
                                + ", ".join(f"{one['name']} ({one['address']}:{one['port']})" for one in found))
                address, port = found[0]["address"], found[0]["port"]
            nonce = secrets.token_hex(16)
            answer = self.knock(address, port, name, lambda found: secret(stretch(password, found), code), nonce)
            if not answer:
                self.trying = {"status": "asking", "address": address, "port": port}
                threading.Thread(target=self.wait_for_the_click, args=(address, port, name, password, nonce),
                                 daemon=True).start()
                return self.trying
            return self.card()

    def knock(self, address, port, name, secret_for, nonce, inviting=None):
        """One try at a host's door: true once paired, false while its administrator has not answered.
        `secret_for`: gives the secret of this pairing for the key found there. `inviting`: the host that wants
        this machine; no other key is accepted then, and it proves that it may take it before all else."""
        capabilities, models = self.describe()  # before the door is open: engines may be slow, and it is not patient
        try:
            sock = tls.connect(address, port, inviting and inviting["fingerprint"])
        except OSError as error:
            raise Error(502, "host_unreachable", f"no host answers at {address}:{port} "
                        f"({str(error) or type(error).__name__})") from None
        try:
            of = secret_for(sock.fingerprint)
            badge = {"adoption": self.badge_for(sock.fingerprint)} if inviting else {}
            if inviting:
                status, answer = post(sock, "/moawee/v1/link/adopt", {"nonce": nonce, **badge})
                if status != 200:
                    raise Error(502, "host_unreachable", f"{address}:{port} does not take this machine any more")
                if not same(answer.get("proof"), proof(of, "invite", nonce, sock.fingerprint)):
                    post(sock, "/moawee/v1/link/adopt", {"nonce": nonce, "refused": True, **badge})
                    raise Error(403, "wrong_password", f"{address} tried to take this machine with a wrong password")
            status, answer = post(sock, "/moawee/v1/link/join",
                                  {"nonce": nonce, "name": name, "proof": proof(of, "node", nonce, name),
                                   "capabilities": capabilities, "models": models,
                                   **badge})
            if status == 202:
                return False
            if status != 200:
                said = answer.get("error") if isinstance(answer.get("error"), dict) else {}
                raise Error(status if 400 <= status < 600 else 502, str(said.get("code", "pairing_refused")),
                            str(said.get("message", f"the host answered HTTP {status}")))
            if not same(answer.get("proof"), proof(of, "host", nonce, answer.get("node"), answer.get("key"))):
                raise Error(403, "wrong_host", f"what answers at {address}:{port} does not know the code: it is not "
                            "your host. Nothing was paired.")
            try:
                with self.lock:
                    if not self.free:  # it became a host while the click was awaited
                        raise Error(409, "already_paired", "this machine is a host now: it cannot be a node too")
                    before = self.link  # to a host that no longer wanted it
                    self.keep(role="node", name=answer["name"], host={
                        "name": inviting and inviting["name"] or f"{address}:{port}", "address": address, "port": port,
                        "fingerprint": sock.fingerprint, "node": answer["node"], "key": answer["key"]})
                    self.link = Link(self)
                    self.badge = secrets.token_hex(16)
                    if before:
                        before.stop()
            except Error:  # the host does not keep a node that is not one
                post(sock, "/moawee/v1/link/leave", {"leave": True}, answer["key"])
                raise
            return True
        except (OSError, ValueError, LookupError, http.client.HTTPException, RecursionError) as error:
            raise Error(502, "host_unreachable", f"what answers at {address}:{port} is not a MoaWee host "
                        f"({str(error) or type(error).__name__})") from None
        finally:
            tls.finish(sock)

    def wait_for_the_click(self, address, port, name, password, nonce):
        end = time.monotonic() + CODE_LIFE
        while time.monotonic() < end and self.role == "standalone":
            time.sleep(ASK_AGAIN)
            try:
                if self.knock(address, port, name, lambda found: secret(stretch(password, found), ""), nonce):
                    self.trying = None
                    return
            except Error as error:
                if error.code != "host_unreachable":
                    self.trying = {"status": "refused", "address": address, "port": port, "error": error.message}
                    return
        self.trying = {"status": "refused", "address": address, "port": port, "error": "nobody accepted in time"}

    def leave(self):
        """A node is a machine of its own again. It opens to the home network when its gateway restarts."""
        with self.lock:
            if self.role != "node":
                raise Error(409, "not_a_node", "this machine has no host to leave")
            link = self.link
            self.keep(role=None, host=None)
            self.link = None
        if link:
            link.leave()
        return self.card()


# ---------------------------------------------------------------- the command

def command(arguments):
    """Asks the gateway of this machine, as the administration page does."""
    import argparse
    import getpass
    parser = argparse.ArgumentParser(prog="network.py", description="The network of MoaWee machines.")
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("status", help="this machine's role, its host or its nodes")
    code = actions.add_parser("code", help="on the host: a pairing code")
    code.add_argument("name", nargs="?", help="a name for the machine that will use it")
    join = actions.add_parser("join", help="on the machine that becomes a node")
    join.add_argument("code")
    join.add_argument("address", nargs="?", help="the host's address, looked for at home when it is not given")
    join.add_argument("--name", help="how the host shows this machine")
    join.add_argument("--password", action="store_true", help="the host has a network password: it is asked for")
    adoption = actions.add_parser("adoption", help="may a host at home take this machine without a code?")
    adoption.add_argument("mode", choices=ADOPTIONS)
    add = actions.add_parser("add", help="on the host: takes a machine that allows it")
    add.add_argument("machine", help="its name, as « status » shows it")
    add.add_argument("--password", action="store_true", help="the machine has a password: it is asked for")
    actions.add_parser("revoke", help="on the host: a node's key stops working").add_argument("node")
    actions.add_parser("leave", help="this machine has no host any more")
    asked = parser.parse_args(arguments)

    def ask(method, path, data=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{os.environ.get('MOAWEE_PORT', '8884')}/moawee/v1/{path}", method=method,
            data=None if data is None else json.dumps(data).encode(), headers={"Content-Type": "application/json"})
        if os.environ.get("MOAWEE_CLE"):
            request.add_header("Authorization", "Bearer " + os.environ["MOAWEE_CLE"])
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(request, timeout=60) as answer:
                return json.loads(answer.read())
        except urllib.error.HTTPError as error:
            try:
                sys.exit(json.loads(error.read())["error"]["message"])
            except (ValueError, LookupError, TypeError):
                sys.exit(f"the gateway answered HTTP {error.code}")
        except OSError as error:
            sys.exit(f"the gateway of this machine does not answer ({error}): start it first")

    if asked.action == "code":
        said = ask("POST", "nodes/codes", {"name": asked.name} if asked.name else {})
        print(f"{said['code']}\nValid {said['expires_in_s'] // 60} minutes, once. On the other machine:\n"
              f"    python3 network.py join {said['code']}{' --password' if said['password'] else ''}")
    elif asked.action == "join":
        password = getpass.getpass("Network password: ") if asked.password else None
        said = ask("POST", "network/join", {field: value for field, value in {
            "code": asked.code, "address": asked.address, "name": asked.name, "password": password}.items() if value})
        print(f"Paired with {said['host']['address']} as « {said['host']['node']} ».")
    elif asked.action == "adoption":
        more = {"adoption_password": getpass.getpass("Password a host must give: ")} if asked.mode == "password" else {}
        ask("PUT", "network", {"adoption": asked.mode, **more})
        print({"off": "No host takes this machine without a code.", "open": "Any host at home may take this machine.",
               "password": "A host at home that knows this password may take this machine."}[asked.mode])
    elif asked.action == "add":
        found = [one for one in ask("GET", "nodes")["detected"]
                 if one["adoption"] and asked.machine.lower() in (one["name"].lower(), one["address"], one["id"])]
        if len(found) != 1:
            sys.exit("no machine of this name can be taken now" if not found else "several machines have this name: "
                     "give the address of one, " + ", ".join(one["address"] for one in found))
        said = ask("POST", f"nodes/{found[0]['id']}/accept",
                   {"password": getpass.getpass("Password of that machine: ")} if asked.password else {})
        print(f"{said['accepted']} is a node of this host now.")
    elif asked.action == "revoke":
        ask("DELETE", f"nodes/{asked.node}")
        print(f"{asked.node} is no longer a node of this host.")
    elif asked.action == "leave":
        ask("POST", "network/leave")
        print("This machine is on its own. Restart its gateway to open it to the home network.")
    else:
        said = ask("GET", "network")
        print(f"{said['name']}: {said['role']}")
        if said["host"]:
            print(f"  host {said['host']['address']}:{said['host']['port']}, {said['host']['status']}"
                  + (f" ({said['host']['error']})" if said["host"]["error"] else ""))
        if said["role"] == "host":
            there = ask("GET", "nodes")
            for node in there["nodes"]:
                print(f"  {node['id']}: {node['status']}, {len(node['models'])} models")
            for one in there["detected"]:
                if one["adoption"]:
                    print(f"  {one['name']} ({one['address']}): can be taken"
                          + (", with its password" if one["adoption"] == "password" else ""))


if __name__ == "__main__":
    command(sys.argv[1:])
