#!/usr/bin/env python3
"""Panneau web de MoaWee : etat des services, actions, memoire, discussion, traduction.

Aucune dependance : stdlib uniquement. Sert index.html et /api/*, sur 0.0.0.0:8890.
En HTTPS si tls/panneau.crt et tls/panneau.key existent (voir outils/certificats.py) :
le micro du navigateur n'est permis que sur une page securisee.
"""
import base64
import json
import socket
import ssl
import struct
import subprocess
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path.home()
BIN = HOME / ".local/bin"
SERVICES = {"voix": "voixctl", "plamo": "plamoctl", "chat": "chatctl", "transcription": "transcriptionctl"}
PORT = 8890
MAX_BODY = 10_000
TLS = HOME / "panneau" / "tls"
PASSERELLE = "http://127.0.0.1:8884/v1/chat/completions"
ECOUTE = "http://127.0.0.1:8884/v1/audio/transcriptions"
VOIX = "http://127.0.0.1:8884/v1/audio/speech"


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

    def relais(self, chemin):
        """Relais vers la passerelle (8884), qui charge le modèle demandé."""
        try:
            longueur = int(self.headers.get("Content-Length", "0"))
            corps = self.rfile.read(longueur) if longueur else b""
        except ValueError:
            return self.envoyer(400, {"error": "corps invalide"})
        try:
            # Tout passe par la passerelle : elle recharge la transcription et la voix si un
            # gros modèle de discussion les a remplacées.
            if chemin == "/api/parler/stream":  # voix phrase par phrase : un fichier Ogg par phrase,
                donnees = json.loads(corps)       # préfixé par sa taille sur 4 octets
                req = urllib.request.Request(VOIX, data=json.dumps({
                    "input": str(donnees.get("text", "")), "lang": str(donnees.get("lang", "")),
                    "response_format": "opus", "stream_format": "sse"}).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/octet-stream")
                    self.end_headers()
                    for ligne in r:
                        if not ligne.startswith(b"data:"):
                            continue
                        evenement = json.loads(ligne[5:])
                        if evenement.get("type") == "speech.audio.delta":
                            audio = base64.b64decode(evenement["audio"])
                            self.wfile.write(struct.pack(">I", len(audio)) + audio)
                            self.wfile.flush()
                return
            # Discussion et traduction passent par la passerelle : elle charge le modèle
            # demandé et décharge l'autre, la mémoire n'en tenant qu'un.
            if chemin == "/api/chat/stream":
                req = urllib.request.Request(PASSERELLE,
                                             data=corps, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    self.send_response(200)
                    self.send_header("Content-Type", "text/event-stream")
                    self.send_header("Cache-Control", "no-cache")
                    self.end_headers()
                    while True:  # relaie le flux de tokens au fur et à mesure
                        bloc = r.read1(2048)
                        if not bloc:
                            break
                        self.wfile.write(bloc)
                        self.wfile.flush()
                return
            if chemin == "/api/traduire":  # traduction PLaMo, même appel que le pipeline (target_lang)
                donnees = json.loads(corps)
                texte = str(donnees.get("text", ""))[:20_000]
                langue = str(donnees.get("langue", "en"))
                if not texte.strip():
                    return self.envoyer(400, {"error": "texte vide"})
                req = urllib.request.Request(PASSERELLE,
                    data=json.dumps({"model": f"traduction:{langue}",
                                     "messages": [{"role": "user", "content": texte}]}).encode(),
                    headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    resultat = json.loads(r.read())["choices"][0]["message"]["content"].strip()
                return self.envoyer(200, {"result": resultat})
            if chemin == "/api/chat":
                req = urllib.request.Request(PASSERELLE,
                                             data=corps, headers={"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    reponse = json.loads(r.read())
                return self.envoyer(200, {"reponse": reponse["choices"][0]["message"]["content"]})
            if chemin == "/api/entendre":
                bord = "moawee-panneau"
                formulaire = (f"--{bord}\r\nContent-Disposition: form-data; name=\"language\"\r\n\r\nfr\r\n"
                              f"--{bord}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"micro.wav\"\r\n"
                              "Content-Type: audio/wav\r\n\r\n").encode() + corps + f"\r\n--{bord}--\r\n".encode()
                req = urllib.request.Request(ECOUTE, data=formulaire,
                                             headers={"Content-Type": f"multipart/form-data; boundary={bord}"})
                with urllib.request.urlopen(req, timeout=300) as r:
                    return self.envoyer(200, json.loads(r.read()))
            donnees = json.loads(corps)  # /api/parler : la voix d'un texte entier, en wav
            donnees["response_format"] = "wav"
            req = urllib.request.Request(VOIX, data=json.dumps(donnees).encode(),
                                         headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=300) as r:
                self.envoyer(200, r.read(), "audio/wav")
        except Exception as erreur:  # service éteint, délai, etc.
            self.envoyer(502, {"error": f"{chemin} : {erreur}"})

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
        if self.path in ("/api/chat", "/api/chat/stream", "/api/entendre", "/api/parler", "/api/parler/stream",
                         "/api/traduire"):
            return self.relais(self.path)
        if self.path == "/api/garder":
            longueur = int(self.headers.get("Content-Length", "0"))
            corps = self.rfile.read(longueur)
            (HOME / "panneau" / "dernier.wav").write_bytes(corps)
            return self.envoyer(200, {"ok": True, "octets": len(corps)})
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