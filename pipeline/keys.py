"""Keys of a MoaWee machine (docs/network.md, "Keys"): one per program or device, revocable.

A key is 256 random bits, shown once when it is made. The machine keeps only its SHA-256, in a file
its user alone can read. MOAWEE_CLE, the single shared key, goes on working as one more client key.
Standard library only, Python 3.9.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

from connections import Error

CLIENT, NODE = "mwc_", "mwn_"  # what a key starts with says what it opens


def make(prefix):
    return prefix + secrets.token_urlsafe(32)


def digest(key):
    return hashlib.sha256(key.encode("utf-8", "replace")).hexdigest()


def bearer(headers):
    """The key a request carries, or ""."""
    kind, _, key = headers.get("Authorization", "").partition(" ")
    return key.strip() if kind.lower() == "bearer" else ""


def write_private(path, data):
    """Replaces a JSON file in one move, readable by its owner only from its first byte."""
    path = Path(path)
    temporary = path.with_name(path.name + ".tmp")
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        temporary.unlink(missing_ok=True)  # one left by a crash keeps the rights it had
        with open(os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as file:
            file.write(json.dumps(data, indent=2) + "\n")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def label(name, what):
    """A display name, checked: 60 characters at most, on one line."""
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 60 or not name.strip().isprintable():
        raise Error(400, "invalid_body", f"« name » says {what}, in 60 characters at most")
    return name.strip()


class Keys:
    """The client keys of a machine, in a JSON file that the gateway alone writes."""

    def __init__(self, path, shared=lambda: ""):
        """`shared` gives MOAWEE_CLE, "" when there is none."""
        self.path, self.read_shared = Path(path), shared
        self.lock = threading.RLock()
        self.items = None    # digest -> {"id", "name", "created", "last_used"}
        self.broken = None   # why the file could not be read

    @property
    def shared(self):
        return self.read_shared()

    def all(self):
        with self.lock:
            if self.items is None:
                self.items = {}
                try:
                    for key in json.loads(self.path.read_text(encoding="utf-8"))["keys"]:
                        self.items[key["sha256"]] = {
                            field: key.get(field) for field in ("id", "name", "created", "last_used")}
                except FileNotFoundError:
                    pass
                except (OSError, ValueError, LookupError, TypeError, AttributeError) as error:
                    # Not « no key »: that would open the machine to everyone.
                    self.broken = f"the keys file {self.path} cannot be read ({type(error).__name__}: {error})"
                    print(f"{self.broken}: every request that needs a key is refused", flush=True)
            return self.items

    def save(self, items):
        try:
            write_private(self.path, {"keys": [dict(key, sha256=sha) for sha, key in items.items()]})
        except OSError as error:
            raise Error(500, "keys_not_saved", f"the keys file {self.path} cannot be written ({error})") from None
        self.items = items

    def check(self, headers, admin=False):
        """Lets a request through, or raises the refusal. With no key defined, access is free. MOAWEE_CLE,
        when there is one, is asked everywhere, as before. `admin`: an administration request from the
        machine itself, which the client keys alone do not lock out: that is where they are made."""
        items, shared = self.all(), self.shared
        if not (items or self.broken or shared):
            return
        given = bearer(headers)
        if shared and hmac.compare_digest(given.encode("utf-8", "replace"), shared.encode()):
            return
        sha = digest(given)
        if given and sha in items:  # what is looked up is a digest: its timing says nothing of a key
            return self.used(sha)
        if admin and not shared:
            return
        if self.broken:
            raise Error(500, "keys_unreadable", "the keys of this machine cannot be read: see its log")
        raise Error(401, "invalid_api_key", "missing or wrong key")

    def used(self, sha):
        """The day of last use, written once a day: a memory card does not like more."""
        today = time.strftime("%Y-%m-%d")
        with self.lock:
            key = self.items.get(sha)
            if key and key["last_used"] != today:
                key["last_used"] = today
                try:
                    self.save(self.items)
                except Error as error:
                    print(f"echec : {error.message}", flush=True)

    # --- administration

    def cards(self):
        """The keys as the administration routes give them: never the keys themselves, nor their digests."""
        return {"keys": list(self.all().values()), "shared_key": bool(self.shared)}

    def add(self, data):
        name = label(data.get("name"), "who will use the key")
        with self.lock:
            items = self.all()
            if self.broken:
                raise Error(500, "keys_unreadable", f"{self.broken}: repair it or delete it first")
            number = 1 + max((int(key["id"][2:]) for key in items.values()
                              if re.fullmatch(r"k_\d+", str(key["id"]))), default=0)
            key, card = make(CLIENT), {"id": f"k_{number}", "name": name, "created": time.strftime("%Y-%m-%d"),
                                       "last_used": None}
            first = not (items or self.shared)
            self.save(dict(items, **{digest(key): card}))
        return dict(card, key=key, **({"warning": "This is the first key: from now on every program must send "
                                                  "one, those that sent none are refused."} if first else {}))

    def remove(self, ident):
        with self.lock:
            left = {sha: key for sha, key in self.all().items() if key["id"] != ident}
            if len(left) == len(self.all()):
                raise Error(404, "key_not_found", f"this machine has no key « {ident} »")
            self.save(left)
        return {"deleted": ident, **({} if left or self.shared else {
            "warning": "No key is left: access is free on the local network."})}
