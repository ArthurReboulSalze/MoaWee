"""Tests of the network of machines (keys.py, tls.py, network.py): python -m unittest discover tests

A host and its nodes run in this process, on 127.0.0.1 and their own ports, each with a small gateway
of its own instead of passerelle.py. Everything they write goes in a temporary folder. The host's
certificate is made by the openssl command, as on a real machine."""
import contextlib
import http.client
import io
import json
import math
import os
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RACINE / "pipeline"), str(RACINE / "tests")]
import connections  # noqa: E402
import keys  # noqa: E402
import network  # noqa: E402
import tls  # noqa: E402
from test_passerelle import RECU, SUITE, demarrer, faux_service, formulaire  # noqa: E402

network.BEAT = 0.3  # seconds between two signs of life: the tests do not wait for the real ones
OPENSSL = shutil.which("openssl") or next((str(path) for path in (
    Path(r"C:\Program Files\Git\mingw64\bin\openssl.exe"), Path(r"C:\Program Files\Git\usr\bin\openssl.exe"))
    if path.is_file()), None)


def model(name, *channels, **more):
    return dict({"id": name, "object": "model", "channels": list(channels), "installed": True, "memory_mb": 100,
                 "active": list(channels), "locked": True, "loaded": False}, **more)


class Machine:
    """A small gateway with the module under test: what passerelle.py will do with it, and no more."""

    def __init__(self, test, folder, models=(), spec=2):
        self.models, self.spec, self.seen = list(models), spec, []
        self.gate = threading.Event()  # closed, a stream stops after its first piece
        self.gate.set()
        self.left = threading.Event()  # the client of a stream left before its end
        machine = self

        class Gateway(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 60

            def log_message(self, *args):
                pass

            def json(self):
                return json.loads(self.rfile.read(int(self.headers["Content-Length"])))

            def envoyer(self, code, corps, mime="application/json"):
                corps = corps if isinstance(corps, bytes) else json.dumps(corps).encode()
                self.send_response(code)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(corps)))
                self.end_headers()
                self.wfile.write(corps)

            def handle_any(self):
                try:
                    machine.network.check(self, admin=self.path.startswith("/moawee/v1/"))
                    route = machine.network.route(self.command, self.path)
                    if route:
                        return route(self)
                    machine.serve(self)
                except connections.Error as error:
                    self.close_connection = True
                    self.envoyer(error.http, {"error": error.body()})

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = handle_any

        self.network = network.Network(folder, Gateway, self.describe, address="127.0.0.1",
                                       port=free_port())
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.network.start()
        test.addCleanup(self.stop)

    def stop(self):
        self.network.stop()
        self.server.shutdown()
        self.server.server_close()

    def describe(self):
        return {"server": "moawee", "spec": self.spec, "machine": {"tier": "tiny"}}, self.models

    def serve(self, handler):
        """The node's own work: what it was asked, a stream, a refusal, a line cut in the middle."""
        data = handler.json() if handler.command in ("POST", "PUT") else None
        self.seen.append((handler.path, data, network.from_host(handler), dict(handler.headers)))
        asked = (data or {}).get("model")
        if asked == "refused":
            raise connections.Error(503, "insufficient_memory", "refused needs 900 MB: 100 MB are free")
        if asked == "broken":
            raise connections.Error(502, "service_error", "Chat: Remote end closed connection without response")
        if asked == "slow":
            self.gate.wait(5)
        if asked not in ("stream", "cut", "long"):
            return handler.envoyer(200, {"echo": data})
        handler.send_response(200)
        handler.send_header("Content-Type", "text/event-stream")
        handler.end_headers()
        handler.close_connection = True
        try:
            for piece in (b"data: one\n\n", b"data: two\n\n", *[b"data: more\n\n"] * (200 if asked == "long" else 0)):
                handler.wfile.write(piece)
                if asked == "cut":
                    return tls.cut(handler.connection)
                self.gate.wait(0.02 if asked == "long" else 5)
        except OSError:
            self.left.set()

    def ask(self, method, path, data=None, **headers):
        client = http.client.HTTPConnection("127.0.0.1", self.server.server_address[1], timeout=20)
        try:
            client.request(method, path, None if data is None else json.dumps(data).encode(), headers)
            answer = client.getresponse()
            return answer.status, json.loads(answer.read())
        finally:
            client.close()


def free_port():
    """A port free for TCP and for UDP: a host opens both."""
    while True:
        with socket.socket() as one, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as two:
            one.bind(("127.0.0.1", 0))
            with contextlib.suppress(OSError):
                two.bind(one.getsockname())
                return one.getsockname()[1]


def until(true, seconds=8):
    end = time.monotonic() + seconds
    while True:
        try:
            if true():
                return
        except PermissionError:  # Windows: a file read while it is replaced
            pass
        if time.monotonic() > end:
            raise AssertionError("it did not happen in time")
        time.sleep(0.02)


class Road:
    """What is between a node and its host: it passes everything on, and can lead somewhere else."""

    def __init__(self, test, port, source="127.0.0.1"):
        self.to, self.source, self.ends = port, source, []
        self.door = socket.create_server(("127.0.0.1", 0))
        self.port = self.door.getsockname()[1]
        test.addCleanup(self.close)
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        with contextlib.suppress(OSError):
            while True:
                one = self.door.accept()[0]
                other = socket.create_connection(("127.0.0.1", self.to), 5, (self.source, 0))
                other.settimeout(None)
                dead = threading.Event()
                self.ends.append((one, other, dead))
                for way in ((one, other, dead), (other, one, dead)):
                    threading.Thread(target=self.carry, args=way, daemon=True).start()

    @staticmethod
    def carry(one, other, dead):
        with contextlib.suppress(OSError):
            while True:
                data = one.recv(65536)
                if dead.is_set():
                    return  # nobody is told: that is what a machine that changes network does
                if not data:
                    return other.shutdown(socket.SHUT_WR)
                other.sendall(data)

    def lose(self):
        """The connections of now lead nowhere any more, without a word to either end."""
        for *_, dead in self.ends:
            dead.set()

    def close(self):
        with contextlib.suppress(OSError):  # on Linux, a closed door still lets one more in
            self.door.shutdown(socket.SHUT_RDWR)
        self.door.close()
        for one, other, _ in self.ends:
            tls.cut(one)
            tls.cut(other)


class Temporary(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="moawee-network-"))
        self.addCleanup(shutil.rmtree, self.folder, ignore_errors=True)
        said = io.StringIO()  # what the modules print is not the tests' output
        quiet = contextlib.redirect_stdout(said)
        quiet.__enter__()
        self.addCleanup(quiet.__exit__, None, None, None)
        self.said = said

    def refused(self, code, call, *arguments, **named):
        with self.assertRaises(connections.Error) as caught:
            call(*arguments, **named)
        self.assertEqual(caught.exception.code, code)
        return caught.exception


class Keys(Temporary):
    def keys(self, shared=""):
        return keys.Keys(self.folder / "keys.json", lambda: shared)

    @staticmethod
    def sent(key):
        return {"Authorization": "Bearer " + key}

    def test_without_a_key_access_is_free_and_with_one_it_is_asked(self):
        known = self.keys()
        known.check({})
        made = known.add({"name": " Handy "})
        self.assertRegex(made["key"], r"^mwc_[\w-]{43}$")
        self.assertEqual((made["id"], made["name"]), ("k_1", "Handy"))
        self.assertIn("first key", made["warning"])
        known.check(self.sent(made["key"]))
        for wrong in ({}, self.sent("mwc_wrong"), self.sent(""), {"Authorization": made["key"]}, self.sent("é")):
            self.assertEqual(self.refused("invalid_api_key", known.check, wrong).http, 401)
        self.assertNotIn("warning", known.add({"name": "phone"}))

    def test_a_key_is_never_kept_nor_given_again(self):
        known = self.keys()
        key = known.add({"name": "Handy"})["key"]
        text = (self.folder / "keys.json").read_text(encoding="utf-8")
        self.assertNotIn(key, text)
        self.assertNotIn(key[4:], text)
        self.assertEqual(set(known.cards()["keys"][0]), {"id", "name", "created", "last_used"})
        if os.name != "nt":
            self.assertEqual((self.folder / "keys.json").stat().st_mode & 0o777, 0o600)

    def test_keys_live_across_restarts_and_die_when_removed(self):
        one, two = (self.keys().add({"name": name})["key"] for name in ("a", "b"))
        known = self.keys()
        known.check(self.sent(one))
        self.assertEqual(known.cards()["keys"][0]["last_used"], time.strftime("%Y-%m-%d"))
        self.assertNotIn("warning", known.remove("k_1"))
        self.refused("invalid_api_key", self.keys().check, self.sent(one))
        self.keys().check(self.sent(two))
        self.refused("key_not_found", known.remove, "k_1")
        self.assertEqual(known.add({"name": "c"})["id"], "k_3")

    def test_the_shared_key_goes_on_working_as_one_more(self):
        known = self.keys("secret")
        known.check(self.sent("secret"))
        self.refused("invalid_api_key", known.check, {}, admin=True)  # asked everywhere, as before
        known.check(self.sent(known.add({"name": "Handy"})["key"]))
        self.refused("invalid_api_key", known.check, self.sent("secre"))

    def test_client_keys_do_not_lock_the_administration_out(self):
        known = self.keys()
        known.add({"name": "Handy"})
        known.check({}, admin=True)

    def test_a_damaged_file_never_opens_the_machine(self):
        (self.folder / "keys.json").write_text("{", encoding="utf-8")
        known = self.keys()
        self.refused("keys_unreadable", known.check, {})
        self.refused("keys_unreadable", known.add, {"name": "Handy"})
        self.assertEqual((self.folder / "keys.json").read_text(encoding="utf-8"), "{")

    def test_a_name_is_asked(self):
        for wrong in ({}, {"name": ""}, {"name": 3}, {"name": "a\nb"}, {"name": "a" * 61}):
            self.refused("invalid_body", self.keys().add, wrong)


@unittest.skipUnless(OPENSSL, "the openssl command is needed")
class Encrypted(Temporary):
    """Tests that open an encrypted port: one certificate for all, made once."""
    @classmethod
    def setUpClass(cls):
        cls.made = Path(tempfile.mkdtemp(prefix="moawee-certificate-"))
        with unittest.mock.patch.dict(os.environ, MOAWEE_OPENSSL=OPENSSL):
            tls.certificate(cls.made)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.made, ignore_errors=True)

    def machine(self, name, *models, **more):
        folder = self.folder / name
        if not (folder / "network").exists():
            shutil.copytree(self.made, folder / "network")
        made = Machine(self, folder, models, **more)
        made.folder = folder
        return made

    def pair(self, host, node, name="pc", **more):
        code = host.network.become_host().code({})["code"]
        node.network.join(dict({"code": code, "address": f"127.0.0.1:{host.network.port}", "name": name}, **more))
        self.connected(host, node)

    @staticmethod
    def connected(host, node):
        until(lambda: node.network.link and node.network.link.status == "online"
              and any(one.online and len(one.idle) == network.LINES for one in host.network.host.nodes.values()))

    def open(self, host, name, **data):
        elsewhere = host.network.elsewhere(Nothing())
        return elsewhere.open(elsewhere.find(name)[0], "/chat/completions", json.dumps(dict(data, model=name)).encode())


class Nothing:
    """A machine without a connection, as connections.Connections shows it."""
    def all(self):
        return {}

    def find(self, name, voice="", language=""):
        return None

    def listed(self, channel=None):
        return []


class Tls(Encrypted):
    def test_the_certificate_is_made_once_and_its_key_kept_private(self):
        before = (self.made / "host.key").read_bytes()
        self.assertEqual(tls.certificate(self.made), (self.made / "host.crt", self.made / "host.key"))
        self.assertEqual((self.made / "host.key").read_bytes(), before)
        self.assertEqual(sorted(path.name for path in self.made.iterdir()), ["host.crt", "host.key"])
        if os.name != "nt":
            self.assertEqual((self.made / "host.key").stat().st_mode & 0o777, 0o600)

    def test_without_openssl_the_reason_is_said(self):
        with unittest.mock.patch.dict(os.environ, MOAWEE_OPENSSL=""), \
                unittest.mock.patch.object(tls.shutil, "which", lambda name: None):
            self.assertIn("install openssl", self.refused("no_certificate", tls.certificate, self.folder).message)
        with unittest.mock.patch.dict(os.environ, MOAWEE_OPENSSL=str(self.folder / "absent")):
            self.refused("no_certificate", tls.certificate, self.folder)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_the_fingerprint_is_the_one_openssl_gives(self):
        der = ssl.PEM_cert_to_DER_cert((self.made / "host.crt").read_text())
        public = subprocess.run([OPENSSL, "x509", "-in", str(self.made / "host.crt"), "-pubkey", "-noout"],
                                capture_output=True, check=True).stdout
        key = subprocess.run([OPENSSL, "pkey", "-pubin", "-outform", "DER"], input=public, capture_output=True,
                             check=True).stdout
        import hashlib
        self.assertEqual(tls.fingerprint(der), hashlib.sha256(key).hexdigest())

    def test_another_key_is_refused_before_anything_is_said(self):
        host = self.machine("host")
        host.network.become_host()
        tls.connect("127.0.0.1", host.network.port, host.network.host.fingerprint).close()
        with self.assertRaises(tls.WrongKey):
            tls.connect("127.0.0.1", host.network.port, "0" * 64)

    def test_who_speaks_in_clear_or_not_at_all_holds_nobody(self):
        host = self.machine("host")
        host.network.become_host()
        silent = socket.create_connection(("127.0.0.1", host.network.port))
        self.addCleanup(silent.close)
        with socket.create_connection(("127.0.0.1", host.network.port), 5) as clear:
            clear.sendall(b"GET / HTTP/1.1\r\n\r\n")
            with contextlib.suppress(OSError):
                self.assertNotIn(b"HTTP/", clear.recv(100))
        tls.connect("127.0.0.1", host.network.port, timeout=3).close()

    def test_connections_are_limited(self):
        with unittest.mock.patch.object(tls, "CONNECTIONS", 1):
            host = self.machine("host")
            host.network.become_host()
        first = tls.connect("127.0.0.1", host.network.port)
        with self.assertRaises(OSError):
            tls.connect("127.0.0.1", host.network.port, timeout=3)
        tls.cut(first)
        until(lambda: self.opens(host))

    def test_one_address_does_not_take_every_place(self):
        with unittest.mock.patch.object(tls, "EACH", 1):
            host = self.machine("host")
            host.network.become_host()
            first = tls.connect("127.0.0.1", host.network.port)
            self.assertFalse(self.opens(host))
            with socket.create_connection(("127.0.0.1", host.network.port), 5, ("127.0.0.2", 0)) as other:
                context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
                context.wrap_socket(other).close()
            tls.cut(first)
            until(lambda: self.opens(host))
        until(lambda: not host.network.host.server.callers)

    def test_a_caller_that_does_not_say_who_it_is_is_cut_however_it_speaks(self):
        with unittest.mock.patch.object(tls, "STRANGER", 1):
            host, node = self.machine("host"), self.machine("node")
            self.pair(host, node)
            slow = [tls.connect("127.0.0.1", host.network.port), socket.create_connection(("127.0.0.1", host.network.port))]
            slow[0].sendall(b"POST /moawee/v1/link/join HTTP/1.1\r\nX: ")
            slow[1].sendall(b"\x16\x03\x01\x02\x00")
            started, left = time.monotonic(), list(slow)
            while left and time.monotonic() - started < 8:
                for one in list(left):
                    try:
                        one.sendall(b"a" if one is slow[0] else b"\x01")  # always a sign, never the end
                        one.settimeout(0.1)
                        if not one.recv(1):
                            left.remove(one)
                    except socket.timeout:
                        pass
                    except OSError:
                        left.remove(one)
            self.assertEqual(left, [])
            for one in slow:
                one.close()
        self.assertEqual(node.network.link.status, "online")  # a node is known: it stays
        self.assertGreater(time.monotonic() - started, 0.5)

    @staticmethod
    def opens(host):
        try:
            tls.connect("127.0.0.1", host.network.port, timeout=3).close()
            return True
        except OSError:
            return False


class Pairing(Encrypted):
    def test_a_machine_alone_is_left_as_it_was(self):
        alone = self.machine("alone")
        nothing = Nothing()
        self.assertEqual((alone.network.role, alone.network.about()), ("standalone", {}))
        self.assertIs(alone.network.elsewhere(nothing), nothing)
        self.assertFalse((alone.folder / "network" / "network.json").exists())
        with self.assertRaises(OSError):  # its encrypted port is closed
            socket.create_connection(("127.0.0.1", alone.network.port), 1)
        self.assertEqual(alone.ask("GET", "/moawee/v1/nodes")[1]["error"]["code"], "not_a_host")

    def test_a_code_pairs_one_machine_once(self):
        host, node, other = self.machine("host"), self.machine("node", model("piper", "tts")), self.machine("other")
        status, code = host.ask("POST", "/moawee/v1/nodes/codes", {"name": "Phone"})
        self.assertEqual((status, code["expires_in_s"]), (200, 600))
        self.assertRegex(code["code"], r"^[2-9A-Z]{4}-[2-9A-Z]{4}-[2-9A-Z]{4}$")
        address = f"127.0.0.1:{host.network.port}"
        status, paired = node.ask("POST", "/moawee/v1/network/join",
                                  {"code": code["code"].lower().replace("-", " "), "address": address})
        self.assertEqual((status, paired["role"], paired["host"]["node"]), (200, "node", "phone"))
        self.connected(host, node)
        nodes = host.ask("GET", "/moawee/v1/nodes")[1]["nodes"]
        self.assertEqual([(one["id"], one["name"], one["status"]) for one in nodes], [("phone", "Phone", "online")])
        self.assertEqual(host.network.about(), {"role": "host", "nodes": 1})
        status, refused = other.ask("POST", "/moawee/v1/network/join", {"code": code["code"], "address": address})
        self.assertEqual((status, refused["error"]["code"], other.network.role), (403, "pairing_refused", "standalone"))

    def test_neither_the_code_nor_the_keys_are_written_or_sent(self):
        host, node = self.machine("host"), self.machine("node")
        said, post = [], network.post
        with unittest.mock.patch.object(network, "post", lambda sock, path, data, key=None: (
                said.append(json.dumps(data)), post(sock, path, data, key))[1]):
            code = host.network.become_host().code({})["code"]
            node.network.join({"code": code, "address": f"127.0.0.1:{host.network.port}", "name": "pc"})
        key = node.network.settings["host"]["key"]
        written = "".join(path.read_text(encoding="utf-8") for path in (host.folder / "network").glob("*.json"))
        for hidden in (code, code.replace("-", ""), key):
            self.assertNotIn(hidden, "".join(said) + written + json.dumps(host.network.host.cards())
                             + json.dumps(node.network.card()) + self.said.getvalue())
        self.assertIn(keys.digest(key), written)

    def test_a_code_dies_after_ten_minutes(self):
        host, node = self.machine("host"), self.machine("node")
        code = host.network.become_host().code({})["code"]
        host.network.host.codes = [(of, time.monotonic() - 1, name) for of, _, name in host.network.host.codes]
        self.refused("pairing_refused", node.network.join,
                     {"code": code, "address": f"127.0.0.1:{host.network.port}"})

    def test_a_code_used_by_two_machines_at_once_pairs_one(self):
        host = self.machine("host")
        code, nodes = host.network.become_host().code({})["code"], [self.machine(name) for name in "abcd"]
        said = []

        def one(node):
            try:
                said.append(node.network.join({"code": code, "address": f"127.0.0.1:{host.network.port}"})["role"])
            except connections.Error as error:
                said.append(error.code)
        together = [threading.Thread(target=one, args=(node,)) for node in nodes]
        for thread in together:
            thread.start()
        for thread in together:
            thread.join(20)
        self.assertEqual(sorted(said), ["node"] + ["pairing_refused"] * 3)
        self.assertEqual(len(host.network.host.nodes), 1)

    def test_a_machine_that_guesses_is_no_longer_heard(self):
        host, node = self.machine("host"), self.machine("node")
        right = {"code": host.network.become_host().code({})["code"], "address": f"127.0.0.1:{host.network.port}"}
        with unittest.mock.patch.object(network, "TRIES", 3):
            for _ in range(3):
                self.refused("pairing_refused", node.network.join, dict(right, code="AAAA-BBBB-CCCC"))
            self.assertEqual(self.refused("too_many_tries", node.network.join, right).http, 429)
            wrong = host.network.host.wrong
            self.assertEqual(list(wrong), ["127.0.0.1"])
            wrong["127.0.0.2"] = wrong.pop("127.0.0.1")  # another machine's faults are not this one's
            self.assertEqual(node.network.join(right)["role"], "node")

    def test_a_machine_that_takes_the_name_of_another_takes_nothing_else(self):
        host, one, other = self.machine("host"), self.machine("one", model("piper", "tts")), self.machine("other")
        self.pair(host, one, "Phone")
        put = {"assigned": [{"model": "piper", "node": "phone", "fallback": False}]}
        self.assertEqual(host.ask("PUT", "/moawee/v1/placement", put), (200, put))
        nodes = host.network.host.nodes
        other.network.join({"code": host.network.host.code({})["code"], "address": f"127.0.0.1:{host.network.port}",
                            "name": "Phone"})
        self.assertEqual(sorted(nodes_id for nodes_id in host.network.host.nodes), ["phone", "phone-2"])
        self.assertIs(host.network.host.nodes["phone"], nodes["phone"])
        self.assertEqual(host.network.placed("piper")[0]["id"], "phone")
        other.network.leave()  # it can only leave for itself
        self.assertEqual(list(host.network.host.nodes), ["phone"])
        host.network.host.revoke("phone")
        self.pair(host, other, "Phone")  # and the name, once free, comes without what it had
        self.assertEqual((list(host.network.host.nodes), host.network.placed("piper")), (["phone"], None))

    def test_a_key_opens_one_door_only(self):
        host, node = self.machine("host"), self.machine("node")
        self.pair(host, node)
        client, own = host.network.keys.add({"name": "Handy"})["key"], node.network.settings["host"]["key"]
        with contextlib.closing(tls.connect("127.0.0.1", host.network.port)) as sock:
            self.assertEqual(network.post(sock, "/moawee/v1/link/heartbeat", {"models": []}, client)[0], 401)
        self.refused("invalid_api_key", host.network.keys.check, {"Authorization": "Bearer " + own})
        host.network.host.revoke("pc")
        for path in ("heartbeat", "line", "leave"):  # and a revoked one opens none
            with contextlib.closing(tls.connect("127.0.0.1", host.network.port)) as sock:
                self.assertEqual(network.post(sock, "/moawee/v1/link/" + path, {"models": []}, own)[0], 401)

    def test_a_machine_that_became_a_host_meanwhile_is_not_made_a_node(self):
        host, node = self.machine("host"), self.machine("node")
        password = "a long enough one"
        host.network.change({"password": password})
        with unittest.mock.patch.object(network, "ASK_AGAIN", 0.3):
            node.network.join({"password": password, "address": f"127.0.0.1:{host.network.port}"})
            post = network.post

            def late(sock, path, *said):  # the click on one side, the first pairing code on the other
                answer = post(sock, path, *said)
                if path.endswith("join") and answer[0] == 200:
                    node.network.become_host()
                return answer
            with unittest.mock.patch.object(network, "post", late):
                host.network.host.accept(host.network.host.cards()["asking"][0]["id"])
                until(lambda: node.network.trying["status"] == "refused")
        self.assertEqual((node.network.role, node.network.link), ("host", None))
        self.assertEqual(host.network.host.nodes, {})

    def test_a_machine_that_poses_as_the_host_gets_nothing(self):
        """It sits between the two and passes everything on: the proofs name another key than the host's."""
        host, node = self.machine("host"), self.machine("node")
        code = host.network.become_host().code({})["code"]
        thief = self.folder / "thief"
        thief.mkdir()
        with unittest.mock.patch.dict(os.environ, MOAWEE_OPENSSL=OPENSSL):
            tls.certificate(thief)

        class Between(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                sock = tls.connect("127.0.0.1", host.network.port)
                status, answer = network.post(sock, self.path, data)
                sock.close()
                self.send_response(status)
                self.end_headers()
                self.wfile.write(json.dumps(answer).encode())
        between = tls.Server(("127.0.0.1", 0), Between, thief)
        threading.Thread(target=between.serve_forever, daemon=True).start()
        self.addCleanup(between.server_close)
        self.addCleanup(between.shutdown)
        self.refused("pairing_refused", node.network.join,
                     {"code": code, "address": f"127.0.0.1:{between.server_address[1]}"})
        self.assertEqual((host.network.host.nodes, node.network.role), ({}, "standalone"))
        self.assertEqual(len(host.network.host.codes), 1)  # the code still works for the real pairing

    def test_a_false_host_that_accepts_anything_is_not_believed(self):
        node = self.machine("node")

        class Yes(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"node": "pc", "name": "pc", "key": "mwn_x", "proof": "0" * 64}).encode())
        false = tls.Server(("127.0.0.1", 0), Yes, self.made)
        threading.Thread(target=false.serve_forever, daemon=True).start()
        self.addCleanup(false.server_close)
        self.addCleanup(false.shutdown)
        self.refused("wrong_host", node.network.join,
                     {"code": "J7KQ-2M9X-TR4C", "address": f"127.0.0.1:{false.server_address[1]}"})
        self.assertEqual(node.network.role, "standalone")

    def test_a_network_password_is_asked_with_the_code(self):
        host, node = self.machine("host"), self.machine("node")
        self.assertEqual(host.ask("PUT", "/moawee/v1/network", {"password": "short"})[1]["error"]["code"],
                         "password_too_short")
        password = "a long enough one"
        self.assertTrue(host.ask("PUT", "/moawee/v1/network", {"password": password})[1]["has_password"])
        self.assertNotIn(password, (host.folder / "network" / "network.json").read_text(encoding="utf-8"))
        code = {"code": host.network.host.code({})["code"], "address": f"127.0.0.1:{host.network.port}"}
        self.refused("pairing_refused", node.network.join, code)
        self.refused("pairing_refused", node.network.join, dict(code, password="another long one"))
        self.assertEqual(node.network.join(dict(code, password=password))["role"], "node")

    def test_the_password_alone_waits_for_a_click(self):
        host, node = self.machine("host"), self.machine("node")
        host.network.become_host()
        asked = {"password": "a long enough one", "address": f"127.0.0.1:{host.network.port}", "name": "Phone"}
        self.refused("pairing_refused", node.network.join, asked)  # off until the host has a password
        host.network.change({"password": asked["password"]})
        self.refused("pairing_refused", node.network.join, dict(asked, password="not the right one"))
        with unittest.mock.patch.object(network, "ASK_AGAIN", 0.05):
            self.assertEqual(node.network.join(asked)["status"], "asking")
            self.assertEqual((host.network.host.nodes, node.network.role), ({}, "standalone"))
            waiting = host.ask("GET", "/moawee/v1/nodes")[1]["asking"]
            self.assertEqual([one["name"] for one in waiting], ["Phone"])
            time.sleep(0.3)  # it goes on asking, and nothing happens without the click
            self.assertEqual(host.network.host.nodes, {})
            self.assertEqual(host.ask("POST", f"/moawee/v1/nodes/{waiting[0]['id']}/accept")[0], 200)
            until(lambda: node.network.link)
        self.connected(host, node)
        self.assertEqual(host.ask("GET", "/moawee/v1/nodes")[1]["asking"], [])

    def test_versions_that_differ_are_refused(self):
        host, node = self.machine("host"), self.machine("node", spec=3)
        code = host.network.become_host().code({})["code"]
        error = self.refused("spec_mismatch", node.network.join,
                             {"code": code, "address": f"127.0.0.1:{host.network.port}"})
        self.assertIn("update", error.message)

    def test_one_level_only(self):
        host, node, third = self.machine("host"), self.machine("node"), self.machine("third")
        self.pair(host, node)
        self.assertEqual(node.ask("POST", "/moawee/v1/nodes/codes", {})[1]["error"]["code"], "already_a_node")
        self.pair(host, third, "third")
        self.refused("already_paired", host.network.join, {"code": "x", "address": "127.0.0.1"})
        self.refused("already_paired", node.network.join, {"code": "x", "address": "127.0.0.1"})

    def test_wrong_joins_are_said_in_plain_words(self):
        node = self.machine("node")
        self.refused("invalid_body", node.network.join, {})
        for wrong in ("http://", "a/b", 3, "host:99999", "user@host"):
            self.refused("invalid_body", node.network.join, {"code": "x", "address": wrong})
        self.refused("host_unreachable", node.network.join, {"code": "x", "address": f"127.0.0.1:{free_port()}"})
        self.assertEqual(network.split_address("192.168.1.40"), ("192.168.1.40", network.PORT))
        self.assertEqual(network.split_address("https://pi.lan:9000/"), ("pi.lan", 9000))

    def test_administration_is_for_the_machine_itself(self):
        host = self.machine("host")

        class Far:
            client_address, server, headers = ("192.168.1.9", 5), None, {}
        for method, path in (("GET", "keys"), ("GET", "nodes"), ("POST", "nodes/codes"), ("GET", "network"),
                             ("PUT", "network"), ("POST", "network/join"), ("DELETE", "nodes/pc")):
            self.refused("local_only", host.network.route(method, "/moawee/v1/" + path), Far)
        self.assertIsNone(host.network.route("GET", "/v1/models"))
        self.assertIsNone(host.network.route("GET", "/moawee/v1/connections"))
        self.assertIsNone(host.network.route("DELETE", "/moawee/v1/nodes"))

    def test_the_encrypted_port_gives_nothing_without_a_key(self):
        host, node = self.machine("host"), self.machine("node")
        self.pair(host, node)
        for method, path, key in (("GET", "/v1/models", None), ("POST", "/v1/chat/completions", None),
                                  ("POST", "/moawee/v1/link/line", "mwn_wrong"), ("GET", "/health", None),
                                  ("POST", "/moawee/v1/link/heartbeat", None), ("PUT", "/moawee/v1/network", None)):
            client = http.client.HTTPConnection("host", timeout=5)
            client.sock = tls.connect("127.0.0.1", host.network.port)
            client.request(method, path, b"{}", {"Authorization": "Bearer " + key} if key else {})
            answer = client.getresponse()
            self.assertEqual((path, answer.status), (path, 401))
            self.assertEqual(answer.getheader("Server"), "MoaWee")
            client.close()

    def test_a_damaged_network_file_does_not_start_an_open_machine(self):
        (self.folder / "node" / "network").mkdir(parents=True)
        (self.folder / "node" / "network" / "network.json").write_text('{"role": "node"}', encoding="utf-8")
        with self.assertRaises(SystemExit):
            network.Network(self.folder / "node", None, None)


class Order(Encrypted):
    """Several nodes have the same model: who is asked first, who comes next, and who has the voice."""

    def setUp(self):
        super().setUp()
        self.host = self.machine("host")
        french, both = {"siwis": {"language": "fr"}}, {"siwis": {"language": "fr"}, "en-us": {"language": "en"}}
        self.phone = self.machine("phone", model("piper", "tts", voices=french))
        self.desk = self.machine("desk", model("piper", "tts", voices=both), model("chat", "llm"))
        self.pair(self.host, self.phone, "phone")
        self.pair(self.host, self.desk, "desk")
        self.nodes = self.host.network.host.nodes
        until(lambda: all(len(node.idle) == network.LINES for node in self.nodes.values()))

    def place(self, *assigned):
        return self.host.ask("PUT", "/moawee/v1/placement", {"assigned": list(assigned)})

    def who(self, *wanted):
        placed = self.host.network.placed("piper", *wanted)
        return placed and placed[0]["id"]

    def test_the_next_one_answers_when_the_first_cannot(self):
        order = {"model": "piper", "node": "phone", "fallback": True, "then": ["desk"]}
        self.assertEqual(self.place(order), (200, {"assigned": [order]}))
        self.assertEqual(self.desk.seen, [])  # it holds no memory for it: only the first one does
        self.assertEqual(self.who(), "phone")
        with self.host.network.host.changed:  # no sign of life meanwhile
            self.assertTrue(self.host.network.replaced(network.lost(self.nodes["phone"], OSError("gone"))))
            self.assertEqual(self.who(), "desk")
            self.assertTrue(self.host.network.replaced(network.lost(self.nodes["desk"], OSError("gone"))))
            self.assertIsNone(self.who())  # the host's turn, if it has the model
        until(lambda: self.who() == "phone")
        self.phone.stop()
        until(lambda: self.who() == "desk")
        saved = json.loads(self.host.network.host.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["assigned"], [order])

    def test_the_order_is_read_again_at_the_start(self):
        order = {"model": "piper", "node": "desk", "fallback": True, "then": ["phone"]}
        self.place(order)
        self.host.stop()
        again = self.machine("host")
        self.assertEqual(again.ask("GET", "/moawee/v1/placement"), (200, {"assigned": [order]}))

    def test_a_node_removed_leaves_its_place_to_the_next(self):
        self.place({"model": "piper", "node": "phone", "then": ["desk"]})
        self.assertEqual(self.host.ask("DELETE", "/moawee/v1/nodes/phone")[0], 200)
        self.assertEqual(self.host.ask("GET", "/moawee/v1/placement")[1]["assigned"],
                         [{"model": "piper", "node": "desk", "fallback": True}])

    def test_a_node_without_the_voice_is_passed_over(self):
        self.place({"model": "piper", "node": "phone", "then": ["desk"]})
        self.assertEqual([self.who("siwis"), self.who("", "fr"), self.who("en-us"), self.who("", "en")],
                         ["phone", "phone", "desk", "desk"])
        self.assertIsNone(self.who("", "ja"))
        self.assertFalse(self.nodes["phone"].out)  # it failed nothing: it keeps the rest of its work
        self.place({"model": "piper", "node": "phone", "then": []})
        self.assertIsNone(self.who("", "en"))  # the host's turn
        self.place({"model": "piper", "node": "phone", "fallback": False})
        self.assertEqual(self.who("", "fr"), "phone")
        said = self.refused("service_unavailable", self.who, "", "en")
        self.assertEqual(said.message, "phone has no voice « en », and no other machine may take over")
        self.assertFalse(self.host.network.replaced(said))

    def test_a_host_without_the_model_asks_a_node_that_has_the_voice(self):
        elsewhere = self.host.network.elsewhere(Nothing())
        self.assertEqual(elsewhere.find("piper", "", "en")[0]["id"], "desk")
        self.assertEqual(elsewhere.find("piper", "en-us")[0]["id"], "desk")
        self.assertIsNotNone(elsewhere.find("piper", "", "ja"))  # nobody has it: a node says so itself

    def test_an_order_not_said_is_kept_and_a_wrong_one_refused(self):
        order = {"model": "piper", "node": "phone", "fallback": True, "then": ["desk"]}
        self.place(order)
        self.assertEqual(self.place({"model": "piper", "node": "phone"})[1]["assigned"], [order])  # an older page
        for code, wrong in (("invalid_body", {"then": "desk"}), ("invalid_body", {"then": ["phone"]}),
                            ("invalid_body", {"then": ["desk", "desk"]}), ("invalid_body", {"then": [1]}),
                            ("invalid_body", {"then": ["desk"], "fallback": False}),
                            ("node_not_found", {"then": ["no"]})):
            self.assertEqual(self.place({"model": "piper", "node": "phone", **wrong})[1]["error"]["code"], code)
        self.assertEqual(self.place({"model": "chat", "node": "desk", "then": ["phone"]})[1]["error"]["code"],
                         "model_not_found")
        self.assertEqual(self.host.ask("GET", "/moawee/v1/placement")[1]["assigned"], [order])
        self.desk.models = [one for one in self.desk.models if one["id"] != "piper"]
        until(lambda: "piper" not in self.nodes["desk"].models)
        self.assertEqual(self.place(order)[0], 200)  # the next one lost the model: other choices still pass
        self.assertEqual(self.who("en-us"), None)
        self.assertEqual(self.place({"model": "piper", "node": "phone", "fallback": False})[1]["assigned"],
                         [{"model": "piper", "node": "phone", "fallback": False}])


class Lines(Encrypted):
    def setUp(self):
        super().setUp()
        self.host = self.machine("host")
        self.node = self.machine("node", model("piper", "tts"), model("stream", "llm"), model("refused", "llm"),
                                 model("cut", "llm"), model("long", "llm"), model("slow", "llm"),
                                 model("lmstudio/gemma", "llm", connection="lmstudio"),
                                 {"id": "transcription", "object": "model"}, model("missing", "tts", installed=False))
        self.pair(self.host, self.node)
        self.elsewhere = self.host.network.elsewhere(Nothing())

    def test_the_models_of_a_node_are_served_under_their_own_names(self):
        listed = {entry["id"]: (channels, node["name"]) for node, entry, channels in self.elsewhere.listed()}
        self.assertEqual(set(listed), {"piper", "stream", "refused", "cut", "long", "slow", "lmstudio/gemma"})
        self.assertEqual(listed["piper"], (["tts"], "pc"))
        self.assertEqual([entry["id"] for _, entry, _ in self.elsewhere.listed("tts")], ["piper"])
        node, name = self.elsewhere.find("LMStudio/Gemma")
        self.assertEqual((node["node"], name), (True, "lmstudio/gemma"))
        self.assertIsNone(self.elsewhere.find("unknown"))
        self.assertTrue(self.elsewhere.lists(node, name))
        card = next(entry["card"] for _, entry, _ in self.elsewhere.listed("tts"))
        self.assertEqual((card["memory_mb"], "active" in card, "locked" in card), (100, False, False))

    def test_a_request_and_its_answer_cross_unchanged(self):
        for turn in range(5):  # one after the other: the lines serve again
            with self.open(self.host, "piper", input="Bonjour é", turn=turn) as answer:
                self.assertEqual(json.loads(answer.read()), {"echo": {"input": "Bonjour é", "turn": turn, "model": "piper"}})
        path, _, from_host, headers = self.node.seen[-1]
        self.assertEqual((path, from_host), ("/v1/chat/completions", True))
        self.assertNotIn("Authorization", headers)

    def place(self, *assigned):
        return self.host.ask("PUT", "/moawee/v1/placement", {"assigned": list(assigned)})

    def test_a_model_is_put_on_a_node(self):
        there = {"model": "piper", "node": "pc", "fallback": True}
        self.assertEqual(self.host.ask("GET", "/moawee/v1/placement"), (200, {"assigned": []}))
        self.assertIsNone(self.host.network.placed("piper"))
        self.assertEqual(self.place(there), (200, {"assigned": [there]}))
        self.assertEqual([seen[:2] for seen in self.node.seen],  # the node makes it its channel's, and keeps it
                         [("/moawee/v1/channels/tts", {"model": "piper"}), ("/moawee/v1/channels/tts", {"warm": True})])
        node, name = self.host.network.placed("Piper")
        self.assertEqual((node["id"], name), ("pc", "piper"))
        self.assertEqual(self.place(there)[0], 200)
        self.assertEqual(len(self.node.seen), 2)  # nothing to do again
        self.assertEqual(json.loads(self.host.network.host.path.read_text(encoding="utf-8"))["assigned"], [there])
        self.assertEqual(self.place(), (200, {"assigned": []}))
        self.assertEqual(self.node.seen[-1][:2], ("/moawee/v1/channels/tts", {"warm": False}))
        self.assertIsNone(self.host.network.placed("piper"))

    def test_a_node_that_is_away_is_replaced_only_if_the_user_said_so(self):
        gemma = {"model": "lmstudio/gemma", "node": "pc", "fallback": False}
        self.assertEqual(self.place({"model": "piper", "node": "pc", "fallback": True}, gemma)[0], 200)
        self.assertEqual(len(self.node.seen), 2)  # what a node is connected to is not kept in memory
        self.node.stop()
        until(lambda: not self.host.network.placed("piper"))
        self.assertEqual(self.host.network.placed("lmstudio/gemma")[1], "lmstudio/gemma")
        self.assertEqual(self.host.ask("DELETE", "/moawee/v1/nodes/pc")[0], 200)
        self.assertEqual(self.host.ask("GET", "/moawee/v1/placement"), (200, {"assigned": []}))

    def test_another_machine_takes_over_unless_the_user_said_no(self):
        there = {"model": "piper", "node": "pc"}
        self.assertEqual(self.place(there)[1]["assigned"], [dict(there, fallback=True)])
        self.assertEqual(self.place(dict(there, fallback=False))[1]["assigned"], [dict(there, fallback=False)])
        self.assertEqual(self.place(there)[1]["assigned"], [dict(there, fallback=False)])  # the choice stays

    def test_a_node_that_fails_is_replaced_until_its_next_sign_of_life(self):
        self.place({"model": "piper", "node": "pc", "fallback": True})
        network_ = self.host.network
        with self.assertRaises(connections.Error) as refused:
            self.open(self.host, "refused")
        self.assertFalse(network_.replaced(refused.exception))  # it said no: that is an answer
        with network_.host.changed:
            with self.assertRaises(connections.Error) as broken:
                network_.host.ask(network_.host.nodes["pc"], "POST", "/v1/chat/completions", b'{"model": "broken"}')
            self.assertEqual(broken.exception.code, "service_error")
            self.assertTrue(network_.replaced(broken.exception))  # its engine died, as when it is being stopped
        node = network_.host.nodes["pc"]
        failure = network.lost(node, OSError("gone"))
        with network_.host.changed:  # no sign of life meanwhile
            self.assertTrue(network_.replaced(failure))
            self.assertIsNone(network_.placed("piper"))
        until(lambda: network_.placed("piper"))
        self.place({"model": "piper", "node": "pc", "fallback": False})
        self.assertFalse(network_.replaced(failure))

    def test_a_channel_that_only_an_absent_node_serves(self):
        network_ = self.host.network
        node = network_.host.nodes["pc"]
        network_.absent("tts")  # it is there: nothing to say
        self.place({"model": "piper", "node": "pc", "fallback": True})
        with network_.host.changed:  # it failed, and no sign of life came since: it is not asked again
            network_.replaced(network.lost(node, OSError("gone")))
            self.assertEqual(self.elsewhere.listed("tts"), [])
            self.refused("node_offline", network_.absent, "tts")
        self.node.stop()
        node.seen = None
        self.assertEqual(self.refused("node_offline", network_.absent, "llm").message, "pc is not connected")
        network_.absent("image")  # no node ever had it: that is another reason
        self.machine("alone").network.absent("tts")

    def test_a_placement_that_cannot_be_is_refused_and_changes_nothing(self):
        for code, wrong in (("node_not_found", [{"model": "piper", "node": "no"}]),
                            ("model_not_found", [{"model": "missing", "node": "pc"}]),
                            ("insufficient_memory", [{"model": "refused", "node": "pc"}]),
                            ("invalid_body", [{"model": "stream", "node": "pc"}, {"model": "cut", "node": "pc"}]),
                            ("invalid_body", [{"model": "piper", "node": "pc"}] * 2),
                            ("invalid_body", [{"model": "piper", "node": "pc", "fallback": 1}]),
                            ("invalid_body", ["piper"])):
            self.assertEqual(self.place(*wrong)[1]["error"]["code"], code)
        self.assertEqual(self.host.ask("PUT", "/moawee/v1/placement", {})[1]["error"]["code"], "invalid_body")
        self.assertEqual(self.host.ask("GET", "/moawee/v1/placement"), (200, {"assigned": []}))

    def test_a_stream_comes_piece_by_piece(self):
        self.node.gate.clear()
        with self.open(self.host, "stream") as answer:
            self.assertEqual(answer.headers["Content-Type"], "text/event-stream")
            self.assertEqual(answer.read1(100), b"data: one\n\n")  # the second is not written yet
            self.node.gate.set()
            self.assertEqual(answer.read1(100), b"data: two\n\n")
            self.assertEqual(answer.read1(100), b"")

    def test_a_stream_cut_in_the_middle_is_not_a_whole_one(self):
        with self.open(self.host, "cut") as answer:
            self.assertEqual(answer.read1(100), b"data: one\n\n")
            self.assertEqual(self.refused("node_lost", answer.read1, 100).http, 502)

    def test_a_client_that_leaves_stops_the_node(self):
        self.node.gate.clear()
        with self.open(self.host, "long") as answer:
            answer.read1(100)
        self.assertTrue(self.node.left.wait(5))

    def test_the_refusals_of_a_node_are_passed_on(self):
        error = self.refused("insufficient_memory", self.open, self.host, "refused")
        self.assertEqual((error.http, error.message), (503, "refused needs 900 MB: 100 MB are free"))
        self.open(self.host, "piper").read()

    def test_many_requests_at_once(self):
        self.node.gate.clear()
        answers, failed = [], []

        def one():
            try:
                with self.open(self.host, "stream") as answer:
                    answers.append(b"".join(iter(lambda: answer.read1(100), b"")))
            except connections.Error as error:
                failed.append(error)
        together = [threading.Thread(target=one) for _ in range(8)]
        for thread in together:
            thread.start()
        until(lambda: len(self.node.seen) == 8)  # all of them are being served at the same time
        self.node.gate.set()
        for thread in together:
            thread.join(10)
        self.assertEqual((failed, answers), ([], [b"data: one\n\ndata: two\n\n"] * 8))

    def test_no_line_in_time_is_said(self):
        with unittest.mock.patch.object(network, "WAIT_LINE", 0.2), \
                unittest.mock.patch.object(self.node.network.link, "supply", lambda: None):
            node = self.host.network.host.nodes["pc"]
            self.host.network.host.cut(node)
            self.assertIn("opened no line", self.refused("node_offline", self.open, self.host, "piper").message)

    def test_a_node_that_left_is_not_said_to_be_busy(self):
        with unittest.mock.patch.object(network, "WAIT_LINE", 0.2), \
                unittest.mock.patch.object(self.node.network.link, "supply", lambda: None):
            node = self.host.network.host.nodes["pc"]
            node.gone = True  # its lines all closed, and none came back while the request waited
            self.host.network.host.cut(node)
            self.assertIn("is not connected", self.refused("node_offline", self.open, self.host, "piper").message)

    def test_lines_that_died_in_silence_are_replaced(self):
        node = self.host.network.host.nodes["pc"]
        self.host.network.host.cut(node)  # the node sees them end, and its next sign of life opens others
        self.open(self.host, "piper").read()

    def test_a_line_that_reaches_its_age_is_renewed_at_once(self):
        node = self.host.network.host.nodes["pc"]
        with unittest.mock.patch.object(self.node.network.link.handler, "timeout", 1.2):
            self.host.network.host.cut(node)
            until(lambda: len(node.idle) == network.LINES)
            first = set(node.idle)
            until(lambda: len(set(node.idle) - first) == network.LINES)
            self.open(self.host, "piper").read()

    def test_a_node_that_falls_silent_is_away_and_its_requests_fail_at_once(self):
        self.node.gate.clear()
        node = self.host.network.host.nodes["pc"]
        with self.open(self.host, "stream") as answer:
            answer.read1(100)
            link = self.node.network.link
            link.stopped.set()  # it says nothing more, and its lines stay open: a machine asleep
            link.wake.set()
            time.sleep(0.8)
            started = time.monotonic()
            node.seen = time.monotonic() - network.AWAY - 1
            self.refused("node_lost", answer.read1, 100)
            self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.elsewhere.listed(), [])
        found = self.elsewhere.find("piper")  # still known by its name, so that the refusal can say why
        self.assertIn("pc is not connected, last heard", self.refused("node_offline", self.elsewhere.lists, *found).message)
        self.refused("node_offline", self.open, self.host, "piper")
        self.node.gate.set()

    @unittest.mock.patch.object(network, "WORKING", 0.1)
    @unittest.mock.patch.object(network, "SILENT", 1.2)
    def test_a_request_is_taken_back_from_a_silent_node_only_if_another_can_do_it(self):
        host, answers = self.host.network.host, []

        def slow(again):
            entry = dict(host.nodes["pc"].entry, again=again)
            try:
                with host.open(entry, "/chat/completions", b'{"model": "slow"}', timeout=20) as answer:
                    answers.append(json.loads(answer.read())["echo"]["model"])
            except connections.Error as error:
                answers.append(error.code)

        def start(again):
            self.node.gate.clear()
            thread = threading.Thread(target=slow, args=(again,), daemon=True)
            thread.start()
            self.addCleanup(thread.join, 10)
            return thread

        busy = start(True)
        time.sleep(3)  # far longer than a silence: the node says that it works
        self.assertEqual(answers, [])
        self.node.gate.set()
        busy.join(10)
        self.assertEqual(answers, ["slow"])

        waited, taken = start(False), start(True)
        until(lambda: len(host.nodes["pc"].busy) == 2)
        self.node.network.link.stopped.set()  # it vanishes, and its lines stay open
        taken.join(5)
        self.assertEqual(answers, ["slow", "node_lost"])
        self.node.gate.set()
        waited.join(10)
        self.assertEqual(answers, ["slow", "node_lost", "slow"])

    def test_the_host_hears_what_changes_on_a_node(self):
        self.node.models[0]["loaded"] = True
        self.node.models.append(model("kokoro", "tts"))
        with unittest.mock.patch.object(keys, "write_private", side_effect=OSError("busy")):
            until(lambda: self.elsewhere.find("kokoro"))  # a write that fails is done again at the next one
        self.assertTrue(self.elsewhere.loaded(*self.elsewhere.find("piper")))
        until(lambda: "kokoro" in (self.host.folder / "network" / "nodes.json").read_text(encoding="utf-8"))

    def test_a_node_whose_address_changes_is_served_again_at_once(self):
        """Its connections lead nowhere any more, and nothing tells either end so."""
        road = Road(self, self.host.network.port, "127.0.0.2")
        third = self.machine("third", model("kokoro", "tts"), model("slow", "llm"))
        code = self.host.network.host.code({})["code"]
        third.network.join({"code": code, "address": f"127.0.0.1:{road.port}", "name": "third"})
        node, link = self.host.network.host.nodes["third"], third.network.link
        until(lambda: node.online and len(node.idle) == network.LINES)
        connect = link.connect

        def impatient():  # a sign of life is not waited for 10 s
            sock = connect()
            sock.settimeout(1)
            return sock
        link.connect = impatient
        entry, failed = dict(node.entry, again=False), []
        third.gate.clear()

        def one():
            try:
                self.host.network.host.open(entry, "/chat/completions", b'{"model": "slow"}', timeout=60).read()
            except connections.Error as error:
                failed.append(error.code)
        waiting = threading.Thread(target=one)
        waiting.start()
        until(lambda: node.busy)
        before = set(node.idle) | set(node.busy)

        road.lose()
        road.source = "127.0.0.3"
        waiting.join(12)  # the request in hand is lost, and known to be so
        self.assertEqual(failed, ["node_lost"])
        until(lambda: len(node.idle) == network.LINES)
        self.assertEqual({network.comes_from(line) for line in node.idle}, {"127.0.0.3"})
        self.assertFalse(before & set(node.idle))
        third.gate.set()
        until(lambda: not link.work)
        started = time.monotonic()
        for _ in range(3):
            self.host.network.host.open(entry, "/audio/speech", b'{"model": "kokoro"}').read()
        self.assertLess(time.monotonic() - started, 2)
        self.assertEqual({line.calls for line in link.ready}, {link.calls})  # no dead line is counted as a good one

    def test_a_host_that_restarts_finds_its_nodes_again(self):
        port = self.host.network.port
        self.host.network.stop()
        again = network.Network(self.host.folder, self.host.network.handler, self.host.describe, address="127.0.0.1",
                                port=port)
        self.addCleanup(again.stop)
        again.start()
        self.assertEqual((again.role, again.host.nodes["pc"].online), ("host", False))
        self.assertTrue(again.host.find("piper"))
        self.assertEqual(again.host.listed(), [])
        until(lambda: again.host.nodes["pc"].online and again.host.nodes["pc"].idle, 30)
        self.host.network = again
        self.open(self.host, "piper").read()

    def test_a_node_answers_its_host_and_itself_only(self):
        class Far:
            client_address, server, headers = ("192.168.1.9", 5), None, {}
        self.assertEqual(self.refused("node_only", self.node.network.check, Far).http, 403)
        self.assertEqual(self.node.ask("POST", "/v1/chat/completions", {"model": "piper"})[0], 200)
        self.assertEqual(self.node.network.about(), {"role": "node"})

    def test_nothing_a_client_sends_makes_it_the_host(self):
        self.node.ask("POST", "/v1/chat/completions", {"model": "piper"}, Host="host", **{"X-Forwarded-For": "host"})
        self.assertFalse(self.node.seen[-1][2])

    def test_a_channel_of_a_node_is_set_from_the_host(self):
        path = "/moawee/v1/nodes/pc/channels/tts"
        self.assertEqual(self.host.ask("PUT", path, {"locked": True})[0], 200)
        self.assertEqual(self.node.seen[-1][:3], ("/moawee/v1/channels/tts", {"locked": True}, True))
        self.assertEqual(self.host.ask("PUT", path, {"model": "refused"}),
                         (503, {"error": {"message": "refused needs 900 MB: 100 MB are free", "type": "server_error",
                                          "code": "insufficient_memory"}}))
        self.assertEqual(self.host.ask("PUT", "/moawee/v1/nodes/no/channels/tts", {"warm": True})[0], 404)

    def test_a_host_does_not_administer_a_node_by_its_line(self):
        host = self.host.network.host
        for path in ("/moawee/v1/keys", "/moawee/v1/network", "/moawee/v1/nodes"):
            self.refused("local_only", host.ask, host.nodes["pc"], "GET", path)

    def test_a_revoked_node_is_out_at_once_and_stays_closed(self):
        self.assertEqual(self.host.ask("DELETE", "/moawee/v1/nodes/pc")[1], {"revoked": "pc"})
        self.assertIsNone(self.host.network.host.find("piper"))
        until(lambda: self.node.network.link.status == "revoked")
        self.assertEqual(self.node.network.role, "node")
        self.assertEqual(self.node.ask("GET", "/moawee/v1/network")[1]["host"]["status"], "revoked")
        self.assertEqual(self.node.ask("POST", "/moawee/v1/network/leave")[1]["role"], "standalone")

    def test_a_node_that_is_stopped_is_away_at_once(self):
        card = lambda: self.host.ask("GET", "/moawee/v1/nodes")[1]["nodes"][0]  # noqa: E731
        until(lambda: card()["status"] == "online" and self.host.network.host.nodes["pc"].idle)
        self.node.stop()
        until(lambda: card()["status"] == "offline")
        self.assertTrue(self.host.network.host.nodes["pc"].online)  # its silence had not said it yet
        self.assertIsNone(card()["rtt_ms"])
        host, started = self.host.network.host, time.monotonic()
        with self.assertRaises(connections.Error) as away:  # another machine can do it: it is not waited for
            host.take(host.nodes["pc"], again=True)
        self.assertEqual((away.exception.code, away.exception.node), ("node_offline", "pc"))
        self.assertLess(card()["last_seen_s"], network.AWAY)
        self.assertLess(time.monotonic() - started, network.WAIT_LINE / 2)

    def test_a_node_that_stops_during_a_request_is_away_when_it_ends(self):
        host = self.host.network.host
        node = host.nodes["pc"]
        until(lambda: node.idle)
        line = host.take(node)
        self.node.stop()
        until(lambda: not node.idle)
        self.assertFalse(node.gone)  # a request is still on its way
        host.release(node, line, False)
        self.assertTrue(node.gone)
        self.assertFalse(host.there(node))

    def test_a_node_that_leaves_tells_its_host(self):
        self.assertEqual(self.node.ask("POST", "/moawee/v1/network/leave")[1]["role"], "standalone")
        self.assertEqual(self.host.network.host.nodes, {})
        self.pair(self.host, self.node, "again")

    def test_names_are_changed_and_never_shared(self):
        third = self.machine("third", model("piper", "tts", loaded=True))
        self.pair(self.host, third)
        until(lambda: self.host.network.host.nodes["pc-2"].online)
        self.assertEqual(len([1 for _, entry, _ in self.elsewhere.listed("tts") if entry["id"] == "piper"]), 1)
        self.assertEqual(self.elsewhere.find("piper")[0]["id"], "pc-2")  # where it is already in memory
        self.assertEqual(self.host.ask("PATCH", "/moawee/v1/nodes/pc-2", {"name": "Phone"})[1]["name"], "Phone")
        self.assertEqual(self.host.ask("PATCH", "/moawee/v1/nodes/no", {"name": "x"})[1]["error"]["code"],
                         "node_not_found")

    def test_a_connection_of_the_host_comes_before_a_node(self):
        class One(Nothing):
            def all(self):
                return {"lmstudio": {}}

            def find(self, name):
                return ({"id": "lmstudio"}, "gemma") if name == "lmstudio/gemma" else None

            def listed(self, channel=None):
                return [({"id": "lmstudio"}, {"id": "gemma", "loaded": None}, ["llm"])]
        both = self.host.network.elsewhere(One())
        self.assertNotIn("node", both.find("lmstudio/gemma")[0])
        self.assertEqual([entry["id"] for _, entry, _ in both.listed("llm")],
                         ["gemma", "stream", "refused", "cut", "long", "slow"])


class Discovery(Encrypted):
    def test_a_host_is_found_without_its_address(self):
        host, node = self.machine("host"), self.machine("node")
        host.network.become_host()
        node.network.port = host.network.port  # the same on every real machine

        def here(name, port, seconds=0.5):
            real = socket.socket.sendto
            with unittest.mock.patch.object(network.socket, "getaddrinfo", lambda *a: []):
                class Local(socket.socket):
                    def sendto(self, data, address):  # a broadcast does not reach 127.0.0.1
                        return real(self, data, ("127.0.0.1", address[1]))
                with unittest.mock.patch.object(network.socket, "socket", Local):
                    return LOOK(name, port, seconds)
        LOOK = network.look
        until(lambda: here("probe", host.network.port))
        with unittest.mock.patch.object(network, "look", here):
            found = node.ask("GET", "/moawee/v1/network/hosts")[1]["hosts"]
            self.assertEqual([(one["port"], one["fingerprint"]) for one in found],
                             [(host.network.port, host.network.host.fingerprint)])
            self.assertEqual(host.ask("GET", "/moawee/v1/nodes")[1]["detected"][0]["status"], "detected")
            self.assertEqual(host.network.host.nodes, {})  # heard is not accepted
            node.network.join({"code": host.network.host.code({})["code"]})
            self.connected(host, node)
            self.assertEqual(len(network.look("probe", host.network.port)), 1)
            # A question made to stop who hears it: the next ones are answered all the same.
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as door:
                door.sendto(b"[" * 1900, ("127.0.0.1", host.network.port))
                door.sendto(json.dumps({"moawee": "looking for a host", "name": "a\x1b[2J\nb"}).encode(),
                            ("127.0.0.1", host.network.port))
            until(lambda: host.network.host.cards()["detected"][0]["name"] == "a[2Jb")
            until(lambda: here("probe", host.network.port))

    def test_a_host_whose_address_changes_is_found_by_its_key(self):
        host, node = self.machine("host", model("piper", "tts")), self.machine("node", model("kokoro", "tts"))
        host.network.become_host()
        before, road = Road(self, host.network.port), Road(self, host.network.port)
        node.network.join({"code": host.network.host.code({})["code"], "address": f"127.0.0.1:{before.port}"})
        self.connected(host, node)
        link = node.network.link
        liar = tls.Server(("127.0.0.1", 0), BaseHTTPRequestHandler, self.other_key())
        threading.Thread(target=liar.serve_forever, daemon=True).start()
        self.addCleanup(liar.server_close)
        self.addCleanup(liar.shutdown)
        true = {"name": "host", "address": "127.0.0.1", "port": road.port, "fingerprint": link.host["fingerprint"]}
        false = dict(true, port=liar.server_address[1])  # it repeats the host's fingerprint, which is no secret
        heard = [false]
        with unittest.mock.patch.object(network, "answers", lambda *a: heard):
            before.close()  # where the host was, nothing answers
            until(lambda: link.status == "unreachable", 20)
            time.sleep(3)
            self.assertEqual(link.host["port"], before.port)  # the liar is not believed, nor kept
            heard.append(true)
            until(lambda: link.status == "online", 20)
        self.assertEqual(link.host["port"], road.port)
        self.assertEqual(json.loads(node.network.path.read_text(encoding="utf-8"))["host"]["port"], road.port)
        self.connected(host, node)
        self.open(host, "kokoro").read()

    def other_key(self):
        folder = self.folder / "liar"
        folder.mkdir()
        with unittest.mock.patch.dict(os.environ, MOAWEE_OPENSSL=OPENSSL):
            tls.certificate(folder)
        return folder

    def test_nobody_answers(self):
        with unittest.mock.patch.object(network, "look", lambda *a: []):
            self.refused("host_not_found", self.machine("node").network.join, {"code": "x"})


class Adoption(Encrypted):
    """A machine that lets a host at home take it: one click there, no code, its password if it has one."""

    def setUp(self):
        super().setUp()
        for name, value in (("everyone", lambda: {"127.0.0.1"}), ("ASK_AGAIN", 0.2), ("ANSWERED", 3)):
            patch = unittest.mock.patch.object(network, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.host, self.node = self.machine("host"), self.machine("node", model("piper", "tts"))
        self.host.network.become_host()
        self.node.network.port = self.host.network.port  # the same on every real machine

    def allow(self, mode, password=None):
        answer = self.node.ask("PUT", "/moawee/v1/network", {"adoption": mode, **(
            {"adoption_password": password} if password else {})})
        self.assertEqual((answer[0], answer[1].get("adoption")), (200, mode))

    def found(self):
        return [one for one in self.host.ask("GET", "/moawee/v1/nodes")[1]["detected"] if one["adoption"]]

    def take(self, **more):
        until(self.found)
        return self.host.ask("POST", f"/moawee/v1/nodes/{self.found()[0]['id']}/accept", more)

    def test_nobody_takes_a_machine_that_did_not_allow_it(self):
        self.assertEqual(self.node.ask("GET", "/moawee/v1/network")[1]["adoption"], "off")
        time.sleep(0.6)
        self.assertEqual(self.found(), [])
        self.allow("open")
        until(self.found)
        ident = self.found()[0]["id"]
        self.allow("off")
        self.assertEqual(self.host.ask("POST", f"/moawee/v1/nodes/{ident}/accept", {})[1]["error"]["code"], "node_offline")
        self.assertEqual((self.host.network.host.nodes, self.node.network.role), ({}, "standalone"))
        self.assertEqual(self.host.ask("POST", f"/moawee/v1/nodes/{'0' * 32}/accept", {})[0], 404)

    def test_one_click_takes_a_machine_that_is_open(self):
        self.allow("open")
        status, said = self.take()
        self.assertEqual((status, said["node"]), (200, network.short_name(self.node.network.name, {})))
        self.connected(self.host, self.node)
        self.assertEqual(self.node.network.link.host["name"], self.host.network.name)
        self.assertEqual(self.host.ask("PUT", f"/moawee/v1/nodes/{said['node']}/channels/tts", {"off": True})[0], 200)
        self.assertEqual(self.node.seen[-1][:3], ("/moawee/v1/channels/tts", {"off": True}, True))
        self.assertEqual(self.found(), [])  # it is a node now, not a machine to take

    def test_the_password_is_asked_and_never_kept_nor_sent(self):
        self.allow("password", "blue garden gate")
        heard, real = [], self.host.network.host.answer_to
        self.host.network.host.answer_to = lambda said, address: heard.append(said) or real(said, address)
        self.assertEqual(self.take()[1]["error"]["code"], "password_needed")
        status, said = self.take(password="red garden gate")
        self.assertEqual((status, said["error"]["code"]), (403, "wrong_password"))
        self.assertEqual(self.node.network.role, "standalone")
        self.assertEqual(self.take(password="blue garden gate")[0], 200)
        self.connected(self.host, self.node)
        for text in (json.dumps(heard), self.node.network.path.read_text(encoding="utf-8"),
                     self.host.network.host.path.read_text(encoding="utf-8"), json.dumps(self.node.network.card())):
            self.assertNotIn("garden", text)
            self.assertNotIn(self.node.network.settings["adoption"]["own"], text.replace(
                self.node.network.path.read_text(encoding="utf-8"), ""))

    def test_a_machine_that_poses_as_a_host_learns_nothing(self):
        """It does not prove the password: the machine never joins, and proves nothing itself."""
        host, joined = self.host.network.host, []
        host.join = lambda data, address=None: joined.append(data)
        host.answer_to = lambda said, address: {"wants": True}
        host.invite = lambda data, address=None: {"proof": "0" * 64}
        self.allow("password", "blue garden gate")
        until(lambda: "wrong password" in self.said.getvalue())
        self.assertEqual((joined, self.node.network.role), ([], "standalone"))

    def test_nobody_comes_in_place_of_the_machine_that_was_chosen(self):
        """What is said at home is heard by all: it is not enough to join, nor to get a proof to guess on."""
        heard, real = [], self.host.network.host.answer_to
        self.host.network.host.answer_to = lambda said, address: heard.append((said, real(said, address))) or {}
        self.allow("open")
        until(self.found)
        click = threading.Thread(target=self.take, daemon=True)
        click.start()
        until(lambda: any(answer for _, answer in heard))
        said, answer = next(one for one in heard if one[1])
        self.assertEqual((set(said), answer), ({"moawee", "name", "id", "adoption", "salt"}, {"wants": True}))
        host = self.host.network.host
        of = network.adopting(network.own_key("", said["salt"]), host.fingerprint)
        for badge in (said["id"], None, 5):
            self.refused("not_invited", host.invite, {"adoption": badge, "nonce": "n" * 32})
            self.refused("pairing_refused", host.join, {
                "nonce": "n" * 32, "name": "Other", "proof": network.proof(of, "node", "n" * 32, "Other"),
                "adoption": badge, "capabilities": {"spec": 2}, "models": []})
        click.join(5)
        self.assertEqual(host.nodes, {})
        for _ in range(network.TRIES):
            with contextlib.suppress(connections.Error):
                host.invite({"nonce": "n" * 32}, "192.168.1.9")
        self.refused("too_many_tries", host.invite, {"nonce": "n" * 32}, "192.168.1.9")

    def test_guesses_are_counted(self):
        asked, calls = [], []

        def heard(said, port, seconds, id_for):
            asked.append(said)
            yield {"name": "h", "address": "127.0.0.1", "port": 1, "fingerprint": "f" * 64, "wants": True}

        def knock(*arguments):
            calls.append(arguments)
            raise connections.Error(403, "wrong_password", "wrong")
        self.node.network.knock = knock
        with unittest.mock.patch.object(network, "heard_at_home", heard), \
                unittest.mock.patch.object(network, "ASK_AGAIN", 0.01):
            over = threading.Event()
            worker = threading.Thread(target=self.node.network.wait_for_a_host,
                                      args=(over, {"mode": "password", "salt": "00" * 16, "own": "00" * 32}),
                                      daemon=True)
            worker.start()
            until(lambda: len(asked) > network.TRIES + 5)
            over.set()
            worker.join(3)
        self.assertEqual(len(calls), network.TRIES)

    def test_an_invitation_is_for_one_machine_once(self):
        self.allow("open")
        host = self.host.network.host
        badge = self.node.network.badge_for(host.fingerprint)
        self.assertEqual(self.take()[0], 200)
        self.assertEqual(host.invited, {})
        until(lambda: self.node.network.badge_for(host.fingerprint) != badge)  # the host knows it now
        of = network.adopting(network.own_key("", self.node.network.settings["adoption"]["salt"]), host.fingerprint)
        again = {"nonce": "n" * 32, "name": "Other", "proof": network.proof(of, "node", "n" * 32, "Other"),
                 "adoption": badge, "capabilities": {"spec": 2}, "models": []}
        self.refused("pairing_refused", host.join, again)

    def test_what_a_false_host_is_shown_opens_nothing_at_the_real_one(self):
        """A false host says it wants the machine, which calls it and shows who it is before the proof fails."""
        with unittest.mock.patch.dict(os.environ, MOAWEE_OPENSSL=OPENSSL):
            tls.certificate(self.folder / "false" / "network")  # its own key, not the one all tests share
        false, stolen = self.machine("false"), []
        false.network.become_host()
        false.network.host.invite = lambda data, address=None: stolen.append(data["adoption"]) or {"proof": "0" * 64}
        self.host.network.host.answer_to = lambda said, address, real=self.host.network.host.answer_to: (
            real(said, address) and {})  # the click waits: the machine is not told
        self.allow("password", "blue garden gate")
        node = self.node.network
        with self.assertRaises(connections.Error) as caught:
            node.knock("127.0.0.1", false.network.port, node.name, lambda found: network.adopting(
                node.settings["adoption"]["own"], found), "n" * 32, {"name": "f", "fingerprint": false.network.host.fingerprint})
        self.assertEqual((caught.exception.code, len(set(stolen))), ("wrong_password", 1))
        click = threading.Thread(target=self.take, kwargs={"password": "blue garden gate"}, daemon=True)
        click.start()
        host = self.host.network.host
        self.assertNotEqual(host.fingerprint, false.network.host.fingerprint)
        until(lambda: host.invited)
        self.refused("not_invited", host.invite, {"adoption": stolen[0], "nonce": "n" * 32})
        click.join(5)

    def test_two_machines_cannot_use_one_invitation(self):
        """The second one comes before the click has had the time to end."""
        host, badge, nonce = self.host.network.host, "ab" * 16, "n" * 32
        of = network.adopting(network.own_key("", "ab" * 16), host.fingerprint)
        host.invited[network.heard_as(badge)] = {"of": of, "wrong": False, "node": None}
        data = {"nonce": nonce, "name": "Other", "proof": network.proof(of, "node", nonce, "Other"), "adoption": badge,
                "capabilities": {"spec": self.host.network.spec()}, "models": []}
        self.assertEqual(host.join(data)[0], 200)
        self.refused("pairing_refused", host.join, data)
        self.assertEqual(len(host.nodes), 1)

    def test_a_machine_that_was_removed_can_be_taken_again(self):
        self.allow("open")
        first = self.take()[1]["node"]
        self.connected(self.host, self.node)
        self.assertEqual(self.host.ask("DELETE", f"/moawee/v1/nodes/{first}")[0], 200)
        until(lambda: self.node.network.link.status == "revoked")
        # Meanwhile it opens to nobody: it only says that it may be taken.
        self.assertEqual(self.node.network.role, "node")
        self.assertEqual(self.take()[0], 200)
        self.connected(self.host, self.node)
        self.assertEqual(len(self.host.network.host.nodes), 1)

    def test_a_choice_that_cannot_be_is_refused(self):
        for wrong in ({"adoption": "yes"}, {"adoption_password": "blue garden gate"}, {"adoption": "open", "adoption_password": "x" * 9}):
            self.assertEqual(self.node.ask("PUT", "/moawee/v1/network", wrong)[1]["error"]["code"], "invalid_body")
        self.assertEqual(self.node.ask("PUT", "/moawee/v1/network", {"adoption": "password", "adoption_password": "eleven char"})[1]
                         ["error"]["code"], "password_too_short")
        self.assertEqual(self.node.network.adoption, "off")

    def test_the_choice_is_kept_across_a_restart(self):
        self.allow("password", "blue garden gate")
        self.node.stop()
        again = network.Network(self.node.folder, BaseHTTPRequestHandler, self.node.describe, address="127.0.0.1",
                                port=self.host.network.port)
        self.addCleanup(again.stop)
        again.start()
        self.assertEqual((again.adoption, again.offering is not None), ("password", True))


class Gateways(Encrypted):
    """The real gateway, twice, as two machines run it: a host and a node with fake engines. They are
    paired by the command, and everything goes through the host."""

    def gateway(self, name, **more):
        port = self.ports.setdefault(name, free_port())
        env = {key: value for key, value in os.environ.items() if not key.startswith("MOAWEE")}
        env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8", MOAWEE_HOST="127.0.0.1",
                   MOAWEE_PORT=str(port), MOAWEE_TLS_PORT=str(self.tls_port), MOAWEE_OPENSSL=OPENSSL,
                   MOAWEE_STATE=str(self.folder / name / "state.json"), **more)
        with open(self.folder / f"{name}.log", "ab") as log:
            process = subprocess.Popen([sys.executable, str(RACINE / "pipeline" / "passerelle.py")], env=env,
                                       stdout=log, stderr=log)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        until(lambda: self.answers(name), 20)
        return process

    def answers(self, name):
        with contextlib.suppress(OSError):
            return self.ask(name, "GET", "/health")[0] == 200

    def ask(self, name, method, path, body=None, mime="application/json"):
        client = http.client.HTTPConnection("127.0.0.1", self.ports[name], timeout=30)
        try:
            client.request(method, path, json.dumps(body).encode() if isinstance(body, dict) else body,
                           {"Content-Type": mime})
            answer = client.getresponse()
            return answer.status, answer.read()
        finally:
            client.close()

    def command(self, name, *arguments):
        env = dict(os.environ, MOAWEE_PORT=str(self.ports[name]), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
        env.pop("MOAWEE_CLE", None)
        done = subprocess.run([sys.executable, str(RACINE / "pipeline" / "network.py"), *arguments], env=env,
                              capture_output=True, timeout=60)
        return done.returncode, (done.stdout + done.stderr).decode("utf-8")

    def engines(self, make=faux_service):
        engines = {"MOAWEE_PILOTE": "0"}
        for role in ("transcription", "traduction", "discussion", "voix"):
            server = demarrer(make(role))
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            engines[f"MOAWEE_{role.upper()}"] = f"http://127.0.0.1:{server.server_address[1]}"
        return engines

    def test_a_model_both_machines_have(self):
        """The host serves it, until the user puts it on the node, and again while the node is away."""
        class Own(BaseHTTPRequestHandler):  # the host's own engines
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                said = b"HOST" if self.path.endswith("speech") or "voi" in self.path else b'{"text": "HOST"}'
                self.send_response(200)
                self.send_header("Content-Length", str(len(said)))
                self.end_headers()
                self.wfile.write(said)

        def heard():
            body, mime = formulaire(file=b"sound", model="stt", language="fr")
            return json.loads(self.ask("host", "POST", "/v1/audio/transcriptions", body, mime)[1])["text"]

        def spoken(model):
            return self.ask("host", "POST", "/v1/audio/speech", {"model": model, "input": "x"})[1]

        self.ports, self.tls_port = {}, free_port()
        self.gateway("host", **self.engines(lambda role: Own))
        node = self.gateway("node", **self.engines())
        code = self.command("host", "code", "Phone")[1].splitlines()[0]
        self.assertEqual(self.command("node", "join", code, f"127.0.0.1:{self.tls_port}")[0], 0)
        until(lambda: "phone: online" in self.command("host", "status")[1])
        self.assertEqual((heard(), spoken("tts"), spoken("piper")), ("HOST", b"HOST", b"HOST"))

        put = {"assigned": [{"model": name, "node": "phone", "fallback": True}
                            for name in ("cohere-transcribe-2.0-nano", "piper")]}
        status, said = self.ask("host", "PUT", "/moawee/v1/placement", put)
        self.assertEqual((status, json.loads(said)), (200, put), said)
        self.assertEqual((heard(), spoken("tts"), spoken("piper")), ("Bonjour. Il fait beau.", b"AUDIO:x", b"AUDIO:x"))
        body, mime = formulaire(file=b"sound", speak="1")
        self.assertIn("Bonjour", json.loads(self.ask("host", "POST", "/v1/pipeline", body, mime)[1])["text"])
        models = [one["id"] for one in json.loads(self.ask("host", "GET", "/v1/models")[1])["data"]]
        self.assertEqual(sorted(set(models)), sorted(models))

        # Someone dictates while the node leaves: a silence, a voice of 6 s, a pause, twice.
        voice = b"".join(int(9000 * math.sin(i / 6)).to_bytes(2, "little", signed=True) for i in range(6 * 16000))
        said = json.loads(self.ask("host", "POST", "/moawee/v1/transcriptions", {"model": "stt", "partials": False})[1])
        session, quiet = "/moawee/v1/transcriptions/" + said["id"], bytes(2 * 16000)
        sound = quiet + voice + quiet
        self.ask("host", "POST", session + "/audio", sound, "application/octet-stream")
        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.ports["host"], timeout=30)) as events:
            events.request("GET", session + "/events")
            answer = events.getresponse()
            until(lambda: b"Bonjour" in answer.fp.readline())

        with contextlib.closing(http.client.HTTPConnection("127.0.0.1", self.ports["host"], timeout=30)) as client:
            SUITE.clear()  # the node holds its answer: it is killed with the request in its hands
            self.addCleanup(SUITE.set)
            client.request("POST", "/v1/audio/speech", json.dumps({"model": "tts", "input": "y"}).encode())
            until(lambda: any(one[0] == "voix" and one[2]["input"] == "y" for one in RECU))
            node.kill()
            node.wait()
            answer = client.getresponse()
            self.assertEqual((answer.status, answer.read()), (200, b"HOST"))  # and nothing is lost
            SUITE.set()
        self.assertEqual((heard(), spoken("piper")), ("HOST", b"HOST"))
        self.ask("host", "POST", session + "/audio", sound, "application/octet-stream")
        self.assertEqual(json.loads(self.ask("host", "POST", session + "/close", b" ")[1])["text"],
                         "Bonjour. Il fait beau. HOST")

    def test_each_step_of_a_chain_is_done_again_without_a_node_that_fails(self):
        """The host has every engine too. On the node one engine after the other fails, as a voice server
        without the voice of a language does. In a stream the first answers are gone already, so the request
        cannot be done again as a whole."""
        failing, calls = set(), []

        def machine(name):
            def make(role):
                class Engine(faux_service(role)):
                    def do_POST(self):
                        calls.append((name, role))
                        if name == "node" and role in failing:
                            self.rfile.read(int(self.headers["Content-Length"]))
                            return self.rendre(500, {"error": "the synthesis failed"})
                        super().do_POST()
                return Engine
            return make

        self.ports, self.tls_port = {}, free_port()
        self.gateway("host", **self.engines(machine("host")))
        self.gateway("node", **self.engines(machine("node")))
        code = self.command("host", "code", "Phone")[1].splitlines()[0]
        self.assertEqual(self.command("node", "join", code, f"127.0.0.1:{self.tls_port}")[0], 0)
        until(lambda: "phone: online" in self.command("host", "status")[1])
        put = {"assigned": [{"model": name, "node": "phone", "fallback": True}
                            for name in ("cohere-transcribe-2.0-nano", "plamo-3-translate", "piper")]}
        self.assertEqual(self.ask("host", "PUT", "/moawee/v1/placement", put)[0], 200)
        steps, locked = ["transcription", "traduction", "voix"], False
        for stream in ("1", "0"):
            for engine in steps:
                failing.clear()
                # A node that failed is asked again after its next sign of life: a change makes it give one.
                self.ask("node", "PUT", "/moawee/v1/channels/llm", {"locked": not locked})
                locked = not locked
                until(lambda: self.ask("host", "POST", "/v1/audio/speech", {"model": "tts", "input": "x"})
                      and calls[-1] == ("node", "voix"))
                failing.add(engine)
                calls.clear()
                body, mime = formulaire(file=b"sound", translate_to="en", speak="1", stream=stream)
                status, said = self.ask("host", "POST", "/v1/pipeline", body, mime)
                with self.subTest(engine=engine, stream=stream):
                    self.assertEqual(status, 200, said)
                    self.assertNotIn(b'"error"', said)
                    self.assertIn(b"Nice weather.", said)
                    self.assertIn(b"audio", said)
                    self.assertIn(("node", engine), calls)
                    # Only what failed is done again: the steps before it are not.
                    self.assertEqual([one for one in calls if one[1] in steps[:steps.index(engine)]],
                                     [("node", role) for role in steps[:steps.index(engine)]])

    def three(self, **host):
        """A host, a phone that reads French only and a desk that reads English too. Returns the engines
        that fail, by machine, and what each one was asked to read."""
        failing, calls = set(), []

        def machine(name):
            def make(role):
                class Engine(faux_service(role)):
                    def do_POST(self):
                        if role == "voix":
                            calls.append(name)
                            if name in failing:
                                self.rfile.read(int(self.headers["Content-Length"]))
                                return self.rendre(500, {"error": "the synthesis failed"})
                        super().do_POST()
                return Engine
            return make

        def catalogue(name, *languages):
            whole = json.loads((RACINE / "catalogue" / "models.json").read_text(encoding="utf-8"))
            piper = whole["models"]["piper"]
            piper["voices"] = {voice: one for voice, one in piper["voices"].items() if one["language"] in languages}
            piper["default_voices"] = {one: voice for one, voice in piper["default_voices"].items() if one in languages}
            path = self.folder / f"{name}.json"
            path.write_text(json.dumps(whole), encoding="utf-8")
            return str(path)

        self.ports, self.tls_port = {}, free_port()
        self.gateway("host", **host or self.engines(machine("host")))
        for name, *languages in (("phone", "fr"), ("desk", "fr", "en")):
            self.gateway(name, **self.engines(machine(name)), MOAWEE_CATALOGUE=catalogue(name, *languages))
            code = self.command("host", "code", name)[1].splitlines()[0]
            self.assertEqual(self.command(name, "join", code, f"127.0.0.1:{self.tls_port}")[0], 0)
            until(lambda: f"{name}: online" in self.command("host", "status")[1])
        return failing, calls

    def read_by(self, calls, **asked):
        calls.clear()
        status, said = self.ask("host", "POST", "/v1/audio/speech", {"model": "tts", "input": "x", **asked})
        self.assertEqual(status, 200, said)
        return calls[:]

    def test_the_voice_chooses_the_machine_and_each_one_is_tried(self):
        failing, calls = self.three()
        put = {"assigned": [{"model": "piper", "node": "phone", "fallback": True, "then": ["desk"]}]}
        status, said = self.ask("host", "PUT", "/moawee/v1/placement", put)
        self.assertEqual(status, 200, said)
        for who, asked in (("phone", {}), ("phone", {"lang": "fr-FR", "voice": "alloy"}), ("desk", {"lang": "en"}),
                           ("desk", {"voice": "en-us"}), ("desk", {"model": "piper", "lang": "en"}),
                           ("host", {"lang": "ja"}), ("phone", {"voice": "siwis"})):
            self.assertEqual(self.read_by(calls, **asked), [who], asked)
        for language, who in (("en", "desk"), ("fr", "phone")):  # passed over, the phone keeps its other work
            calls.clear()
            body, mime = formulaire(text="Salut.", language=language, speak="1")
            self.assertEqual(self.ask("host", "POST", "/v1/pipeline", body, mime)[0], 200)
            self.assertEqual(calls, [who])

        failing.update(("phone", "desk"))
        self.assertEqual(self.read_by(calls, lang="fr"), ["phone", "desk", "host"])
        for name in ("phone", "desk"):  # a change makes them give a sign of life
            self.ask(name, "PUT", "/moawee/v1/channels/llm", {"locked": False})
            self.ask(name, "PUT", "/moawee/v1/channels/llm", {"locked": True})
        until(lambda: self.read_by(calls, lang="fr")[:2] == ["phone", "desk"])

    def test_a_host_without_a_voice_model_asks_the_node_that_has_the_voice(self):
        _, calls = self.three(MOAWEE_HOME=str(self.folder / "nothing"), MOAWEE_PILOTE="1", MOAWEE_LAUNCHER="own")
        for asked in ({"lang": "en"}, {"voice": "en-us"}, {"model": "piper", "lang": "en"}):
            self.assertEqual(self.read_by(calls, **asked), ["desk"], asked)

    def test_an_empty_host_says_that_its_node_is_away(self):
        """It has no model at all, everything is on the node. Both stop, and the host starts first."""
        self.ports, self.tls_port = {}, free_port()
        empty = dict(MOAWEE_HOME=str(self.folder / "nothing"), MOAWEE_PILOTE="1", MOAWEE_LAUNCHER="own")
        engines, host = self.engines(), self.gateway("host", **empty)
        node = self.gateway("node", **engines)
        code = self.command("host", "code", "Phone")[1].splitlines()[0]
        self.assertEqual(self.command("node", "join", code, f"127.0.0.1:{self.tls_port}")[0], 0)
        until(lambda: b'"stt"' in self.ask("host", "GET", "/moawee/v1/capabilities")[1])
        put = {"assigned": [{"model": name, "node": "phone", "fallback": False}
                            for name in ("cohere-transcribe-2.0-nano", "piper", "lfm3-1.7b", "plamo-3-translate")]}
        self.assertEqual(self.ask("host", "PUT", "/moawee/v1/placement", put)[0], 200)
        listen, chain = formulaire(file=b"sound", model="stt"), formulaire(file=b"sound", translate="en", speak="1")
        words = [{"role": "user", "content": "x"}]
        asked = [("/v1/audio/transcriptions", *listen), ("/v1/pipeline", *chain),
                 *((path, body, "application/json") for path, body in (
                     ("/v1/audio/speech", {"model": "tts", "input": "x"}),
                     ("/v1/chat/completions", {"model": "llm", "messages": words}),
                     ("/v1/chat/completions", {"model": "translation:en", "messages": words})))]
        for path, body, mime in asked:
            self.assertEqual(self.ask("host", "POST", path, body, mime)[0], 200, path)

        for process in (node, host):
            process.kill()
            process.wait()
        self.gateway("host", **empty)
        for path, body, mime in asked:
            status, said = self.ask("host", "POST", path, body, mime)
            said = json.loads(said)["error"]
            self.assertEqual((status, said["code"], said["message"]), (503, "node_offline", "Phone is not connected"))
        body, mime = formulaire(file=b"sound", stream="1")
        self.assertIn(b"Phone is not connected", self.ask("host", "POST", "/v1/pipeline", body, mime)[1])
        self.assertEqual(json.loads(self.ask("host", "GET", "/moawee/v1/placement")[1])["assigned"], put["assigned"])
        self.assertEqual(json.loads(self.ask("host", "GET", "/moawee/v1/capabilities")[1])["channels"], {})

        self.gateway("node", **engines)  # nothing else to do for everything to work again
        until(lambda: self.ask("host", "POST", "/v1/audio/speech", {"model": "tts", "input": "x"})[0] == 200, 30)
        for path, body, mime in asked:
            self.assertEqual(self.ask("host", "POST", path, body, mime)[0], 200, path)

    def test_a_host_and_its_node(self):
        self.ports, self.tls_port = {}, free_port()
        engines = self.engines()
        self.gateway("host", MOAWEE_HOME=str(self.folder / "nothing"), MOAWEE_PILOTE="1", MOAWEE_LAUNCHER="own")
        node = self.gateway("node", **engines)
        self.assertIn("standalone", self.command("host", "status")[1])

        code = self.command("host", "code", "Phone")[1].splitlines()[0]
        address = f"127.0.0.1:{self.tls_port}"
        done, said = self.command("node", "join", code, address)
        self.assertEqual((done, "phone" in said), (0, True), said)
        self.assertEqual(self.command("node", "join", code, address)[0], 1)
        until(lambda: b'"stt"' in self.ask("host", "GET", "/moawee/v1/capabilities")[1])
        self.assertIn("phone: online", self.command("host", "status")[1])

        whole = json.loads(self.ask("host", "GET", "/moawee/v1/capabilities")[1])
        self.assertEqual((whole["role"], whole["nodes"], set(whole["channels"])),
                         ("host", 1, {"stt", "tts", "translation", "llm"}))
        names = [one["id"] for one in json.loads(self.ask("host", "GET", "/v1/models")[1])["data"]]
        self.assertEqual(sorted(set(names)), sorted(names))
        self.assertLess({"piper", "kokoro", "cohere-transcribe-2.0-nano", "lfm3-1.7b"}, set(names))

        body, mime = formulaire(file=b"sound", model="stt", language="fr")
        status, heard = self.ask("host", "POST", "/v1/audio/transcriptions", body, mime)
        self.assertEqual((status, json.loads(heard)), (200, {"text": "Bonjour. Il fait beau."}))
        self.assertEqual(self.ask("host", "POST", "/v1/audio/speech", {"model": "tts", "input": "Bonjour"}),
                         (200, b"AUDIO:Bonjour"))
        talk = {"stream": True, "messages": [{"role": "user", "content": "x"}]}
        self.assertTrue(self.ask("host", "POST", "/v1/chat/completions", dict(talk, model="llm"))[1]
                        .endswith(b"data: [DONE]\n\n"))
        self.assertIn(b"Hello.", self.ask("host", "POST", "/v1/chat/completions", dict(talk, model="translation:en"))[1])
        body, mime = formulaire(file=b"sound", translate="en", speak="1", stream="1")
        chain = self.ask("host", "POST", "/v1/pipeline", body, mime)[1]
        self.assertIn(b"speech.audio.delta", chain)
        self.assertIn(b"pipeline.done", chain)

        status, chosen = self.ask("host", "PUT", "/moawee/v1/channels/tts", {"model": "kokoro"})
        self.assertEqual((status, json.loads(chosen).get("model")), (200, "kokoro"), chosen)
        status, warm = self.ask("host", "PUT", "/moawee/v1/nodes/phone/channels/stt", {"warm": True})
        self.assertEqual((status, json.loads(warm)["warm"]), (200, True))

        node.kill()
        node.wait()
        status, gone = self.ask("host", "POST", "/v1/audio/speech", {"model": "tts", "input": "x"})
        self.assertEqual((status, json.loads(gone)["error"]["code"]), (503, "node_offline"))
        self.gateway("node", **engines)  # paired once, it comes back by itself
        until(lambda: self.ask("host", "POST", "/v1/audio/speech", {"model": "tts", "input": "x"})[0] == 200, 30)
        self.assertEqual(self.command("node", "leave")[0], 0)
        self.assertNotIn("phone", self.command("host", "status")[1])


if __name__ == "__main__":
    unittest.main()
