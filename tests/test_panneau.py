"""The panel's server on machines that do not have everything the Orange Pi has. Its page is tested in
a browser by tests/panel/run.py."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from http.client import HTTPConnection
from pathlib import Path
from unittest import mock

DEPOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DEPOT / "panneau"))
os.environ["MOAWEE_PANEL_ACCESS"] = os.devnull + "/never"  # no test reads or writes the machine's own
import access  # noqa: E402
import machines  # noqa: E402


def charger(systemctl):
    """The panel as it starts on a machine that has systemctl, or not."""
    spec = importlib.util.spec_from_file_location("panneau_serveur", DEPOT / "panneau" / "serveur.py")
    panneau = importlib.util.module_from_spec(spec)
    with mock.patch("shutil.which", lambda nom: systemctl if nom == "systemctl" else None):
        spec.loader.exec_module(panneau)
    return panneau


class SansSystemd(unittest.TestCase):
    """A phone under Termux, as read on a Galaxy A70: no systemctl, no load average, no /proc/uptime."""

    def setUp(self):
        self.panneau = charger(None)
        self.panneau.WINDOWS = False
        maison = tempfile.TemporaryDirectory()
        self.addCleanup(maison.cleanup)
        self.panneau.HOME = self.panneau.MAISON = Path(maison.name)
        self.panneau.BIN = self.panneau.HOME / ".local/bin"
        self.panneau.BIN.mkdir(parents=True)
        (self.panneau.BIN / "chatctl").write_text("")  # even with the command there, nothing drives a service
        for cible, valeur in ((self.panneau, {"meminfo": lambda: {"MemTotal": 5662310, "MemAvailable": 3670016,
                                                                  "SwapTotal": 0, "SwapFree": 0},
                                              "etats_passerelle": lambda: ("absente", {})}),
                              (time, {"CLOCK_BOOTTIME": 7, "clock_gettime": lambda horloge: 3600.5})):
            for nom, v in valeur.items():
                piece = mock.patch.object(cible, nom, v, create=True)
                piece.start()
                self.addCleanup(piece.stop)
        interdit = mock.patch.object(subprocess, "run", side_effect=FileNotFoundError("systemctl"))
        interdit.start()
        self.addCleanup(interdit.stop)

    def test_the_state_is_given_without_what_the_machine_hides(self):
        with mock.patch.object(os, "getloadavg", side_effect=OSError(13, "Permission denied"), create=True):
            etat = json.loads(json.dumps(self.panneau.etat()))
        self.assertNotIn("charge", etat["systeme"])
        self.assertEqual((etat["systeme"]["uptime"], etat["systeme"]["coeurs"]), (3600, os.cpu_count()))
        self.assertEqual(etat["memoire"]["total"], 5529)
        self.assertEqual(set(etat["canaux"]), {"stt", "tts", "translation", "llm"})
        self.assertFalse(any(c["en_place"] or c["actif"] for c in etat["canaux"].values()))

    def test_a_service_action_is_refused_not_tried(self):
        for demande in ({"service": "chat", "action": "on"}, {"canal": "llm", "action": "on"}):
            with self.assertRaisesRegex(ValueError, "no service to drive|not set up on this machine"):
                self.panneau.agir(demande)


class MachinesOfTheNetwork(unittest.TestCase):
    """panneau/machines.py in front of a gateway that answers what each test says."""

    def setUp(self):
        self.said, self.sent, self.password = {}, [], True
        self.machines = machines.Machines(lambda method, path, delai: self.said.get(path, (404, None)), self.relay,
                                          (OSError,), lambda: self.password, lambda model: model.title())

    def relay(self, method, path, body, delay):
        self.sent.append((method, path, body))
        return {"code": "AAAA-BBBB-CCCC", "expires_in_s": 600}, None

    def host(self, assigned, **node):
        channel = {"model": "small", "models": ["small", "big"], "loaded": True, "load_s": 4.5}
        self.said = {"/network": (200, {"role": "host", "name": "pi"}), "/placement": (200, {"assigned": assigned}),
                     "/nodes": (200, {"nodes": [dict({"id": "a70", "name": "Galaxy", "status": "online",
                                                      "capabilities": {"channels": {"llm": channel}}}, **node)]})}

    def test_a_gateway_that_is_old_or_silent_is_said(self):
        self.assertEqual(self.machines.read()["status"], "old")
        self.said = {"/network": (500, None)}
        self.assertEqual(self.machines.read()["status"], "absent")
        self.machines.ask = mock.Mock(side_effect=OSError)
        self.assertEqual(self.machines.read()["status"], "absent")

    def test_what_a_machine_says_of_itself_is_not_trusted(self):
        for said in (None, [], {"channels": []}, {"channels": {"llm": "x"}}, {"machine": 3, "channels": {"llm": {"model": 4}}},
                     {"machine": {"cores": "<b>", "os": {}}, "channels": {"llm": {"model": "m", "models": 5, "load_s": True}}}):
            self.host([], capabilities=said, rtt_ms="fast")
            one = self.machines.read()["machines"][0]
            self.assertEqual((one["name"], one["rtt_ms"], one["cores"], one["os"]), ("Galaxy", None, None, ""))
        self.assertEqual((one["channels"][0]["models"], one["channels"][0]["measured"]["load_s"]), ([], None))

    def test_one_choice_leaves_the_others(self):
        ear = {"model": "ear", "node": "pc", "fallback": False}
        self.host([ear, {"model": "small", "node": "a70", "fallback": True, "extra": 1}])
        give = {"model": "big", "node": "a70", "fallback": False}  # that machine keeps one model per channel
        self.assertEqual(self.machines.change("PUT", ["placement"], lambda: give)["sortie"], "Big is served by Galaxy.")
        self.assertEqual(self.sent[-1], ("PUT", "/placement", {"assigned": [ear, give]}))
        self.machines.change("PUT", ["placement"], lambda: {"model": "small", "node": None})
        self.assertEqual(self.sent[-1][2], {"assigned": [ear]})
        self.machines.change("PUT", ["placement"], lambda: {"model": "big", "node": "a70"})
        self.assertEqual(self.sent[-1][2], {"assigned": [ear, {"model": "big", "node": "a70"}]})  # the gateway decides
        said = self.machines.change("PUT", ["placement"], lambda: {"model": "small", "node": "a70", "fallback": False})
        self.assertEqual(said["sortie"], "While Galaxy is away, requests for Small are refused.")
        for wrong in ({"model": "big", "node": "a70", "fallback": 1}, {"model": 3, "node": None},
                      {"model": "big", "node": 4, "fallback": True}):
            with self.assertRaises(ValueError):
                self.machines.change("PUT", ["placement"], lambda: wrong)

    def test_the_order_of_the_others_is_kept(self):
        ear = {"model": "ear", "node": "pc", "fallback": True, "then": ["a70", 3]}
        self.host([ear])
        self.assertEqual(self.machines.read()["assigned"], [dict(ear, then=["a70"])])
        give = {"model": "small", "node": "a70", "fallback": True, "then": ["pc"]}
        self.machines.change("PUT", ["placement"], lambda: give)
        self.assertEqual(self.sent[-1][2], {"assigned": [dict(ear, then=["a70"]), give]})
        for wrong in ("pc", [1], None):
            with self.assertRaises(ValueError):
                self.machines.change("PUT", ["placement"], lambda: dict(give, then=wrong))

    def test_the_owner_decides_whether_a_password_is_needed(self):
        self.password = False  # said by the page, not imposed
        self.host([])
        self.assertFalse(self.machines.read()["protected"])
        self.assertEqual(self.machines.change("POST", ["machines", "code"], dict)["code"], "AAAA-BBBB-CCCC")
        change = lambda data: self.machines.change("POST", ["machines", "adoption"], lambda: data)  # noqa: E731
        self.assertTrue(change({"mode": "open", "password": "left over"})["ok"])
        self.assertEqual(self.sent[-1], ("PUT", "/network", {"adoption": "open"}))
        change({"mode": "password", "password": "blue garden"})
        self.assertEqual(self.sent[-1][2], {"adoption": "password", "adoption_password": "blue garden"})
        with self.assertRaises(ValueError):
            change({"mode": "yes"})
        self.machines.change("POST", ["machines", "a1b2", "accept"], lambda: {"password": "blue garden"})
        self.assertEqual(self.sent[-1], ("POST", "/nodes/a1b2/accept", {"password": "blue garden"}))

    def test_a_channel_of_another_machine_is_set_from_here(self):
        change = lambda **data: self.machines.change("PUT", ["machines", "a70", "channels", "llm"], lambda: data)  # noqa: E731
        self.host([])
        self.assertEqual(change(off=True)["sortie"], "llm is closed on Galaxy.")
        self.assertEqual(self.sent[-1], ("PUT", "/nodes/a70/channels/llm", {"off": True}))
        self.assertTrue(change(model="big")["ok"])
        for wrong in ({}, {"off": 1}, {"off": True, "warm": True}, {"restart": True}, {"model": None}):
            with self.assertRaises(ValueError):
                change(**wrong)
        # The model this machine counts on there is not changed behind its back.
        self.host([{"model": "small", "node": "a70", "fallback": True}])
        count = len(self.sent)
        self.assertFalse(change(model="big")["ok"])
        self.assertEqual(len(self.sent), count)
        self.assertTrue(change(loaded=False)["ok"])

    def test_names_stay_inside_their_route(self):
        self.machines.change("DELETE", ["machines", "../keys/1"], dict)
        self.assertEqual(self.sent[-1][1], "/nodes/..%2Fkeys%2F1")
        for method, path in (("GET", ["machines"]), ("POST", ["machines", ""]), ("PUT", ["machines"]), ("POST", ["machines", "a", "b"])):
            self.assertIsNone(self.machines.change(method, path, dict))


class Temperature(unittest.TestCase):
    def read(self, *zones):
        with tempfile.TemporaryDirectory() as folder:
            for number, (kind, value) in enumerate(zones):
                zone = Path(folder) / f"thermal_zone{number}"
                zone.mkdir()
                (zone / "type").write_text(kind)
                (zone / "temp").write_text(value)
            return charger(None).temperature(Path(folder))

    def test_a_phone_says_the_one_of_its_processor(self):
        self.assertEqual(self.read(("modem", "-274000"), ("battery", "28000"), ("cpu-1-0", "61000"), ("cpu-1-1", "63500")), 63)
        self.assertEqual(self.read(("cpu-0", "-274000"), ("soc", "41000")), 41)
        self.assertIsNone(self.read(("modem", "-274000"), ("broken", "?")))


class AvecSystemd(unittest.TestCase):
    def test_systemctl_decides(self):
        self.assertFalse(charger("/usr/bin/systemctl").SANS_SYSTEMD)
        self.assertTrue(charger(None).SANS_SYSTEMD)


class Password(unittest.TestCase):
    """One password for the page, and the sessions it opens, through the panel's real handler."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "moawee" / "panel.json"
        self.panneau = charger("/usr/bin/systemctl")
        self.panneau.ACCES = access.Access(self.file)
        self.panneau.etat = lambda: {"etat": "vu"}
        self.panneau.connexions = lambda: {"statut": "ok"}
        self.panneau.agir = lambda donnees: {"ok": True, "sortie": "fait"}
        server = self.panneau.Serveur(("127.0.0.1", 0), self.panneau.Handler)
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def ask(self, method, path, body=None, **headers):
        connection = HTTPConnection("127.0.0.1", self.port, timeout=10)
        connection.request(method, path, None if body is None else json.dumps(body), headers)
        answer = connection.getresponse()
        given = answer.status, json.loads(answer.read()), answer.getheader("Set-Cookie")
        connection.close()
        return given

    def browser(self, path, body, **headers):
        """As the page sends it. Returns the status, the answer, and the cookie to show next."""
        status, answer, cookie = self.ask("POST", path, body, Origin=f"http://127.0.0.1:{self.port}", **headers)
        return status, answer, (cookie or "").split(";")[0]

    def test_without_a_password_nothing_changes(self):
        self.assertEqual(self.ask("GET", "/api/access")[1], {"password": False, "open": True, "network": False})
        self.assertEqual(self.ask("GET", "/api/etat")[:2], (200, {"etat": "vu"}))
        self.assertEqual(self.ask("POST", "/api/action", {"service": "chat", "action": "on"})[0], 200)
        self.assertEqual(self.ask("POST", "/api/access/login", {"password": "whatever"})[1]["code"], "no_password")
        self.assertFalse(self.file.exists())

    def test_once_set_everything_needs_a_session(self):
        self.assertEqual(self.browser("/api/access/password", {"new": "short"})[1]["code"], "password_length")
        status, answer, cookie = self.browser("/api/access/password", {"new": "correct horse"})
        self.assertEqual((status, answer), (200, {"ok": True}))  # the page is not given the token
        for method, path, body in (("GET", "/api/etat", None), ("GET", "/api/connexions", None),
                                   ("POST", "/api/action", {"service": "chat", "action": "on"}),
                                   ("DELETE", "/api/connexions/lm", None), ("GET", "/api/unknown", None)):
            self.assertEqual((method, path, self.ask(method, path, body)[1].get("code")), (method, path, "login_required"))
        self.assertEqual(self.ask("GET", "/api/etat", Cookie=cookie)[0], 200)
        self.assertEqual(self.ask("GET", "/api/etat", Cookie=cookie + "x")[0], 401)
        self.assertEqual(self.ask("GET", "/health")[0], 200)
        self.assertEqual(self.ask("GET", "/api/access")[1], {"password": True, "open": False, "network": False})
        kept = self.file.read_text(encoding="utf-8")
        self.assertNotIn("correct horse", kept)
        self.assertNotIn(cookie.partition("=")[2], kept)

    def test_the_cookie_is_the_browsers_alone(self):
        cookie = self.ask("POST", "/api/access/password", {"new": "correct horse"})[2]
        for attribute in ("HttpOnly", "SameSite=Strict", "Path=/"):
            self.assertIn(attribute, cookie)

    def test_a_program_signs_in_with_a_token(self):
        self.browser("/api/access/password", {"new": "correct horse"})
        token = self.ask("POST", "/api/access/login", {"password": "correct horse"})[1]["token"]
        self.assertEqual(self.ask("GET", "/api/etat", Authorization=f"Bearer {token}")[0], 200)
        self.assertEqual(self.ask("POST", "/api/access/logout", {}, Authorization=f"Bearer {token}")[0], 200)
        self.assertEqual(self.ask("GET", "/api/etat", Authorization=f"Bearer {token}")[0], 401)

    def test_changing_it_needs_the_current_one_and_ends_the_other_sessions(self):
        first = self.browser("/api/access/password", {"new": "correct horse"})[2]
        self.assertEqual(self.browser("/api/access/password", {"new": "another one", "current": "wrong"})[1]["code"], "wrong_password")
        # A session is not enough either.
        self.assertEqual(self.browser("/api/access/password", {"new": "another one"}, Cookie=first)[1]["code"], "wrong_password")
        status, _, second = self.browser("/api/access/password", {"new": "another one", "current": "correct horse"})
        self.assertEqual(status, 200)
        self.assertEqual([self.ask("GET", "/api/etat", Cookie=c)[0] for c in (first, second)], [401, 200])
        self.assertEqual(self.browser("/api/access/login", {"password": "correct horse"})[0], 401)

    def test_wrong_passwords_have_to_wait(self):
        self.browser("/api/access/password", {"new": "correct horse"})
        codes = [self.browser("/api/access/login", {"password": f"guess {i}"})[1]["code"] for i in range(access.TRIES + 1)]
        self.assertEqual(codes, ["wrong_password"] * access.TRIES + ["too_many_tries"])
        self.assertEqual(self.browser("/api/access/login", {"password": "correct horse"})[0], 429)  # even the right one
        self.panneau.ACCES.failures["127.0.0.1"] = (access.TRIES, 0)
        self.assertEqual(self.browser("/api/access/login", {"password": "correct horse"})[0], 200)
        self.assertEqual(self.panneau.ACCES.failures, {})

    def test_another_site_cannot_set_or_use_it(self):
        for path, body in (("/api/access/password", {"new": "correct horse"}), ("/api/access/logout", {})):
            self.assertEqual(self.ask("POST", path, body, Origin="http://evil.example")[0], 403)
        self.assertFalse(self.file.exists())

    def test_a_session_ends_and_a_damaged_file_opens_nothing(self):
        cookie = self.browser("/api/access/password", {"new": "correct horse"})[2]
        kept = json.loads(self.file.read_text(encoding="utf-8"))
        kept["sessions"] = {d: 1 for d in kept["sessions"]}
        self.file.write_text(json.dumps(kept), encoding="utf-8")
        self.assertEqual(self.ask("GET", "/api/etat", Cookie=cookie)[0], 401)
        for damaged in ("{", "[]", '{"password": null}', "{}"):
            self.file.write_text(damaged, encoding="utf-8")
            self.assertEqual((damaged, self.ask("GET", "/api/etat", Cookie=cookie)[0]), (damaged, 401))
            self.assertEqual(self.browser("/api/access/password", {"new": "mine from now"})[1]["code"], "access_unreadable")
        self.assertTrue(self.panneau.ACCES.reset())
        self.assertEqual(self.ask("GET", "/api/etat")[0], 200)

    def test_the_owner_sets_it_on_the_machine(self):
        self.browser("/api/access/password", {"new": "correct horse"})
        with self.assertRaises(access.Refused):
            self.panneau.ACCES.set("short", "", "", owner=True)
        self.assertEqual(self.browser("/api/access/login", {"password": "correct horse"})[0], 200)  # still there
        self.panneau.ACCES.set("another one", "", "", owner=True)
        self.assertEqual(self.browser("/api/access/login", {"password": "another one"})[0], 200)


class SharedView(unittest.TestCase):
    """machines.js and machines.css: one copy, for the page and for the app on Windows and Android."""
    FILES = ("machines.css", "machines.js")

    def test_the_page_is_served_with_both_files_in_it(self):
        page = charger(None).page().decode()
        for name in self.FILES:
            self.assertIn((DEPOT / "panneau" / name).read_text(encoding="utf-8"), page)
            self.assertNotIn(f'"{name}"', page)  # nothing left to fetch: the panel has no route for it

    def test_nothing_in_them_closes_its_own_tag(self):
        for name in self.FILES:
            self.assertNotRegex((DEPOT / "panneau" / name).read_text(encoding="utf-8").lower(), "</(script|style)")

    def test_the_app_is_built_from_the_same_files(self):
        app = DEPOT / "interface"
        listed = json.loads((app / "tauri.conf.json").read_text(encoding="utf-8"))["build"]["frontendDist"]
        page = (app / "ui" / "index.html").read_text(encoding="utf-8")
        android = (app / "android" / "build.py").read_text(encoding="utf-8")
        for name in self.FILES:
            self.assertIn(f"../panneau/{name}", listed)
            self.assertIn(f'"{name}"', page)
            self.assertIn(f'"{name}"', android)
            self.assertFalse((app / "ui" / name).exists(), "a second copy")

    def test_a_machine_not_heard_yet_keeps_the_channels_of_its_models(self):
        read = machines.machine_read({"id": "a", "status": "offline", "capabilities": {}, "models": [
            {"id": "piper", "channels": ["tts"]}, {"id": "lfm", "channels": ["llm"]}, {"id": "qwen", "channels": ["llm"]},
            {"id": "theirs", "channels": ["llm"], "connection": "studio"}, {"id": "odd", "channels": "llm"}]})
        self.assertEqual([(c["id"], c["models"], c["past"], c["loaded"]) for c in read["channels"]],
                         [("tts", ["piper"], True, False), ("llm", ["lfm", "qwen"], True, False)])
        self.assertIsNone(read["memory_free_mb"])


if __name__ == "__main__":
    unittest.main()
