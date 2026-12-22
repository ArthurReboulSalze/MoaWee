"""Test bench: the panel's real Handler and real etat() in plain HTTP, away from
the machine, plus a small fake gateway.

Faked: /proc and /sys readings, systemctl, and the ctl commands (recorded, and applied to a fake
home folder the way bin/serviceictl would). The gateway address is given to the panel through
MOAWEE_PASSERELLE, as on a real machine.

Test routes on the panel's port:
  GET /__actions            ctl commands run, and the requests the gateway received
  GET /__vider              forget them
  GET /__catalogue?vrai|cinq|absent
  GET /__passerelle?ok|ancienne|sans-champs|lente|arret
  GET /__imagectl?1|0       the fifth channel gets (or loses) its command
  GET /__oublier            the panel forgets what the gateway last said
  GET /__remise             everything back to the starting state
"""
import importlib.util
import json
import os
import random
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

DEPOT = Path(__file__).resolve().parents[2]
ICI = Path(os.environ["MOAWEE_BENCH"])  # the working folder run.py made
MAISON = ICI / "maison2"
PORT, PORT_PASSERELLE = int(os.environ["BENCH_PANEL"]), int(os.environ["BENCH_GATEWAY"])

os.environ["MOAWEE_PASSERELLE"] = f"http://127.0.0.1:{PORT_PASSERELLE}/"
os.environ.pop("MOAWEE_CLE", None)
sys.path.insert(0, str(DEPOT / "panneau"))  # access.py, beside it
spec = importlib.util.spec_from_file_location("serveur", DEPOT / "panneau" / "serveur.py")
serveur = importlib.util.module_from_spec(spec)
spec.loader.exec_module(serveur)

# A fake home: env files, empty model files, and the ctl commands. Gemma and the "tom" voice are
# missing on purpose.
PRESENTS = ["transcription/models/cohere-transcribe-2.0-nano-Q4_K_M.gguf",
            "plamo/models/plamo-3-translate-0.8b-Q4_K_M.gguf",
            "chat/models/LFM3-1.7B-QAD-Q4_0.gguf", "chat/models/Qwen3.5-2B-Q4_0.gguf",
            "chat/models/Ministral-3-3B-Instruct-2512-Q4_0.gguf",
            "piper/voix/fr_FR-upmc-medium.onnx", "piper/voix/fr_FR-siwis-medium.onnx",
            "kokoro/models/kokoro-v1.0.int8.onnx", "kokoro/models/voices-v1.0.bin",
            ".local/bin/voixctl", ".local/bin/plamoctl", ".local/bin/chatctl", ".local/bin/transcriptionctl",
            "pipeline/.garde"]
for chemin in PRESENTS:
    (MAISON / chemin).parent.mkdir(parents=True, exist_ok=True)
    (MAISON / chemin).write_bytes(b"")
(MAISON / "voix").mkdir(exist_ok=True)
serveur.HOME = serveur.MAISON = MAISON
serveur.WINDOWS = serveur.SANS_SYSTEMD = False  # this bench plays a Linux machine, wherever it runs
serveur.BIN = MAISON / ".local/bin"
VRAI_CATALOGUE = serveur.CATALOGUE

# A catalogue with a fifth channel, written next to this file.
cinq = json.loads(VRAI_CATALOGUE.read_text(encoding="utf-8"))
cinq["channels"]["image"] = {"name": "Image generation", "streaming": "whole", "role": "image", "port": 8885,
                             "default": "tiny-diffusion"}
cinq["models"]["tiny-diffusion"] = {"name": "Tiny Diffusion", "channels": ["image"], "engine": "sd.cpp",
                                    "files": ["tiny-diffusion-Q4.gguf"], "memory_mb": 1900}
cinq["models"]["pixel-art-xs"] = {"name": "Pixel Art XS", "channels": ["image"], "engine": "sd.cpp",
                                  "files": ["pixel-art-xs.gguf"], "memory_mb": 900}
CINQ = ICI / "catalogue-cinq.json"
CINQ.write_text(json.dumps(cinq, indent=1), encoding="utf-8")

NOMS = {"voixctl": ("voix", "Voix"), "plamoctl": ("plamo", "Traduction"), "chatctl": ("chat", "Discussion"),
        "transcriptionctl": ("transcription", "Voix vers texte"), "imagectl": ("image", "Image")}
CHAT = {"lfm": ("LFM3-1.7B-QAD-Q4_0.gguf", "LFM3 1.7B", 1480), "qwen": ("Qwen3.5-2B-Q4_0.gguf", "Qwen3.5 2B", 1720),
        "ministral": ("Ministral-3-3B-Instruct-2512-Q4_0.gguf", "Ministral 3 3B", 2900),
        "gemma": ("gemma-4-E2B_q4_0-it.gguf", "Gemma 4 E2B", 3150)}
IDS = {"lfm3-1.7b": "lfm", "qwen3.5-2b": "qwen", "ministral-3-3b": "ministral", "gemma-4-e2b": "gemma"}
# systemd's word for each unit: chat.service has no [Install] section.
CONFLITS = {"chat": ["plamo.service"], "plamo": []}
GENES = {"plamo": ["chat.service"], "chat": []}
ETATS, ACTIONS, RECUES = {}, [], []
PASSERELLE = {"mode": "ok", "serveur": None, "canaux": {}, "appels": 0}


def remise():
    ETATS.clear()
    ETATS.update({"voix": {"actif": True, "fichier": "disabled", "rss": 212},
                  "plamo": {"actif": True, "fichier": "enabled", "rss": 742},
                  "chat": {"actif": False, "fichier": "static", "rss": 1480},
                  "transcription": {"actif": True, "fichier": "enabled", "rss": 431},
                  "image": {"actif": False, "fichier": "disabled", "rss": 1850}})
    (MAISON / "voix" / "voix.env").write_text("VOIX=jessica\n", encoding="utf-8")
    (MAISON / "chat" / "chat.env").write_text("MODELE=LFM3-1.7B-QAD-Q4_0.gguf\n", encoding="utf-8")
    (MAISON / ".local/bin/imagectl").unlink(missing_ok=True)
    serveur.CATALOGUE = VRAI_CATALOGUE
    ACTIONS.clear()
    RECUES.clear()
    PASSERELLE["canaux"] = {c: {"locked": False, "warm": False} for c in ("stt", "tts", "translation", "llm")}
    allumer_passerelle("ok")
    serveur.ETATS["quand"] = None


def meminfo():
    total = 3847
    pris = 690 + sum(e["rss"] for e in ETATS.values() if e["actif"]) + random.randint(-25, 25)
    return {"MemTotal": total * 1024, "MemAvailable": (total - pris) * 1024,
            "SwapTotal": 2048 * 1024, "SwapFree": (2048 - 96) * 1024}


def allumer(nom):
    ETATS[nom]["actif"] = True
    for autre in CONFLITS.get(nom, []) + GENES.get(nom, []):  # Conflicts= works both ways
        ETATS[autre.replace(".service", "")]["actif"] = False


def ctl(cmd):
    nom, titre = NOMS[Path(cmd[0]).name]
    e, action = ETATS[nom], cmd[1]
    if action == "on":
        allumer(nom)
        return 0, f"{titre} : prêt"
    if action == "off":
        e["actif"] = False
        return 0, f"{titre} : éteint jusqu'au prochain démarrage"
    if action == "redemarrer":
        allumer(nom)
        return 0, f"{titre} : prêt"
    if action == "activer":
        if e["fichier"] == "static":
            return 1, f"{titre} se charge à la demande : il n'a pas de démarrage automatique à activer"
        e["fichier"] = "enabled"
        allumer(nom)
        return 0, f"{titre} : prêt"
    if action == "desactiver":
        e["actif"] = False
        if e["fichier"] != "static":
            e["fichier"] = "disabled"
        return 0, f"{titre} : éteint, il ne démarrera plus avec la machine tant que tu ne l'actives pas"
    if action == "demarrage":
        if e["fichier"] == "static":
            return 1, f"{titre} se charge à la demande : ce service n'a pas de démarrage automatique"
        e["fichier"] = "enabled" if cmd[2] == "oui" else "disabled"
        return 0, f"{titre} : démarrage réglé"
    if action == "choisir" and nom == "chat":
        court = IDS.get(cmd[2], cmd[2])
        if court not in CHAT:
            return 2, "Usage: chatctl choisir {lfm|qwen|ministral|gemma}"
        fichier, affiche, rss = CHAT[court]
        if not (MAISON / "chat" / "models" / fichier).is_file():
            return 1, f"Modèle absent : {fichier}"
        (MAISON / "chat" / "chat.env").write_text(f"MODELE={fichier}\n", encoding="utf-8")
        e["rss"] = rss
        return 0, f"Modèle choisi : {affiche}\n" + ("Discussion : prêt" if e["actif"] else "(il servira au prochain allumage)")
    if action == "choisir" and nom == "voix":
        if cmd[2] not in ("jessica", "pierre", "siwis", "tom", "kokoro", "audio8"):
            return 2, "Usage: voixctl choisir {jessica|pierre|siwis|tom|kokoro|audio8}"
        (MAISON / "voix" / "voix.env").write_text(f"VOIX={cmd[2]}\n", encoding="utf-8")
        affiche = "Kokoro" if cmd[2] == "kokoro" else f"Piper {cmd[2]}"
        return 0, f"Voix choisie : {affiche}\n" + ("Voix : prêt" if e["actif"] else "(elle servira au prochain allumage)")
    return 2, f"Usage: {Path(cmd[0]).name} {{on|off|redemarrer|activer|desactiver|status}}"


def faux_run(cmd, **kw):
    cmd = [str(c) for c in cmd]
    if cmd[0] == "systemctl":
        nom = cmd[-1].replace(".service", "")
        e = ETATS.get(nom)
        if "is-active" in cmd:
            return subprocess.CompletedProcess(cmd, 0 if e and e["actif"] else 3, stdout="", stderr="")
        if "is-enabled" in cmd:
            if not e:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="Failed to get unit file state")
            mot = e["fichier"]
            return subprocess.CompletedProcess(cmd, 0 if mot in ("enabled", "static") else 1, stdout=mot + "\n", stderr="")
        if "Conflicts" in cmd:
            lignes = " ".join(CONFLITS.get(nom, []) + ["shutdown.target"]) + "\n" + " ".join(GENES.get(nom, [])) + "\n"
            return subprocess.CompletedProcess(cmd, 0, stdout=lignes, stderr="")
        raise AssertionError(f"systemctl call not faked: {cmd}")
    ACTIONS.append([Path(cmd[0]).name] + cmd[1:])
    code, sortie = ctl(cmd)
    return subprocess.CompletedProcess(cmd, code, stdout=sortie + "\n", stderr="")


serveur.meminfo = meminfo
serveur.systeme = lambda: {"temp": 52, "charge": [0.42, 0.61, 0.70], "uptime": 93784}
serveur.pid_de = lambda unit: unit if ETATS.get(unit, {}).get("actif") else None
serveur.rss_mo = lambda pid: ETATS[pid]["rss"] if pid else None
serveur.subprocess.run = faux_run

# --- the fake gateway

TITRES = {"stt": "Speech to text", "tts": "Text to speech", "translation": "Translation", "llm": "Chat"}
MODELES = {"stt": ["cohere-transcribe-2.0-nano"], "tts": ["piper", "kokoro"], "translation": ["plamo-3-translate"],
           "llm": ["lfm3-1.7b", "qwen3.5-2b"]}
GRAINS = {"stt": "whole", "tts": "sentences", "translation": "tokens", "llm": "tokens"}
SERVICE = {"stt": "transcription", "tts": "voix", "translation": "plamo", "llm": "chat"}


class Passerelle(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def envoyer(self, code, corps):
        corps = json.dumps(corps).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def erreur(self, http, code, message):
        self.envoyer(http, {"error": {"message": message, "type": "moawee_error", "code": code}})

    def canal(self, c):
        return {"name": TITRES[c], "model": MODELES[c][0], "models": MODELES[c], "streaming": GRAINS[c],
                "loaded": ETATS[SERVICE[c]]["actif"], **PASSERELLE["canaux"][c]}

    def do_GET(self):
        mode = PASSERELLE["mode"]
        if self.path == "/health":
            return self.envoyer(200, {"status": "ok", "version": "0.2.0"})
        if self.path != "/moawee/v1/capabilities" or mode == "ancienne":
            return self.erreur(404, "not_found", "chemin inconnu")
        PASSERELLE["appels"] += 1
        if mode == "lente":
            time.sleep(4)
        canaux = {c: self.canal(c) for c in TITRES}
        if mode == "sans-champs":
            canaux = {c: {k: v for k, v in f.items() if k in ("model", "models", "streaming")} for c, f in canaux.items()}
        self.envoyer(200, {"server": "moawee", "version": "0.3.0", "spec": 2,
                           "machine": {"os": "linux", "arch": "aarch64", "cores": 8, "memory_mb": 3847, "tier": "tiny"},
                           "channels": canaux})

    def do_PUT(self):
        corps = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))))
        RECUES.append(["PUT", self.path, corps])
        if self.headers.get("Origin"):
            return self.erreur(403, "origin_refused", "origine refusée")
        c = self.path.rsplit("/", 1)[-1]
        if PASSERELLE["mode"] == "ancienne" or not self.path.startswith("/moawee/v1/channels/") or c not in TITRES:
            return self.erreur(404, "not_found", "chemin inconnu")
        etat, avis = PASSERELLE["canaux"][c], []
        if corps.get("locked") is True and not etat["locked"]:
            if c == "llm":  # does not fit: refused, with the figures
                return self.erreur(503, "insufficient_memory",
                                   "lfm3-1.7b needs 1500 MB: 900 MB are free and Speech to text (450 MB) is locked. "
                                   "Unlock it or choose a smaller model.")
            if c == "tts" and PASSERELLE["canaux"]["stt"]["locked"] and PASSERELLE["canaux"]["translation"]["locked"]:
                return self.erreur(409, "lock_too_large",
                                   "Locking Text to speech (350 MB) too would leave no room: Speech to text (450 MB) "
                                   "and Translation (750 MB) are locked, of 3847 MB.")
            if c == "translation":
                avis.append("With Translation locked, Chat (lfm3-1.7b, 1500 MB) no longer fits: 1210 MB stay free.")
            time.sleep(0.3)  # the model loads
        for champ in ("locked", "warm"):
            if isinstance(corps.get(champ), bool):
                etat[champ] = corps[champ]
        self.envoyer(200, dict(self.canal(c), warnings=avis))

    def log_message(self, *args):
        pass


def allumer_passerelle(mode):
    PASSERELLE["mode"] = mode
    srv = PASSERELLE["serveur"]
    if mode == "arret" and srv:
        srv.shutdown()
        srv.server_close()
        PASSERELLE["serveur"] = None
    elif mode != "arret" and not srv:
        srv = PASSERELLE["serveur"] = ThreadingHTTPServer(("127.0.0.1", PORT_PASSERELLE), Passerelle)
        srv.daemon_threads = True
        threading.Thread(target=srv.serve_forever, daemon=True).start()


class Essai(serveur.Handler):
    def do_GET(self):
        chemin, _, valeur = self.path.partition("?")
        if chemin == "/__actions":
            return self.envoyer(200, {"ctl": ACTIONS, "passerelle": RECUES, "appels": PASSERELLE["appels"],
                                      "etats": PASSERELLE["canaux"]})
        if chemin == "/__vider":
            ACTIONS.clear()
            RECUES.clear()
            return self.envoyer(200, {})
        if chemin == "/__catalogue":
            serveur.CATALOGUE = {"vrai": VRAI_CATALOGUE, "cinq": CINQ}.get(valeur, ICI / "absent" / "models.json")
            return self.envoyer(200, {"catalogue": str(serveur.CATALOGUE)})
        if chemin == "/__passerelle":
            allumer_passerelle(valeur)
            serveur.ETATS["quand"] = None
            if valeur == "arret":
                # On Linux a stopped gateway refuses the connection at once. Here (Windows) the
                # attempt runs into the delay instead, which the panel reads as "busy": make it
                # a gateway that has been gone for a while.
                serveur.ETATS["bon"] = None
            return self.envoyer(200, {"mode": valeur})
        if chemin == "/__imagectl":
            if valeur == "1":
                (MAISON / ".local/bin/imagectl").write_bytes(b"")
            else:
                (MAISON / ".local/bin/imagectl").unlink(missing_ok=True)
            return self.envoyer(200, {})
        if chemin == "/__oublier":
            serveur.ETATS["quand"] = None
            return self.envoyer(200, {})
        if chemin == "/__remise":
            remise()
            return self.envoyer(200, {})
        return super().do_GET()


if __name__ == "__main__":
    remise()
    srv = serveur.Serveur(("127.0.0.1", PORT), Essai)
    print(f"faux panneau : http://127.0.0.1:{PORT} · fausse passerelle : {os.environ['MOAWEE_PASSERELLE']}", flush=True)
    srv.serve_forever()
