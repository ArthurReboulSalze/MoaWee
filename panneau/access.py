"""Who may use the administration page: one password, and a session for each browser that gave it.

One file on the machine, outside the repository (~/.config/moawee/panel.json, or MOAWEE_PANEL_ACCESS),
readable by its owner only. It holds the password's scrypt hash and the SHA-256 of each session's
token: neither the password nor a usable token can be read back from it.

No password set: the page is open to the local network, as it always was, and says so. The file is
there but cannot be read: nobody comes in. A forgotten password is removed on the machine itself:
python3 panneau/serveur.py --reset-password
"""
import hashlib
import hmac
import json
import math
import os
import secrets
import tempfile
import threading
import time
from pathlib import Path

SHORTEST, LONGEST = 8, 200     # characters of a password
LIFE = 90 * 86400              # seconds a session lasts
SESSIONS = 50                  # kept at once: the oldest go first
TRIES = 5                      # wrong passwords an address may give before it has to wait
LONGEST_WAIT = 300             # seconds
COST = {"n": 2 ** 14, "r": 8, "p": 1}  # 16 MB for the time of a check


class Refused(Exception):
    """A sentence for the person in front of the page, with its HTTP status and its code."""

    def __init__(self, http, code, message):
        super().__init__(message)
        self.http, self.code, self.message = http, code, message


def digest(token):
    return hashlib.sha256(token.encode("utf-8", "replace")).hexdigest()


def hashed(password, salt, cost):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, maxmem=2 ** 26, **cost)


class Access:
    def __init__(self, path=None):
        self.path = Path(path or os.environ.get("MOAWEE_PANEL_ACCESS")
                         or Path.home() / ".config" / "moawee" / "panel.json")
        self.lock = threading.Lock()    # one password checked, one change written at a time
        self.failures = {}              # address -> [wrong passwords in a row, not before]

    # --- the file

    def read(self):
        """What is stored; {} when no password is set; None when the file cannot be understood."""
        try:
            stored = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            return None
        good = isinstance(stored, dict) and isinstance(stored.get("password"), dict) and isinstance(stored.get("sessions"), dict)
        return stored if good else None

    def write(self, stored):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            number, name = tempfile.mkstemp(dir=self.path.parent, prefix=".panel-")  # 0600 from the start
            try:
                with os.fdopen(number, "w", encoding="utf-8") as file:
                    json.dump(stored, file, indent=1)
                os.replace(name, self.path)
            except BaseException:
                os.unlink(name)
                raise
        except OSError as error:
            raise Refused(500, "access_not_saved", f"The password file could not be written ({error.strerror}).") from None

    # --- who comes in

    def protected(self):
        return self.read() != {}

    def allows(self, token):
        """May a request that shows this token (or none) go through?"""
        stored = self.read()
        if stored == {}:
            return True
        end = (stored or {}).get("sessions", {}).get(digest(token)) if token else None
        return isinstance(end, (int, float)) and time.time() < end

    def check(self, stored, password, address):
        """Refuses a wrong password, and makes an address that gives several wait longer and longer."""
        count, until = self.failures.get(address, (0, 0))
        left = until - time.monotonic()
        if left > 0:
            raise Refused(429, "too_many_tries", f"Too many wrong passwords. Try again in {math.ceil(left)} s.")
        if stored is None:
            raise Refused(503, "access_unreadable", "The password file on the machine is damaged. Remove the password there: "
                                                    "python3 panneau/serveur.py --reset-password")
        kept = stored["password"]
        try:
            good = hmac.compare_digest(hashed(password, bytes.fromhex(kept["salt"]), kept["cost"]), bytes.fromhex(kept["hash"]))
        except (KeyError, TypeError, ValueError):
            good = False
        if good:
            self.failures.pop(address, None)
            return
        if len(self.failures) > 1000:
            self.failures.clear()
        count += 1
        wait = min(LONGEST_WAIT, 2 ** (count - TRIES)) if count >= TRIES else 0
        self.failures[address] = (count, time.monotonic() + wait)
        raise Refused(401, "wrong_password", "Wrong password.")

    def open_session(self, stored):
        token, now = secrets.token_urlsafe(32), time.time()
        kept = sorted(((end, d) for d, end in stored["sessions"].items() if isinstance(end, (int, float)) and end > now),
                      reverse=True)[:SESSIONS - 1]
        self.write(dict(stored, sessions={**{d: end for end, d in kept}, digest(token): now + LIFE}))
        return token

    def enter(self, password, address):
        """The token of a new session, for the right password."""
        with self.lock:
            stored = self.read()
            if stored == {}:
                raise Refused(409, "no_password", "No password is set.")
            self.check(stored, password, address)
            return self.open_session(stored)

    def set(self, new, current, address, owner=False):
        """Sets the password, or changes it. Every session ends, except the one it returns.
        "owner": asked on the machine itself, where the current password is not needed."""
        if not SHORTEST <= len(new) <= LONGEST:
            raise Refused(400, "password_length", f"A password has {SHORTEST} to {LONGEST} characters.")
        with self.lock:
            stored = self.read()
            if stored != {} and not owner:
                self.check(stored, current, address)
            salt = secrets.token_bytes(16)
            return self.open_session({"password": {"salt": salt.hex(), "hash": hashed(new, salt, COST).hex(), "cost": COST},
                                      "sessions": {}})

    def leave(self, token):
        with self.lock:
            stored = self.read()
            if stored and token and stored["sessions"].pop(digest(token), None):
                self.write(stored)

    def reset(self):
        """Removes the password, from the machine itself. True when there was one."""
        try:
            self.path.unlink()
            return True
        except FileNotFoundError:
            return False
