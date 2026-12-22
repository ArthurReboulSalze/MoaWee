#!/usr/bin/env python3
"""MoaWee's administration page: the machine's stats, one card per channel, a model choice for each.

Chat, dictation and translation are in the MoaWee app (interface/), which only calls
GET /api/etat, POST /api/action and GET /health here.

The channels are the ones the catalogue declares. Whether a channel is locked or kept warm is
the gateway's business (docs/spec-v2.md): the panel reads it there and relays the changes.

No dependency: standard library only. Serves index.html, logo.svg and /api/*, on 0.0.0.0:8890.
Over HTTPS if tls/panneau.crt and tls/panneau.key exist (see outils/certificats.py).
"""
import http.client
import json
import os
import re
import socket
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path.home()
ICI = Path(__file__).resolve().parent
BIN = HOME / ".local/bin"
# The four services the machine has always had, and the command that drives each.
SERVICES = {"voix": "voixctl", "plamo": "plamoctl", "chat": "chatctl", "transcription": "transcriptionctl"}
# Channel -> the service that serves it today (these four are still named after a model).
# Any other channel of the catalogue is served by a service of its own name: <channel>.service,
# driven by <channel>ctl. Without that command, the channel is not set up on this machine.
CANAUX = {"stt": "transcription", "tts": "voix", "translation": "plamo", "llm": "chat"}
# Their titles, for a machine whose catalogue is missing.
TITRES = {"stt": "Speech to text", "tts": "Text to speech", "translation": "Translation", "llm": "Chat"}
NOM_SUR = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}\Z")  # a channel name that can also name a service
# The one place where models are described. The repository's folders sit side by side on the machine.
CATALOGUE = Path(os.environ.get("MOAWEE_CATALOGUE") or ICI.parent / "catalogue" / "models.json")
# What "voixctl choisir" accepts (bin/serviceictl). The voices of the other languages are not
# chosen: the voice service takes them from the language of each request.
VOIX_AU_CHOIX = ("jessica", "pierre", "siwis", "tom", "kokoro")
PORT = 8890
MAX_BODY = 10_000

# The gateway, on this machine: it keeps the "locked" and "warm" states and decides what fits.
# Its address can be given in MOAWEE_PASSERELLE; MoaWee's own routes are under /moawee/v1.
PASSERELLE = (os.environ.get("MOAWEE_PASSERELLE") or "http://127.0.0.1:8884").rstrip("/") + "/moawee/v1"
DELAI_ETATS = 1      # seconds /api/etat may wait for the gateway
FRAICHEUR = 3        # seconds its answer is kept
RETENUE = 12         # seconds before asking again a gateway that did not answer, or is too old
SURSIS = 60          # seconds what it last said holds while it is too busy to answer in time
DELAI_RELAIS = 240   # locking a channel loads its model: the gateway may take that long
MAX_REPONSE = 200_000
SANS_ETATS = {"ancienne": "Needs a newer gateway: this one cannot lock a channel or keep it warm.",
              "absente": "The gateway is not answering: nothing was changed."}
OUVREUR = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
PANNES = (OSError, http.client.HTTPException)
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


def canaux_declares(cat):
    """The channels, in the catalogue's order: {id: what the catalogue says of it}.
    Without a catalogue, or with one that declares none, the four the machine has always had."""
    declares = cat.get("channels") if cat else None
    if isinstance(declares, dict) and declares:
        return {str(canal): fiche if isinstance(fiche, dict) else {} for canal, fiche in declares.items()}
    return {canal: {} for canal in CANAUX}


def titre_du(canal, declares):
    return str(declares.get(canal, {}).get("name") or TITRES.get(canal, canal))


def service_du(canal):
    """The service that serves a channel, None when the channel's name cannot name one."""
    return CANAUX.get(canal) or (canal if NOM_SUR.match(canal) else None)


def ctl_du(service):
    return SERVICES.get(service, f"{service}ctl")


def en_place(service):
    """Does this machine have the command that drives this service?"""
    return bool(service) and (BIN / ctl_du(service)).is_file()


def services_connus(cat):
    """Service -> its command: the four of always, and those of the other channels set up here."""
    connus = dict(SERVICES)
    for canal in canaux_declares(cat):
        service = service_du(canal)
        if service not in connus and en_place(service):
            connus[service] = ctl_du(service)
    return connus


def titre_du_service(service, cat):
    declares = canaux_declares(cat)
    return next((titre_du(canal, declares) for canal in declares if service_du(canal) == service), service)


def unite(nom):
    """What systemd says of a service, and the memory it holds."""
    actif = subprocess.run(["systemctl", "--user", "-q", "is-active", f"{nom}.service"]).returncode == 0
    r = subprocess.run(["systemctl", "--user", "is-enabled", f"{nom}.service"], capture_output=True, text=True)
    # "static": a unit with no [Install] section. systemd counts it as enabled (code 0), yet nothing
    # starts it at boot and it cannot be enabled: it is loaded on demand.
    demande = r.stdout.strip() == "static"
    return {"actif": actif, "auto": r.returncode == 0 and not demande, "demande": demande, "rss": rss_mo(pid_de(nom))}


def cle_passerelle():
    """The gateway's optional key (FORMAT.md): from the environment, else from the gateway's own file."""
    cle = os.environ.get("MOAWEE_CLE", "")
    if cle:
        return cle
    try:
        for ligne in (HOME / "pipeline" / "pipeline.env").read_text(encoding="utf-8").splitlines():
            if ligne.strip().startswith("MOAWEE_CLE="):
                return ligne.split("=", 1)[1].strip().strip("\"'")
    except (OSError, ValueError):
        pass
    return ""


def passerelle(methode, chemin, corps=None, delai=DELAI_ETATS):
    """One call to the gateway: (HTTP code, its JSON answer or None). Raises one of PANNES when it
    does not answer."""
    requete = urllib.request.Request(PASSERELLE + chemin, method=methode,
                                     data=None if corps is None else json.dumps(corps).encode())
    if corps is not None:
        requete.add_header("Content-Type", "application/json")
    cle = cle_passerelle()
    if cle:
        requete.add_header("Authorization", f"Bearer {cle}")
    try:
        with OUVREUR.open(requete, timeout=delai) as reponse:
            code, brut = reponse.status, reponse.read(MAX_REPONSE)
    except urllib.error.HTTPError as erreur:
        code, brut = erreur.code, erreur.read(MAX_REPONSE)
    try:
        return code, json.loads(brut)
    except ValueError:
        return code, None


def hors_delai(erreur):
    return isinstance(erreur, socket.timeout) or isinstance(getattr(erreur, "reason", None), socket.timeout)


def etats_lus(code, reponse):
    """{channel: {"locked", "warm"}} from an answer of GET /capabilities. None when the gateway
    does not give these states: an older one has no such route, or no such fields."""
    declares = reponse.get("channels") if code == 200 and isinstance(reponse, dict) else None
    if not isinstance(declares, dict) or not declares:
        return None
    if not all(isinstance(c, dict) and "locked" in c and "warm" in c for c in declares.values()):
        return None
    return {str(canal): {"locked": bool(c["locked"]), "warm": bool(c["warm"])} for canal, c in declares.items()}


VERROU_ETATS = threading.Lock()
ETATS = {"quand": None, "attente": 0, "statut": "absente", "canaux": {}, "bon": None}


def etats_passerelle():
    """The states the gateway keeps: (statut, {channel: {"locked", "warm"}}).
    statut is "ok", "ancienne" (a gateway from before these states) or "absente" (no answer).
    The gateway is asked at most once every few seconds, one call at a time and with a short
    delay: a slow or stopped gateway never holds /api/etat up for long."""
    with VERROU_ETATS:
        maintenant = time.monotonic()
        if ETATS["quand"] is not None and maintenant - ETATS["quand"] < ETATS["attente"]:
            return ETATS["statut"], ETATS["canaux"]
        attente = RETENUE
        try:
            code, reponse = passerelle("GET", "/capabilities")
        except PANNES as erreur:
            # A busy gateway may answer late: what it said a moment ago still holds.
            garder = hors_delai(erreur) and ETATS["bon"] is not None and maintenant - ETATS["bon"] < SURSIS
            statut, par_canal = ("ok", ETATS["canaux"]) if garder else ("absente", {})
        else:
            par_canal = etats_lus(code, reponse)
            if par_canal is None:
                statut, par_canal = "ancienne" if code in (200, 404) else "absente", {}
            else:
                statut, attente, ETATS["bon"] = "ok", FRAICHEUR, maintenant
        if statut != "ok":
            ETATS["bon"] = None
        ETATS.update(quand=time.monotonic(), attente=attente, statut=statut, canaux=par_canal)
        return statut, par_canal


def retenir(canal, corps, reponse):
    """After a change the gateway accepted: the channel's states, without asking it again."""
    with VERROU_ETATS:
        etat_du_canal = dict(ETATS["canaux"].get(canal, {"locked": False, "warm": False}), **corps)
        for champ in ("locked", "warm"):
            if isinstance(reponse, dict) and isinstance(reponse.get(champ), bool):
                etat_du_canal[champ] = reponse[champ]
        ETATS["canaux"] = dict(ETATS["canaux"], **{canal: etat_du_canal})


def modeles_du_canal(cat, canal):
    return {ident: fiche for ident, fiche in cat["models"].items() if canal in fiche.get("channels", ())}


def dossier(canal, fiche):
    """Where a model's files live on the machine (see the start scripts and systemd/)."""
    if canal == "tts":
        return HOME / "piper" / "voix" if fiche.get("engine") == "piper" else HOME / "kokoro" / "models"
    service = service_du(canal)  # ~/transcription/models, ~/plamo/models, ~/chat/models
    return HOME / service / "models" if service else None


def installe(canal, fiche):
    """Are the model's files on the machine? Piper has no file of its own: one per voice."""
    ou = dossier(canal, fiche)
    if ou is None:
        return False
    if fiche.get("files"):
        return all((ou / fichier).is_file() for fichier in fiche["files"])
    return any((ou / f"{voix['file']}.onnx").is_file() for voix in fiche.get("voices", {}).values() if voix.get("file"))


def voix_installee(canal, fiche, voix):
    fichier = fiche["voices"][voix].get("file")
    return (dossier(canal, fiche) / f"{fichier}.onnx").is_file() if fichier else installe(canal, fiche)


def canaux(services, voix, fichier_chat, cat, etats):
    """What the page shows for each channel: its service's state, its active model, its models,
    and whether the gateway holds it locked or keeps it warm."""
    resultat = {}
    declares = canaux_declares(cat)
    for canal in declares:
        service = service_du(canal)
        place = service in services and en_place(service)
        # A channel with no service here keeps the same fields, empty: its card has no control.
        base = services[service] if place else {"actif": False, "auto": False, "demande": False, "rss": None}
        # "choix": the machine has a command to change this channel's model (chatctl, voixctl).
        c = dict(base, service=service if place else None, nom=titre_du(canal, declares), en_place=place,
                 verrou=bool(etats.get(canal, {}).get("locked")), arme=bool(etats.get(canal, {}).get("warm")),
                 modele=None, modeles=[], choix=place and canal in ("tts", "llm"))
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
    if canal not in canaux_declares(cat):
        raise ValueError(f"unknown channel: {canal}")
    fiche = modeles_du_canal(cat, canal).get(ident)
    if fiche is None:
        raise ValueError(f"unknown model for {canal}: {ident}")
    if not en_place(service_du(canal)):
        raise ValueError(f"{canal} is not set up on this machine")
    ctl = str(BIN / ctl_du(service_du(canal)))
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


def verrouilles(cat):
    """The locked channels, as the gateway last said: {channel: its title}."""
    par_canal = etats_passerelle()[1]
    declares = canaux_declares(cat)
    return {canal: titre_du(canal, declares) for canal in declares if par_canal.get(canal, {}).get("locked")}


def verrou_du(service, cat):
    """Title of a locked channel this service serves, None when it serves none."""
    return next((titre for canal, titre in verrouilles(cat).items() if service_du(canal) == service), None)


def victime(service, cat):
    """Starting a unit stops the running ones it conflicts with (Conflicts= in systemd/).
    Title of a locked channel that would be stopped this way, None when there is none."""
    autres = {service_du(canal): titre for canal, titre in verrouilles(cat).items()}
    autres.pop(service, None)
    if not autres:
        return None
    r = subprocess.run(["systemctl", "--user", "show", "-p", "Conflicts", "-p", "ConflictedBy", "--value",
                        f"{service}.service"], capture_output=True, text=True)
    for unite_genee in r.stdout.split():
        autre = unite_genee[:-len(".service")] if unite_genee.endswith(".service") else None
        if autre in autres and subprocess.run(["systemctl", "--user", "-q", "is-active", unite_genee]).returncode == 0:
            return autres[autre]
    return None


def refus(service, action, cat):
    """The sentence that refuses an action on a service, None when nothing forbids it.
    A locked channel is not stopped, by its own button or by another service's start, and
    keeps its model. action: what the ctl command takes, or "choisir"."""
    verrou = verrou_du(service, cat)
    if verrou and action in ("off", "desactiver"):
        return f"{verrou} is locked: unlock it before stopping it."
    if verrou and action == "choisir":
        return f"{verrou} is locked: unlock it before changing its model."
    if action in ("on", "redemarrer", "activer"):
        if action == "activer" and unite(service)["demande"]:
            return (f"{titre_du_service(service, cat)} is loaded on demand: its service cannot be enabled "
                    "at boot. Use Start, or Keep warm.")
        autre = victime(service, cat)
        if autre:
            return f"Starting {titre_du_service(service, cat)} would stop {autre}, which is locked: unlock it first."
    return None


def lancer(ctl, *arguments):
    r = subprocess.run([str(BIN / ctl), *arguments], capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def regler(canal, donnees, cat):
    """{canal, verrou and/or arme}: the gateway decides, the panel relays. Returns (ok, sortie):
    a refusal is the gateway's own sentence, with its memory figures.
    Keep warm also sets the service's start at boot (ctl "demarrage oui|non", which neither starts
    nor stops it), where the service has one; a service loaded on demand relies on the gateway
    alone."""
    corps = {}
    for cle, champ in (("verrou", "locked"), ("arme", "warm")):
        if cle in donnees:
            if not isinstance(donnees[cle], bool):
                raise ValueError(f"{cle}: true or false expected")
            corps[champ] = donnees[cle]
    statut, par_canal = etats_passerelle()
    if statut != "ok":
        return False, SANS_ETATS[statut]
    titre, service = titre_du(canal, canaux_declares(cat)), service_du(canal)
    demarrage = None  # the service's start at boot follows "warm"
    if "warm" in corps and en_place(service):
        u = unite(service)
        if not u["demande"] and u["auto"] != corps["warm"]:
            demarrage = "oui" if corps["warm"] else "non"
    try:
        code, reponse = passerelle("PUT", "/channels/" + urllib.parse.quote(canal, safe=""), corps, DELAI_RELAIS)
    except PANNES as erreur:
        if hors_delai(erreur):
            return False, "The gateway did not answer in time: check the channel's state before trying again."
        return False, SANS_ETATS["absente"]
    if code != 200:
        erreur = reponse.get("error") if isinstance(reponse, dict) else None
        message = erreur.get("message") if isinstance(erreur, dict) else None
        return False, str(message or f"The gateway refused (HTTP {code}).")
    retenir(canal, corps, reponse)
    phrases = []
    if "locked" in corps:
        phrases.append(f"{titre} is locked: it will not be unloaded to make room." if corps["locked"]
                       else f"{titre} is unlocked.")
    if "warm" in corps:
        phrases.append(f"{titre} is kept warm." if corps["warm"] else f"{titre} is no longer kept warm.")
    avis = reponse.get("warnings") if isinstance(reponse, dict) else None
    phrases += [str(a) for a in avis] if isinstance(avis, list) else []
    ok = True
    if demarrage:
        ok, sortie = lancer(ctl_du(service), "demarrage", demarrage)
        if not ok:  # the gateway has taken the change; the service's start at boot has not followed
            phrases.append(sortie or f"{ctl_du(service)} demarrage {demarrage} failed")
    return ok, "\n".join(phrases)


def tout(action, cat):
    """{service: "tout", action}: every service at once. "Load all" leaves the chat, which is
    loaded on demand in place of the translation. A locked channel is left as it is."""
    sorties, laisses = [], []
    for service, ctl in services_connus(cat).items():
        if (service == "chat" and action == "on") or not (BIN / ctl).is_file():
            continue
        non = refus(service, action, cat)
        if non and action in ("off", "desactiver"):
            laisses.append(verrou_du(service, cat))
        elif non:
            sorties.append(non)
        else:
            sorties.append(lancer(ctl, action)[1])
    if laisses:
        sorties.append("Left loaded, locked: " + ", ".join(laisses))
    return {"ok": True, "sortie": " · ".join(s for s in sorties if s)}


def agir(donnees):
    """What POST /api/action does: {"ok", "sortie"}. ValueError, KeyError or TypeError when the
    request cannot be understood."""
    cat = catalogue()
    if donnees.get("service") == "tout":
        return tout(str(donnees["action"]), cat)
    if "canal" in donnees and ("verrou" in donnees or "arme" in donnees):
        canal = str(donnees["canal"])
        if canal not in canaux_declares(cat):
            raise ValueError(f"unknown channel: {canal}")
        ok, sortie = regler(canal, donnees, cat)
        return {"ok": ok, "sortie": sortie}
    if "canal" in donnees and "modele" in donnees:  # a channel's model, by its catalogue id
        cmd = commande_du_choix(donnees)
        service, action = service_du(str(donnees["canal"])), "choisir"
    else:
        if "canal" in donnees:  # {canal, action}: the channel's service
            canal = str(donnees["canal"])
            if canal not in canaux_declares(cat):
                raise ValueError(f"unknown channel: {canal}")
            service = service_du(canal)
            if not en_place(service):
                raise ValueError(f"{canal} is not set up on this machine")
        else:
            service = donnees["service"]
        ctl = services_connus(cat)[service]
        action = "choisir" if "choisir" in donnees else str(donnees["action"])
        cmd = [str(BIN / ctl), action] + ([str(donnees["choisir"])] if action == "choisir" else [])
    non = refus(service, action, cat)
    if non:
        return {"ok": False, "sortie": non}
    r = subprocess.run(cmd, capture_output=True, text=True)
    return {"ok": r.returncode == 0, "sortie": (r.stdout + r.stderr).strip()}


def etat():
    m = meminfo()
    cat = catalogue()
    statut, etats = etats_passerelle()
    services = {nom: unite(nom) for nom in services_connus(cat)}
    voix = lire_env(HOME / "voix" / "voix.env") or "jessica"
    modele = lire_env(HOME / "chat" / "chat.env")
    try:
        par_canal = canaux(services, voix, modele, cat, etats)
    except (AttributeError, KeyError, TypeError):  # a catalogue that does not have the expected shape
        cat = None
        par_canal = canaux(services, voix, modele, None, etats)
    # The first five keys are read by the desktop app (interface/): they keep their shape.
    # "etats": the gateway keeps the locked and warm states; "passerelle" says why when it does not.
    return {"services": services, "voix": voix, "modele": modele,
            "systeme": systeme(),
            "memoire": {"dispo": m["MemAvailable"] // 1024, "total": m["MemTotal"] // 1024,
                        "swap_util": (m["SwapTotal"] - m["SwapFree"]) // 1024, "swap_total": m["SwapTotal"] // 1024},
            "canaux": par_canal, "catalogue": cat is not None,
            "etats": statut == "ok", "passerelle": statut}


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
            reponse = agir(json.loads(self.rfile.read(longueur)))
        except (ValueError, KeyError, TypeError, AttributeError) as erreur:
            return self.envoyer(400, {"error": str(erreur)})
        self.envoyer(200, reponse)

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