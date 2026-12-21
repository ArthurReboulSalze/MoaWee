#!/usr/bin/env python3
"""Panneau web de MoaWee : surveillance seulement. État des services, actions, mémoire.

La discussion, la dictée et la traduction se font dans l'appli MoaWee (interface/),
qui n'appelle ici que GET /api/etat, POST /api/action et GET /health.

Aucune dépendance : stdlib uniquement. Sert index.html et /api/*, sur 0.0.0.0:8890.
En HTTPS si tls/panneau.crt et tls/panneau.key existent (voir outils/certificats.py).
"""
import json
import socket
import ssl
import subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path.home()
BIN = HOME / ".local/bin"
SERVICES = {"voix": "voixctl", "plamo": "plamoctl", "chat": "chatctl", "transcription": "transcriptionctl"}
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


def etat():
    m = meminfo()
    services = {}
    for nom, ctl in SERVICES.items():
        actif = subprocess.run(["systemctl", "--user", "-q", "is-active", f"{nom}.service"]).returncode == 0
        auto = subprocess.run(["systemctl", "--user", "-q", "is-enabled", f"{nom}.service"]).returncode == 0
        services[nom] = {"actif": actif, "auto": auto, "rss": rss_mo(pid_de(nom))}
    voix = (HOME / "voix" / "voix.env").read_text(encoding="utf-8").strip().split("=", 1)[-1] or "jessica"
    modele = (HOME / "chat" / "chat.env").read_text(encoding="utf-8").strip().split("=", 1)[-1]
    return {"services": services, "voix": voix, "modele": modele,
            "systeme": systeme(),
            "memoire": {"dispo": m["MemAvailable"] // 1024, "total": m["MemTotal"] // 1024,
                        "swap_util": (m["SwapTotal"] - m["SwapFree"]) // 1024, "swap_total": m["SwapTotal"] // 1024}}


def systeme():
    import os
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
    def envoyer(self, code, corps, mime="application/json"):
        if not isinstance(corps, bytes):
            corps = json.dumps(corps).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        chemin = self.path.split("?", 1)[0]
        if chemin == "/health":  # pour panneauctl, comme les autres services
            return self.envoyer(200, {"status": "ok"})
        if chemin == "/api/etat":
            return self.envoyer(200, etat())
        if chemin in ("/", "/index.html"):
            return self.envoyer(200, (HOME / "panneau" / "index.html").read_bytes(), "text/html; charset=utf-8")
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
            ctl = SERVICES[donnees["service"]]
            if "choisir" in donnees:
                cmd = [str(BIN / ctl), "choisir", str(donnees["choisir"])]
            else:
                cmd = [str(BIN / ctl), str(donnees["action"])]
        except (ValueError, KeyError) as erreur:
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