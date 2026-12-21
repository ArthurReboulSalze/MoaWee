#!/usr/bin/env python3
"""MoaWee's administration page: the machine's stats, the four channels, a model choice for each.

Chat, dictation and translation are in the MoaWee app (interface/), which only calls
GET /api/etat, POST /api/action and GET /health here.

No dependency: standard library only. Serves index.html, logo.svg and /api/*, on 0.0.0.0:8890.
Over HTTPS if tls/panneau.crt and tls/panneau.key exist (see outils/certificats.py).
"""
import json
import os
import socket
import ssl
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path.home()
ICI = Path(__file__).resolve().parent
BIN = HOME / ".local/bin"
SERVICES = {"voix": "voixctl", "plamo": "plamoctl", "chat": "chatctl", "transcription": "transcriptionctl"}
# Channel -> the service that serves it today (services are still named after a model).
CANAUX = {"stt": "transcription", "tts": "voix", "translation": "plamo", "llm": "chat"}
# The one place where models are described. The repository's folders sit side by side on the machine.
CATALOGUE = Path(os.environ.get("MOAWEE_CATALOGUE") or ICI.parent / "catalogue" / "models.json")
# What "voixctl choisir" accepts (bin/serviceictl). The voices of the other languages are not
# chosen: the voice service takes them from the language of each request.
VOIX_AU_CHOIX = ("jessica", "pierre", "siwis", "tom", "kokoro")
PORT = 8890
MAX_BODY = 10_000
TLS = HOME / "panneau" / "tls"


def meminfo():
    d = {}
    for ligne in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
        cle, valeur = ligne.split(":", 1)
        d[cle.strip()] = int(valeur.split()[0])
    return d


def pid_de(unit):
    r = subprocess.run(["systemctl", "--user", "show", "-p", "MainPID", "--value", f"{unit}.service"],
                       capture_output=True, text=True)
    pid = r.stdout.strip()
    return int(pid) if pid.isdigit() and pid != "0" else None


def rss_mo(pid):
    if not pid:
        return None
    try:
        for ligne in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
            if ligne.startswith("VmRSS"):
                return int(ligne.split()[1]) // 1024
    except OSError:
        pass
    return None


def lire_env(chemin):
    """Value of a one-line KEY=value file, "" when the file is missing."""
    try:
        return chemin.read_text(encoding="utf-8").strip().split("=", 1)[-1]
    except OSError:
        return ""


def catalogue():
    """The catalogue, read at each call: it is small, and may change without a restart.
    None when it is missing or unreadable; the panel then only drives the services."""
    try:
        cat = json.loads(CATALOGUE.read_text(encoding="utf-8"))
        return cat if isinstance(cat["models"], dict) else None
    except (OSError, ValueError, KeyError, TypeError):
        return None


def modeles_du_canal(cat, canal):
    return {ident: fiche for ident, fiche in cat["models"].items() if canal in fiche.get("channels", ())}


def dossier(canal, fiche):
    """Where a model's files live on the machine (see the start scripts and systemd/)."""
    if canal == "tts":
        return HOME / "piper" / "voix" if fiche.get("engine") == "piper" else HOME / "kokoro" / "models"
    return HOME / CANAUX[canal] / "models"  # ~/transcription/models, ~/plamo/models, ~/chat/models


def installe(canal, fiche):
    """Are the model's files on the machine? Piper has no file of its own: one per voice."""
    ou = dossier(canal, fiche)
    if fiche.get("files"):
        return all((ou / fichier).is_file() for fichier in fiche["files"])
    return any((ou / f"{voix['file']}.onnx").is_file() for voix in fiche.get("voices", {}).values() if voix.get("file"))


def voix_installee(canal, fiche, voix):
    fichier = fiche["voices"][voix].get("file")
    return (dossier(canal, fiche) / f"{fichier}.onnx").is_file() if fichier else installe(canal, fiche)


def canaux(services, voix, fichier_chat, cat):
    """What the page shows for each channel: its service's state, its active model, its models."""
    resultat = {}
    for canal, service in CANAUX.items():
        # "choix": the machine has a command to change this channel's model (chatctl, voixctl).
        c = dict(services[service], service=service, modele=None, modeles=[], choix=canal in ("tts", "llm"))
        resultat[canal] = c
        if not cat:
            continue
        fiches = modeles_du_canal(cat, canal)
        for ident, fiche in fiches.items():
            modele = {"id": ident, "name": fiche.get("name", ident), "installed": installe(canal, fiche),
                      "memory_mb": fiche.get("memory_mb")}
            if canal == "tts":
                modele["voices"] = [
                    {"id": nom, "language": v.get("language"), "installed": voix_installee(canal, fiche, nom)}
                    for nom, v in fiche.get("voices", {}).items() if nom in VOIX_AU_CHOIX]
            c["modeles"].append(modele)
        if canal == "tts":
            c["voix"] = voix
            c["modele"] = next((i for i, f in fiches.items() if voix in f.get("voices", {})), None)
            continue
        fichier = {"llm": fichier_chat, "stt": lire_env(HOME / "transcription" / "modele.env")}.get(canal)
        if fichier:
            c["modele"] = next((i for i, f in fiches.items() if fichier in f.get("files", ())), None)
        else:  # nothing chosen on the machine: the service runs the channel's default model
            defaut = cat.get("channels", {}).get(canal, {}).get("default")
            c["modele"] = defaut if defaut in fiches else None
    return resultat


def commande_du_choix(donnees):
    """{canal, modele[, voix]} -> the ctl command that makes this model the channel's active one.
    ValueError when the choice cannot be made."""
    cat = catalogue()
    if not cat:
        raise ValueError("catalogue not found")
    canal, ident = str(donnees["canal"]), str(donnees["modele"])
    if canal not in CANAUX:
        raise ValueError(f"unknown channel: {canal}")
    fiche = modeles_du_canal(cat, canal).get(ident)
    if fiche is None:
        raise ValueError(f"unknown model for {canal}: {ident}")
    ctl = str(BIN / SERVICES[CANAUX[canal]])
    if canal == "llm":
        if not installe(canal, fiche):
            raise ValueError(f"model not installed on this machine: {ident}")
        return [ctl, "choisir", ident]
    if canal == "tts":  # the machine chooses a voice, which names its engine
        au_choix = [nom for nom in fiche.get("voices", {}) if nom in VOIX_AU_CHOIX]
        voix = str(donnees.get("voix") or (au_choix[0] if au_choix else ""))
        if voix not in au_choix:
            raise ValueError(f"unknown voice for {ident}: {voix}")
        if not voix_installee(canal, fiche, voix):
            raise ValueError(f"voice not installed on this machine: {voix}")
        return [ctl, "choisir", voix]
    raise ValueError(f"the model of {canal} cannot be changed yet")


def etat():
    m = meminfo()
    services = {}
    for nom, ctl in SERVICES.items():
        actif = subprocess.run(["systemctl", "--user", "-q", "is-active", f"{nom}.service"]).returncode == 0
        auto = subprocess.run(["systemctl", "--user", "-q", "is-enabled", f"{nom}.service"]).returncode == 0
        services[nom] = {"actif": actif, "auto": auto, "rss": rss_mo(pid_de(nom))}
    voix = lire_env(HOME / "voix" / "voix.env") or "jessica"
    modele = lire_env(HOME / "chat" / "chat.env")
    cat = catalogue()
    try:
        par_canal = canaux(services, voix, modele, cat)
    except (AttributeError, KeyError, TypeError):  # a catalogue that does not have the expected shape
        cat = None
        par_canal = canaux(services, voix, modele, None)
    # The first five keys are read by the desktop app (interface/): they keep their shape.
    return {"services": services, "voix": voix, "modele": modele,
            "systeme": systeme(),
            "memoire": {"dispo": m["MemAvailable"] // 1024, "total": m["MemTotal"] // 1024,
                        "swap_util": (m["SwapTotal"] - m["SwapFree"]) // 1024, "swap_total": m["SwapTotal"] // 1024},
            "canaux": par_canal, "catalogue": cat is not None}


def systeme():
    temp = None
    for zone in sorted(Path("/sys/class/thermal").glob("thermal_zone*/temp")):
        try:
            temp = int(zone.read_text().strip()) // 1000
            break
        except (OSError, ValueError):
            continue
    charge = os.getloadavg()
    uptime = int(float(Path("/proc/uptime").read_text().split()[0]))
    return {"temp": temp, "charge": list(charge), "uptime": uptime}


class Handler(BaseHTTPRequestHandler):
    def envoyer(self, code, corps, mime="application/json", cache=None):
        if not isinstance(corps, bytes):
            corps = json.dumps(corps).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(corps)))
        if cache:
            self.send_header("Cache-Control", cache)
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        chemin = self.path.split("?", 1)[0]
        if chemin == "/health":  # pour panneauctl, comme les autres services
            return self.envoyer(200, {"status": "ok"})
        if chemin == "/api/etat":
            return self.envoyer(200, etat())
        if chemin in ("/", "/index.html"):
            return self.envoyer(200, (ICI / "index.html").read_bytes(), "text/html; charset=utf-8")
        if chemin == "/logo.svg" and (ICI / "logo.svg").is_file():  # also the page's icon
            return self.envoyer(200, (ICI / "logo.svg").read_bytes(), "image/svg+xml", cache="public, max-age=86400")
        self.envoyer(404, {"error": "chemin inconnu"})

    def autre_site(self):
        """Une page d'un autre site ne doit pas piloter les services."""
        origine = self.headers.get("Origin")
        return bool(origine) and origine not in (f"https://{self.headers.get('Host')}",
                                                 f"http://{self.headers.get('Host')}")

    def do_POST(self):
        if self.autre_site():
            return self.envoyer(403, {"error": "origine refusee"})
        if self.path != "/api/action":
            return self.envoyer(404, {"error": "chemin inconnu"})
        try:
            longueur = int(self.headers.get("Content-Length", "0"))
            if not 0 < longueur <= MAX_BODY:
                raise ValueError("corps invalide")
            donnees = json.loads(self.rfile.read(longueur))
            if donnees.get("service") == "tout":
                # « Tout charger » laisse la discussion : elle se charge à la demande,
                # à la place de la traduction.
                sorties = [subprocess.run([str(BIN / c), str(donnees["action"])],
                                          capture_output=True, text=True).stdout.strip()
                           for nom, c in SERVICES.items()
                           if not (nom == "chat" and donnees["action"] == "on")]
                return self.envoyer(200, {"ok": True, "sortie": " · ".join(s for s in sorties if s)})
            if "canal" in donnees:  # a channel's model, by its catalogue id
                cmd = commande_du_choix(donnees)
            else:
                ctl = SERVICES[donnees["service"]]
                if "choisir" in donnees:
                    cmd = [str(BIN / ctl), "choisir", str(donnees["choisir"])]
                else:
                    cmd = [str(BIN / ctl), str(donnees["action"])]
        except (ValueError, KeyError, TypeError, AttributeError) as erreur:
            return self.envoyer(400, {"error": str(erreur)})
        r = subprocess.run(cmd, capture_output=True, text=True)
        self.envoyer(200, {"ok": r.returncode == 0, "sortie": (r.stdout + r.stderr).strip()})

    def log_message(self, *args):
        pass


def rediriger_vers_https(request):
    """Une adresse tapée en http:// sur le port HTTPS : renvoie vers la même page en https://
    au lieu de couper la connexion."""
    try:
        tete = request.recv(4096).decode("latin-1")
    except OSError:
        return
    lignes = tete.split("\r\n")
    morceaux = lignes[0].split(" ")
    chemin = morceaux[1] if len(morceaux) >= 2 and morceaux[1].startswith("/") else "/"
    hote = next((l.split(":", 1)[1].strip() for l in lignes[1:] if l.lower().startswith("host:")), "")
    if not hote or any(c in hote + chemin for c in "\r\n "):
        return
    reponse = (f"HTTP/1.1 301 Moved Permanently\r\nLocation: https://{hote}{chemin}\r\n"
               "Content-Length: 0\r\nConnection: close\r\n\r\n")
    try:
        request.sendall(reponse.encode("latin-1"))
    except OSError:
        pass


class Serveur(ThreadingHTTPServer):
    """Sert en HTTPS quand un contexte est donné. La poignée de main TLS se fait dans le fil
    de chaque connexion : un client qui ne l'achève pas ne bloque que lui, pas le serveur."""
    daemon_threads = True
    contexte = None

    def finish_request(self, request, client_address):
        if not self.contexte:
            return super().finish_request(request, client_address)
        request.settimeout(10)
        try:
            # Une poignée de main TLS commence par l'octet 0x16 ; sinon c'est du HTTP simple.
            premier = request.recv(1, socket.MSG_PEEK)
        except OSError:
            return
        if premier and premier != b"\x16":
            return rediriger_vers_https(request)
        try:
            connexion = self.contexte.wrap_socket(request, server_side=True)
        except OSError:  # pas du TLS, certificat refusé par le client, ou connexion abandonnée
            return
        try:
            connexion.settimeout(None)
            super().finish_request(connexion, client_address)
        finally:
            connexion.close()

    def handle_error(self, request, client_address):  # un client parti en route n'est pas une panne
        pass


if __name__ == "__main__":
    serveur = Serveur(("0.0.0.0", PORT), Handler)
    schema = "http"
    if (TLS / "panneau.crt").exists() and (TLS / "panneau.key").exists():
        serveur.contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        serveur.contexte.minimum_version = ssl.TLSVersion.TLSv1_2
        serveur.contexte.load_cert_chain(TLS / "panneau.crt", TLS / "panneau.key")
        schema = "https"
    print(f"panneau web : {schema}://0.0.0.0:{PORT}", flush=True)
    serveur.serve_forever()