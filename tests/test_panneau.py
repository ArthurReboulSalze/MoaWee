"""The panel's server on machines that do not have everything the Orange Pi has. Its page is tested in
a browser by tests/panel/run.py."""
import importlib.util
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

DEPOT = Path(__file__).resolve().parents[1]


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
        self.panneau.HOME = Path(maison.name)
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


class AvecSystemd(unittest.TestCase):
    def test_systemctl_decides(self):
        self.assertFalse(charger("/usr/bin/systemctl").SANS_SYSTEMD)
        self.assertTrue(charger(None).SANS_SYSTEMD)


if __name__ == "__main__":
    unittest.main()
