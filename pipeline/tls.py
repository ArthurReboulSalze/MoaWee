"""The encrypted side of a MoaWee machine (docs/network.md): its key, its port, and connections to
another machine's port, recognised by the fingerprint of its key as SSH does.

Encryption itself is OpenSSL's, through Python's ssl module. Standard library only, Python 3.9.
"""
import collections
import hashlib
import hmac
import os
import shutil
import socket
import ssl
import subprocess
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

from connections import Error

HANDSHAKE = 10       # seconds a caller has to agree on the encryption
CONNECTIONS = 64     # served at once; the lines of the nodes are not counted, they hold no thread
EACH = 24            # of them for one address, so that one device does not take them all
STRANGER = 20        # seconds a caller has to say who it is, however slowly it speaks


class WrongKey(OSError):
    """What answers at the address is not the machine it was: its key is another one."""


# ---------------------------------------------------------------- fingerprints

def _element(data, at):
    """(tag, start of the content, end) of the DER element that begins at `at`."""
    length, start = data[at + 1], at + 2
    if length & 0x80:
        size = length & 0x7F
        length, start = int.from_bytes(data[start:start + size], "big"), start + size
    if start + length > len(data):
        raise ValueError("truncated certificate")
    return data[at], start, start + length


def fingerprint(certificate):
    """SHA-256 of the public key of a certificate in DER: the same when the certificate is renewed
    with the same key. It is what « curl --pinnedpubkey » compares too, there in base64."""
    _, at, _ = _element(certificate, 0)         # Certificate
    _, at, _ = _element(certificate, at)        # its signed part
    tag, _, end = _element(certificate, at)
    if tag == 0xA0:                             # the version, optional
        at = end
    for _ in range(5):                          # serial number, algorithm, issuer, validity, subject
        at = _element(certificate, at)[2]
    return hashlib.sha256(certificate[at:_element(certificate, at)[2]]).hexdigest()


# ---------------------------------------------------------------- the machine's own key

def certificate(folder):
    """The machine's certificate and key files, made the first time. Python can use a certificate but
    not make one: the openssl command does. Nobody signs it: callers know the machine by its key."""
    crt, key = Path(folder) / "host.crt", Path(folder) / "host.key"
    if crt.exists() and key.exists():
        return crt, key
    command = os.environ.get("MOAWEE_OPENSSL") or shutil.which("openssl")
    if not command:
        raise Error(503, "no_certificate", "the encrypted port needs a certificate, and this machine has no "
                    f"« openssl » command to make one: install openssl, or put your own in {crt} and {key}")
    crt.parent.mkdir(parents=True, exist_ok=True)
    made = [path.with_name(path.name + ".tmp") for path in (crt, key)]
    try:
        # The key's file exists before openssl writes into it, readable by its owner only.
        os.close(os.open(made[1], os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600))
        subprocess.run([command, "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
                        "-nodes", "-sha256", "-days", "7300", "-subj", "/CN=MoaWee",
                        "-out", str(made[0]), "-keyout", str(made[1])],
                       check=True, capture_output=True, timeout=60, stdin=subprocess.DEVNULL)
        os.chmod(made[1], 0o600)
        os.replace(made[1], key)
        os.replace(made[0], crt)
    except (OSError, subprocess.SubprocessError) as error:
        said = (getattr(error, "stderr", None) or b"").decode("utf-8", "replace").strip().splitlines()
        raise Error(503, "no_certificate",
                    f"openssl could not make the certificate ({said[-1] if said else error})") from None
    finally:
        for path in made:
            path.unlink(missing_ok=True)
    return crt, key


# ---------------------------------------------------------------- connections

def _set(sock):
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)  # small pieces leave at once
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)


def connect(address, port, expected=None, timeout=HANDSHAKE):
    """An encrypted connection, with the fingerprint of the key found there as its `fingerprint`.
    Nothing is sent to a machine whose key is not the expected one."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # known by its key: checked below
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    plain = socket.create_connection((address, port), timeout)
    try:
        _set(plain)
        # An end nobody announced is an error, not an end: a cut answer never passes for a whole one.
        sock = context.wrap_socket(plain, suppress_ragged_eofs=False)
    except BaseException:
        plain.close()
        raise
    try:
        sock.fingerprint = fingerprint(sock.getpeercert(True))
    except (ValueError, IndexError):
        sock.close()
        raise WrongKey(f"{address}:{port} shows a certificate that cannot be read") from None
    if expected and not hmac.compare_digest(sock.fingerprint, expected):
        sock.close()
        raise WrongKey(f"{address}:{port} is another machine than the one that was paired")
    return sock


def finish(sock):
    """Closes a connection and says so, so that the other end knows it has everything."""
    try:
        sock.settimeout(2)
        sock.unwrap()
    except (OSError, ValueError):
        pass
    sock.close()


def cut(sock):
    """Closes a connection at once, waking a thread that waits on it: for that thread, it is a failure."""
    try:
        socket.socket.shutdown(sock, socket.SHUT_RDWR)  # SSLSocket's own would make it a clean end
    except (OSError, ValueError):
        pass
    sock.close()


class Server(ThreadingHTTPServer):
    """The encrypted port. The handshake takes place in the thread of its connection: a caller that
    never ends it holds nobody else. A handler tells `known` once its caller proved who it is: the others
    are cut after STRANGER seconds. One that gives its connection a `kept` function hands the connection
    over instead of closing it."""
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, handler, folder):
        crt, key = certificate(folder)
        self.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.context.minimum_version = ssl.TLSVersion.TLSv1_2
        self.context.num_tickets = 0  # nobody resumes, and an idle line stays silent
        try:
            self.context.load_cert_chain(crt, key)
            self.fingerprint = fingerprint(ssl.PEM_cert_to_DER_cert(self._first(crt)))
        except (OSError, ValueError, IndexError) as error:
            raise Error(503, "no_certificate", f"the certificate {crt} cannot be used ({error})") from None
        self.most, self.lock = CONNECTIONS, threading.Lock()
        self.callers = collections.Counter()  # address -> its connections served now
        self.strangers = {}                   # connection -> when it is cut
        super().__init__(address, handler)

    @staticmethod
    def _first(path):
        """The machine's own certificate in a file that may go on with those that signed it."""
        text, end = Path(path).read_text(encoding="ascii"), "-----END CERTIFICATE-----"
        return text[text.index("-----BEGIN CERTIFICATE-----"):text.index(end) + len(end)]

    def process_request(self, request, client_address):
        with self.lock:
            full = sum(self.callers.values()) >= self.most or self.callers[client_address[0]] >= EACH
            if not full:
                self.callers[client_address[0]] += 1
        if full:
            return self.shutdown_request(request)
        try:
            super().process_request(request, client_address)
        except BaseException:  # no thread could be started
            self.gone(client_address)
            raise

    def gone(self, client_address):
        with self.lock:
            self.callers[client_address[0]] -= 1
            self.callers += collections.Counter()  # forgets the addresses at zero

    def known(self, sock):
        """This caller proved who it is: it may stay."""
        with self.lock:
            self.strangers.pop(sock, None)

    def service_actions(self):
        """Twice a second, by the thread that accepts. A caller that sends a sign from time to time never
        runs into a time limit of its own: it is cut here, and its thread then closes the connection."""
        with self.lock:
            late = [sock for sock, end in self.strangers.items() if time.monotonic() > end]
            for sock in late:
                del self.strangers[sock]
                try:
                    socket.socket.shutdown(sock, socket.SHUT_RDWR)
                except (OSError, ValueError):
                    pass

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.gone(client_address)

    def finish_request(self, request, client_address):
        request.settimeout(HANDSHAKE)
        try:
            _set(request)
            sock = self.context.wrap_socket(request, server_side=True, suppress_ragged_eofs=False,
                                            do_handshake_on_connect=False)
        except (OSError, ValueError):
            return
        with self.lock:
            self.strangers[sock] = time.monotonic() + STRANGER
        try:
            try:
                sock.do_handshake()
            except (OSError, ValueError):  # not TLS, or gone
                return cut(sock)
            super().finish_request(sock, client_address)
        except BaseException:
            cut(sock)
            raise
        finally:
            self.known(sock)
        kept = getattr(sock, "kept", None)
        kept(sock) if kept else finish(sock)

    def handle_error(self, request, client_address):  # a caller that leaves is not a failure
        pass
