"""Connections: a channel's models served by another program's API (docs/spec-v2.md, "Connections").

A connection points this machine at an API on the machine itself or on the home network: an
OpenAI-compatible one, such as LM Studio, Ollama or another MoaWee, or that of a program with a
kind of its own (studios.py). Its models are named <connection id>/<model id> and join the
channels next to the catalogue's. Their memory is the other program's: MoaWee neither counts nor
unloads it.

This module keeps the connections, what their programs list, and talks to them. The routes are
in passerelle.py. Standard library only, Python 3.9.
"""
import http.client
import ipaddress
import json
import os
import re
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

SHORT = 3    # seconds a program has to list its models: neither the lists nor "test" wait longer
FRESH = 30   # seconds a list is given again without asking the program
FIELDS = ("id", "name", "kind", "address", "channels", "remote", "key", "models")
GIVEN = ("has_key", "program", "ok", "time_ms", "error", "found")  # what an answer adds: sent back, ignored
PROGRAMS = ("moawee", "lmstudio", "openai")  # what an « openai » connection may find
ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
# What a model's name says of it, when its program says nothing.
EMBEDS = re.compile(r"embed|rerank|(^|[-_/.])(bge|e5|gte)([-_/.]|$)", re.I)
SAYS = (("stt", re.compile(r"whisper|transcri|parakeet|(^|[-_/.])(asr|stt)([-_/.]|$)", re.I)),
        ("tts", re.compile(r"(^|[-_/.])tts([-_/.]|$)|kokoro|piper", re.I)),
        ("translation", re.compile(r"translat|plamo|nllb|madlad|m2m[-_]?100|(^|[-_/.])mt([-_/.]|$)", re.I)))


class Error(Exception):
    """An error to give back to the client, in OpenAI's format."""

    def __init__(self, http, code, message, kind=None):
        super().__init__(message)
        self.http, self.code, self.message, self.kind = http, code, message, kind

    def body(self):
        kind = self.kind or ("invalid_request_error" if self.http < 500 else "server_error")
        return {"message": self.message, "type": kind, "code": self.code}


# ---------------------------------------------------------------- what counts as local

def local_networks(more=""):
    """The networks that count as the home: the loopback, private and link-local ranges, plus those
    given as `more`, comma-separated (MOAWEE_LOCAL_NETWORKS, such as 100.64.0.0/10 for a VPN).
    A wrong entry is left out, and one line says so."""
    networks = [ipaddress.ip_network(network) for network in (
        "127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16",
        "::1/128", "fc00::/7", "fe80::/10")]
    for entry in filter(None, map(str.strip, more.split(","))):
        try:
            networks.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            print(f"MOAWEE_LOCAL_NETWORKS: « {entry} » is not a network such as 100.64.0.0/10: left out", flush=True)
    return networks


LOCAL_NETWORKS = local_networks(os.environ.get("MOAWEE_LOCAL_NETWORKS", ""))


def is_local(address):
    """The address, in figures, is in one of the home's networks (LOCAL_NETWORKS). The one rule for
    what is local: nothing else decides it."""
    try:
        address = ipaddress.ip_address(str(address).partition("%")[0])
    except ValueError:
        return False
    address = getattr(address, "ipv4_mapped", None) or address
    return any(address in network for network in LOCAL_NETWORKS)


def addresses(host):
    """Every address a host name stands for, in figures."""
    return {found[4][0] for found in socket.getaddrinfo(host, None)}


# ---------------------------------------------------------------- talking to a program

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """A program is asked where its connection says, and nowhere it would send MoaWee on to."""

    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())


def unreachable(connection, error):
    """The program does not answer, or stopped answering: named with its address."""
    cause = getattr(error, "reason", error)
    why = ("no answer in time" if isinstance(cause, (socket.timeout, TimeoutError))
           else "nothing listens there" if isinstance(cause, ConnectionRefusedError)
           else str(cause) or type(cause).__name__)
    return Error(502, "connection_unreachable",
                 f"{connection['name']} does not answer at {connection['address']} ({why})")


def passed_on(connection, error):
    """An error the program itself returned, passed on with its HTTP status, and its code if it has one."""
    code, message = "upstream_error", f"HTTP {error.code}"
    try:
        with error:
            said = json.loads(error.read(10_000))
        said = said.get("error", said.get("detail", said.get("message")))
        if isinstance(said, dict):
            code = said["code"] if isinstance(said.get("code"), str) and said["code"] else code
            said = said.get("message")
        if isinstance(said, str) and said.strip():
            message = said.strip()
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        pass
    if not 400 <= error.code <= 599:  # a redirection: not followed, it may lead out of the home
        return Error(502, "upstream_error", f"{connection['name']}: HTTP {error.code}, a redirection, which "
                     "MoaWee does not follow", "upstream_error")
    return Error(error.code, code, f"{connection['name']}: {message}", "upstream_error")


class Answer:
    """A program's open answer. Cut while it is read, it is named like a program that does not answer."""

    def __init__(self, connection, response):
        self.connection, self.response, self.headers = connection, response, response.headers

    def __enter__(self):
        return self

    def __exit__(self, *error):
        self.response.close()

    def __iter__(self):
        return self

    def guarded(self, read, *arguments):
        try:
            return read(*arguments)
        except (OSError, http.client.HTTPException) as error:
            raise unreachable(self.connection, error) from None

    def __next__(self):
        return self.guarded(self.response.__next__)

    def read(self, *size):
        return self.guarded(self.response.read, *size)

    def read1(self, *size):
        return self.guarded(self.response.read1, *size)


# ---------------------------------------------------------------- the connections of a machine

class Connections:
    """The connections of a machine, kept in a JSON file, and what their programs last listed."""

    def __init__(self, path, channels, kinds=None):
        self.path, self.channels = Path(path), tuple(channels)  # the channels an « openai » one may serve
        self.kinds = kinds or {}  # the other kinds, by name (studios.py)
        self.lock = threading.RLock()
        self.items = None    # id -> connection; the gateway alone writes the file, so it is read once
        self.seen = {}       # id -> what its program last answered
        self.asking = set()  # ids whose program is being asked in the background

    # --- the file

    def all(self):
        """Every connection by its id. A missing file: none. A broken one: none, and one line says so."""
        with self.lock:
            if self.items is None:
                self.items = {}
                try:
                    for stored in json.loads(self.path.read_text(encoding="utf-8"))["connections"]:
                        try:
                            connection = self.check(stored, stored=True)
                            self.items[connection["id"]] = connection
                        except Error as error:
                            print(f"connections file {self.path}: one left out ({error.message})", flush=True)
                except FileNotFoundError:
                    pass
                except (OSError, ValueError, LookupError, TypeError) as error:
                    print(f"connections file {self.path} not read ({type(error).__name__}: {error}): "
                          "no connection", flush=True)
            return self.items

    def save(self, items):
        """Replaces the file in one move, readable by its owner only: it holds the keys."""
        temporary = self.path.with_name(self.path.name + ".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            try:
                temporary.write_text(json.dumps({"connections": list(items.values())}, indent=2) + "\n",
                                     encoding="utf-8")
                os.chmod(temporary, 0o600)
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
        except OSError as error:
            raise Error(500, "connections_not_saved",
                        f"the connections file {self.path} cannot be written ({error})") from None
        self.items = items

    def check(self, data, old=None, stored=False):
        """A connection as it is kept, from what an administrator sent, or from the file (stored).
        `old` is the connection being changed. Anything wrong is refused in plain words."""
        def refuse(message, code="invalid_body", http=400):
            raise Error(http, code, message)

        if not isinstance(data, dict):
            refuse("a connection is a JSON object with " + ", ".join(FIELDS))
        unknown = sorted(set(data) - set(FIELDS) - set(GIVEN))
        if unknown:
            refuse(f"unknown field « {unknown[0]} »: a connection has {', '.join(FIELDS)}")
        new = dict(old or {"kind": data.get("kind", "openai"), "remote": False, "models": {}})
        if not old:
            new["id"] = data.get("id")
            if not isinstance(new["id"], str) or not ID.fullmatch(new["id"]):
                refuse("« id » is a short name, the prefix of its models' names: lower-case letters, digits, "
                       "- and _, 32 at most, such as lmstudio")
            if not stored and new["id"] in self.all():
                raise self.exists(new["id"])
        elif data.get("id", old["id"]) != old["id"]:
            refuse("the « id » of a connection does not change, it is in the names of its models: "
                   "remove the connection and add another")
        new["name"] = data.get("name", new.get("name", new["id"]))
        if not isinstance(new["name"], str) or not 0 < len(new["name"].strip()) <= 60:
            refuse("« name » is the display name, 60 characters at most")
        new["name"] = new["name"].strip()
        if new["kind"] not in ("openai", *self.kinds):
            refuse(f"« kind » is the API the program speaks: {', '.join(('openai', *self.kinds))}")
        if data.get("kind", new["kind"]) != new["kind"]:
            refuse("the « kind » of a connection does not change: remove the connection and add another")
        studio = self.kinds.get(new["kind"])
        served = studio.channels if studio else self.channels
        new.setdefault("channels", list(studio.channels) if studio else
                       [c for c in ("llm", "translation") if c in self.channels])
        if "address" in data or not old:
            new["address"] = self.address(data.get("address"), studio.path if studio else "/v1") or refuse(
                "« address » is where the program answers, such as http://127.0.0.1:1234/v1")
        new["remote"] = data.get("remote", new["remote"])
        if type(new["remote"]) is not bool:
            refuse("« remote » is true or false")
        if data.get("key", self) in (None, ""):
            new.pop("key", None)
        elif "key" in data:  # absent: the key it has stays
            key = data["key"]
            if not isinstance(key, str) or not key.strip().isascii() or not key.strip().isprintable():
                refuse("« key » is the program's API key, as text; \"\" removes it")
            new["key"] = key.strip()
        if "channels" in data:
            channels = data["channels"]
            if not (isinstance(channels, list) and channels and all(isinstance(c, str) for c in channels)
                    and set(channels) <= set(served)):
                refuse(f"« channels » lists the channels it may serve, among {', '.join(served)}")
            new["channels"] = list(dict.fromkeys(channels))
        models = data.get("models", new["models"])
        if not isinstance(models, dict):
            refuse("« models » corrects models by their name, such as "
                   "{\"gemma-4-e4b\": {\"channels\": [\"translation\"]}}")
        for model, change in models.items():
            channels = change.get("channels", []) if isinstance(change, dict) else None
            if (channels is None or not model.strip() or set(change) - {"channels", "hidden"}
                    or type(change.get("hidden", False)) is not bool
                    or not isinstance(channels, list) or not all(isinstance(c, str) for c in channels)):
                refuse(f"« models »: « {model} » takes {{\"channels\": [...]}} to move it to other channels, "
                       "or {\"hidden\": true} to leave it out")
            if set(channels) - set(new["channels"]):
                refuse(f"« models »: « {model} » cannot serve {sorted(set(channels) - set(new['channels']))[0]}, "
                       f"which is not among the connection's channels ({', '.join(new['channels'])})")
        new["models"] = {model: {field: value for field, value in change.items() if field != "hidden" or value}
                         for model, change in models.items() if change.get("hidden") or "channels" in change}
        if stored:
            if data.get("program") in (*PROGRAMS, *self.kinds):
                new["program"] = data["program"]
        elif not old or (new["address"], new["remote"]) != (old["address"], old["remote"]):
            new.pop("program", None)  # what answers at another address is asked again
            host = urlsplit(new["address"]).hostname
            try:  # the name is looked up here, once: never for a request
                local = new["remote"] or all(map(is_local, addresses(host)))
            except OSError:
                refuse(f"this machine does not know the name « {host} », so nothing says it is in the home: "
                       "give its address in figures, or send \"remote\": true", "connection_not_local")
            if not local:
                refuse(f"{host} is neither this machine nor a private network address: what is said and "
                       "written would leave the home. Send \"remote\": true to connect to it all the same.",
                       "connection_not_local")
        return {field: new[field] for field in (*FIELDS, "program") if field in new}

    @staticmethod
    def exists(ident):
        return Error(409, "connection_exists",
                     f"a connection « {ident} » exists already: change it, or choose another id")

    @staticmethod
    def address(given, path):
        """The address as it is kept: no final slash, and `path` when it has none. None: not an address."""
        try:
            parts = urlsplit(given.strip())
            if (parts.scheme in ("http", "https") and parts.hostname and parts.port != 0
                    and not (parts.username or parts.password or parts.query or parts.fragment)):
                return f"{parts.scheme}://{parts.netloc}{parts.path.rstrip('/') or path}"
        except (AttributeError, ValueError):
            pass

    # --- administration

    def add(self, data):
        """Adds a connection, reaches its program, and gives it as the administration routes do."""
        return self.keep(self.check(data), new=True)

    def change(self, ident, data):
        return self.keep(self.check(data, old=self.get(ident)))

    def keep(self, connection, new=False):
        ident = connection["id"]
        with self.lock:  # checked before: looking a name up may take long, and the requests read the list
            if new and ident in self.all():  # added meanwhile
                raise self.exists(ident)
            if not new:
                self.get(ident)  # removed meanwhile: not found
            self.save(dict(self.all(), **{ident: connection}))
        self.ask(ident, recognise=True)
        return self.card(self.get(ident))

    def remove(self, ident):
        with self.lock:
            self.get(ident)
            self.save({other: connection for other, connection in self.all().items() if other != ident})
            self.seen.pop(ident, None)

    def test(self, ident):
        """Reaches the program now: its answer time and the models found, or why not, as an error."""
        self.get(ident)
        self.ask(ident, recognise=True)
        card = self.card(self.get(ident))
        if not card["ok"]:
            raise self.seen[ident]["error"]
        return {"ok": True, "time_ms": card["time_ms"], "found": card["found"]}

    def get(self, ident):
        try:
            return self.all()[ident]
        except KeyError:
            raise Error(404, "connection_not_found", f"this machine has no connection « {ident} »") from None

    def card(self, connection):
        """A connection as the administration routes give it, with the last known state of its program.
        Never its key: only whether it has one."""
        seen = self.seen.get(connection["id"]) or {"ok": False, "ms": None, "error": None, "models": {}}
        found = [dict({"id": f"{connection['id']}/{model}", "model": model,
                       "channels": self.channels_of(connection, model),
                       "hidden": connection["models"].get(model, {}).get("hidden") is True},
                      **({"loaded": entry["loaded"]} if entry["loaded"] is not None else {}))
                 for model, entry in seen["models"].items()]
        card = {field: connection[field] for field in FIELDS if field not in ("key", "models")}
        return dict(card, has_key="key" in connection, models=connection["models"],
                    program=connection.get("program"),  # what answers there; None until it has answered
                    ok=seen["ok"], time_ms=seen["ms"], error=seen["error"].body() if seen["error"] else None,
                    found=found)

    def cards(self):
        self.ask_the_stale()
        return [self.card(connection) for connection in self.all().values()]

    # --- models

    def find(self, name, voice="", language=""):
        """(connection, its model name) for a name such as lmstudio/gemma-4-e4b; None for any other name.
        The voice asked for changes nothing here: a connected program has its own."""
        head, slash, model = str(name).strip().partition("/")
        connection = self.all().get(head.lower()) if slash and model else None
        return (connection, model) if connection else None

    def channels_of(self, connection, model):
        """Channels a connection's model serves, among the connection's own; none leaves it out.
        In order: what the administrator wrote in « models », what the program says of it (another
        MoaWee its channels, LM Studio that it is an embedding model), then what its name says."""
        allowed, own = connection["channels"], connection["models"].get(model, {})
        entry = self.seen.get(connection["id"], {}).get("models", {}).get(model, {})
        if own.get("hidden"):
            return []
        if "channels" in own:
            return [channel for channel in allowed if channel in own["channels"]]
        if entry.get("channels") is not None:
            return [channel for channel in allowed if channel in entry["channels"]]
        if entry.get("embeds") or EMBEDS.search(model):
            return []
        for channel, says in SAYS:
            if channel in allowed and says.search(model):
                return [channel]
        # A name that says nothing: a chat model, or whatever a connection that serves no chat is for.
        return ["llm"] if "llm" in allowed else list(allowed)

    def listed(self, channel=None):
        """(connection, model entry, its channels) for each model the programs last gave that serves a
        channel, or this channel. Never waits: a list that is old is asked again in the background."""
        self.ask_the_stale()
        found = []
        for ident, connection in self.all().items():
            for model, entry in self.seen.get(ident, {}).get("models", {}).items():
                channels = self.channels_of(connection, model)
                if channels and (channel is None or channel in channels):
                    found.append((connection, entry, channels))
        return found

    def loaded(self, connection, model):
        """Its program said the model is in memory. False when it does not say."""
        return self.seen.get(connection["id"], {}).get("models", {}).get(model, {}).get("loaded") is True

    def lists(self, connection, model):
        """The program lists this model. It is asked again when its last list does not have it, and an
        answer that does not come is the error."""
        ident = connection["id"]
        if model not in self.seen.get(ident, {}).get("models", {}):
            self.ask(ident)
        seen = self.seen.get(ident, {"error": None, "models": {}})
        if seen["error"]:
            raise seen["error"]
        return model in seen["models"]

    # --- the programs

    def open(self, connection, path, body=None, mime="application/json", timeout=SHORT, root=None, headers=()):
        """Sends the program a request, a GET when there is no body, and returns its open answer."""
        headers = dict(headers, **({"Content-Type": mime} if body is not None else {}))
        if connection.get("key"):
            headers["Authorization"] = "Bearer " + connection["key"]
        request = urllib.request.Request((root or connection["address"]) + path, data=body, headers=headers)
        try:
            return Answer(connection, OPENER.open(request, timeout=timeout))
        except urllib.error.HTTPError as error:
            raise passed_on(connection, error) from None
        except (OSError, http.client.HTTPException) as error:
            raise unreachable(connection, error) from None

    def fetch(self, connection, path, root=None):
        """What the program answers in JSON to a GET, in SHORT seconds at most."""
        with self.open(connection, path, root=root) as answer:
            try:
                return json.loads(answer.read(5_000_000))
            except ValueError:
                raise Error(502, "upstream_error", f"{connection['name']}: {path} does not answer in JSON",
                            "upstream_error") from None

    def ask_the_stale(self):
        """Asks again, in the background, each program whose list is old."""
        with self.lock:
            for ident, connection in self.all().items():
                seen = self.seen.get(ident)
                fresh = getattr(self.kinds.get(connection["kind"]), "fresh", FRESH) if seen and seen["ok"] else FRESH
                if (not seen or time.monotonic() - seen["at"] > fresh) and ident not in self.asking:
                    self.asking.add(ident)
                    threading.Thread(target=self.ask, args=(ident,), daemon=True).start()

    def ask(self, ident, recognise=False):
        """Asks a program for its models now, and keeps what it answers, or why it did not."""
        try:
            connection = self.all().get(ident)
            if not connection:
                return
            program, start = connection.get("program"), time.monotonic()
            try:
                if connection["kind"] in self.kinds:
                    program, models = connection["kind"], self.described(connection)
                    ms = round((time.monotonic() - start) * 1000)
                else:
                    data = self.fetch(connection, "/models")
                    ms = round((time.monotonic() - start) * 1000)
                    data = data.get("data") if isinstance(data, dict) else None
                    if not isinstance(data, list):
                        raise Error(502, "upstream_error", f"{connection['name']}: no model list at "
                                    f"{connection['address']}/models", "upstream_error")
                    if recognise or not program:
                        program = self.recognise(connection)
                    models = self.entries(connection, program, data)
                seen = {"ok": True, "ms": ms, "error": None, "models": models}
            except Error as error:
                seen = {"ok": False, "ms": None, "error": error, "models": {}}
            seen["at"] = time.monotonic()
            with self.lock:
                now = self.all().get(ident)
                if now and now["address"] == connection["address"]:  # not changed while its program answered
                    self.seen[ident] = seen
                    if program != now.get("program"):
                        try:
                            self.save(dict(self.all(), **{ident: dict(now, program=program)}))
                        except Error as error:
                            print(f"failed: {error.message}", flush=True)
        finally:
            self.asking.discard(ident)

    @staticmethod
    def root(connection):
        """The program's address without the /v1 of its OpenAI routes; None when it has none to take off."""
        return connection["address"][:-3] if connection["address"].endswith("/v1") else None

    def recognise(self, connection):
        """What answers there: another MoaWee, LM Studio, or any OpenAI-compatible program. Asked once it
        answers, when the connection is added, changed or tested, and kept with it."""
        root = self.root(connection)
        for program, path, proof in (
                ("moawee", "/moawee/v1/capabilities", lambda said: said["server"] == "moawee"),
                ("lmstudio", "/api/v0/models", lambda said: isinstance(said["data"], list))):
            try:
                if root and proof(self.fetch(connection, path, root)):
                    return program
            except (Error, LookupError, TypeError):
                pass
        return "openai"

    def described(self, connection):
        """The models of a program that has a kind of its own."""
        try:
            return self.kinds[connection["kind"]].models(self, connection)
        except (LookupError, TypeError, AttributeError) as error:
            print(f"connection {connection['id']}: {type(error).__name__}: {error}", flush=True)
            raise Error(502, "upstream_error", f"{connection['name']}: an answer MoaWee does not understand, "
                        "another version of the program perhaps", "upstream_error") from None

    def entries(self, connection, program, data):
        """The models of a program's list, by name, with what the program says of each."""
        own = {}
        if program == "lmstudio":  # its own list says what kind each model is, and whether it is in memory
            try:
                own = {model["id"]: model
                       for model in self.fetch(connection, "/api/v0/models", self.root(connection))["data"]}
            except (Error, LookupError, TypeError):
                pass
        models = {}
        for model in data:
            ident = model.get("id") if isinstance(model, dict) else None
            if not isinstance(ident, str) or not ident.strip():
                continue
            # Another MoaWee gives its own models only. Not those of its connections: two machines
            # connected to each other would list each other's lists for ever. Nor the role entries of
            # version 1, which stand for models it lists too.
            if program == "moawee" and ("connection" in model or ident in ("transcription", "voix")):
                continue
            channels, loaded = None, own.get(ident, {}).get("state")
            loaded = None if loaded is None else loaded == "loaded"
            if program == "moawee":
                channels, loaded = model.get("channels"), model.get("loaded")
                channels = channels if isinstance(channels, list) else None
            models[ident] = {"id": ident, "channels": channels, "loaded": loaded if type(loaded) is bool else None,
                             "embeds": own.get(ident, {}).get("type") == "embeddings"}
        return models
