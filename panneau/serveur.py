#!/usr/bin/env python3
"""MoaWee's administration page: the machine's stats, one card per channel, a model choice for each.

Chat, dictation and translation are in the MoaWee app (interface/), which only calls
GET /api/etat, POST /api/action, GET /health and /api/access here.

A password can protect the page (access.py): without one it is open to the local network. Once it is
set, everything under /api/ needs a session, except what it takes to open one:
  GET  /api/access           {"password": is one set?, "open": may this caller go on?}
  POST /api/access/login     {"password"} -> a session, in a cookie
  POST /api/access/logout
  POST /api/access/password  {"new", "current"}: sets it, or changes it and ends the other sessions
A program with no cookie of its own (no Origin header) is given the token in the answer, and shows it
as "Authorization: Bearer <token>".

The channels are the ones the catalogue declares, and those the gateway reports. Whether a channel
is locked or kept warm, and the connections to other programs' APIs, are the gateway's business
(docs/spec-v2.md): the panel reads them there and relays the changes.

No dependency: standard library only. Serves index.html (with machines.css and
machines.js in it), logo.svg and /api/*, on port 8890.
Over HTTPS if tls/panneau.crt and tls/panneau.key exist (see outils/certificats.py).

On Linux the panel drives the machine's services (systemd, the ctl commands) and listens on
0.0.0.0. Without systemd (Windows, Android) it shows the machine, the channels and the
connections. On Windows it listens on 127.0.0.1. MOAWEE_PANEL_HOST and MOAWEE_PANEL_PORT give another address and port.
"""
import http.client
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import access
import machines

HOME = Path.home()
MAISON = Path(os.environ.get("MOAWEE_HOME") or HOME)  # where the models and the two choices are, as for the gateway
ICI = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"
# Windows, Android: no services and no commands. The gateway starts the engines itself, and is asked
# for what the commands do elsewhere.
SANS_SYSTEMD = (os.environ.get("MOAWEE_LAUNCHER") or ("systemd" if shutil.which("systemctl") else "own")) != "systemd"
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
PORT = int(os.environ.get("MOAWEE_PANEL_PORT", "8890"))
MAX_BODY = 10_000

# The gateway, on this machine: it keeps the "locked" and "warm" states and decides what fits.
# Its address can be given in MOAWEE_PASSERELLE; MoaWee's own routes are under /moawee/v1.
PASSERELLE = (os.environ.get("MOAWEE_PASSERELLE") or "http://127.0.0.1:8884").rstrip("/") + "/moawee/v1"
DELAI_ETATS = 1      # seconds /api/etat may wait for the gateway
FRAICHEUR = 3        # seconds its answer is kept
RETENUE = 12         # seconds before asking again a gateway that did not answer, or is too old
SURSIS = 60          # seconds what it last said holds while it is too busy to answer in time
DELAI_BANC = 900     # a benchmark starts an engine several times
DELAI_RELAIS = 240   # locking a channel loads its model: the gateway may take that long
MAX_REPONSE = 200_000
SANS_ETATS = {"ancienne": "Needs a newer gateway: this one cannot lock a channel or keep it warm.",
              "absente": "The gateway is not answering: nothing was changed."}
OUVREUR = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
PANNES = (OSError, http.client.HTTPException)
TLS = HOME / "panneau" / "tls"
# Connections (docs/spec-v2.md): the gateway keeps them, reaches them and holds their keys.
DELAI_CONNEXIONS = 45  # listing, adding or testing one makes the gateway call the other program
SANS_CONNEXIONS = {"ancienne": "Needs a newer gateway: this one cannot use another program's models.",
                   "absente": "The gateway is not answering: its connections cannot be read or changed."}
GENRES = ("openai", "voicestudio", "wangp", "freevideo")   # the kinds of connection the page offers
MAX_CHAMP = {"nom": 60, "adresse": 300, "cle": 500}
SANS_SERVICE = {"actif": False, "auto": False, "demande": False, "rss": None}


def memoire_windows():
    """Total and available memory in kB, by /proc/meminfo's names. Windows gives no swap figure
    that means what Linux's does: left out."""
    import ctypes

    class Etat(ctypes.Structure):
        _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]

    etat_memoire = Etat()
    etat_memoire.dwLength = ctypes.sizeof(Etat)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(etat_memoire)):
        raise OSError("GlobalMemoryStatusEx failed")
    return {"MemTotal": etat_memoire.ullTotalPhys // 1024, "MemAvailable": etat_memoire.ullAvailPhys // 1024}


def meminfo():
    if WINDOWS:
        return memoire_windows()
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
    """Can this service be driven from here: by its command, or by the gateway where it starts the engines?"""
    if SANS_SYSTEMD:
        return moteur_tenu(service) is not None
    return bool(service) and (BIN / ctl_du(service)).is_file()


def moteur_tenu(service):
    """(channel, what the gateway says of it) for a service whose engine it starts itself, else None."""
    return next(((canal, etat) for canal, etat in etats_passerelle()[1].items()
                 if service and service_du(canal) == service and etat.get("managed")), None)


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
    if SANS_SYSTEMD:
        tenu = moteur_tenu(nom)
        if not tenu:
            return dict(SANS_SERVICE)
        return {"actif": tenu[1]["running"], "auto": tenu[1]["warm"], "demande": not tenu[1]["warm"], "rss": tenu[1]["memory"]}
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
    """{channel: {"locked", "warm", "model", "models", "name"}} from an answer of GET /capabilities.
    None when the gateway does not give the states: an older one has no such route, or no such
    fields. A gateway that serves no channel yet gives none, and is not an old one for that."""
    declares = reponse.get("channels") if code == 200 and isinstance(reponse, dict) else None
    if not isinstance(declares, dict):
        return None
    fiches = {str(canal): c for canal, c in declares.items() if isinstance(c, dict)}
    if declares and not any("locked" in c and "warm" in c for c in fiches.values()):
        return None
    return {canal: {"locked": bool(c.get("locked")), "warm": bool(c.get("warm")), "off": c.get("off") is True,
                    "model": c["model"] if isinstance(c.get("model"), str) else None,
                    "models": [m for m in c["models"] if isinstance(m, str)] if isinstance(c.get("models"), list) else [],
                    "name": c["name"] if isinstance(c.get("name"), str) and c["name"] else None,
                    "managed": c.get("managed") is True, "running": c.get("running") is True,
                    "load_s": c.get("load_s"), "measured": c["measured"] if isinstance(c.get("measured"), dict) else {},
                    "memory": c["memory_used_mb"] if isinstance(c.get("memory_used_mb"), int) else None}
            for canal, c in fiches.items()}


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
        for champ in ("locked", "warm", "running"):  # locking a channel or keeping it warm loads it
            if isinstance(reponse, dict) and isinstance(reponse.get(champ), bool):
                etat_du_canal[champ] = reponse[champ]
        if isinstance(reponse, dict) and isinstance(reponse.get("model"), str):
            etat_du_canal["model"] = reponse["model"]
        ETATS["canaux"] = dict(ETATS["canaux"], **{canal: etat_du_canal})


# ---------------------------------------------------------------- connections to other programs

def parmi(fiche, *noms):
    """The first of these fields the gateway gave a value to, None when it gave none."""
    return next((fiche[nom] for nom in noms if fiche.get(nom) is not None), None)


def refus_lu(reponse):
    """(message, code) of a refusal, in the gateway's own words; (None, None) when it gave none."""
    erreur = reponse.get("error") if isinstance(reponse, dict) else None
    if isinstance(erreur, dict):
        message, code = erreur.get("message"), erreur.get("code")
        return (str(message) if message else None), (str(code) if code else None)
    return (erreur if isinstance(erreur, str) and erreur else None), None


def noms_de(valeur):
    return [str(v) for v in valeur if isinstance(v, str)] if isinstance(valeur, list) else []


def sans_prefixe(ident, nom):
    return nom[len(ident) + 1:] if nom.startswith(ident + "/") else nom


def reglages_lus(ident, fiche):
    """The per-model settings of a connection, as the gateway keeps them: {model: {"channels": [...]
    and/or "hidden": True}}, each model by its name inside the connection."""
    reglages = {}
    if isinstance(fiche.get("models"), dict):
        for nom, r in fiche["models"].items():
            if isinstance(r, dict):
                garde = {}
                if isinstance(r.get("channels"), list):
                    garde["channels"] = noms_de(r["channels"])
                if r.get("hidden"):
                    garde["hidden"] = True
                if garde:
                    reglages[sans_prefixe(ident, str(nom))] = garde
    return reglages


def modeles_lus(ident, fiche, reglages):
    """The models of a connection, for the page: those the program lists ("found"), then those
    only the settings know. Each {"id": "<connection>/<model>", "nom", "canaux", "cache"}."""
    trouves = parmi(fiche, "found", "available")
    if trouves is None and isinstance(fiche.get("models"), list):
        trouves = fiche["models"]
    modeles = {}
    for m in trouves if isinstance(trouves, list) else []:
        if isinstance(m, str):
            m = {"model": m}
        if not isinstance(m, dict):
            continue
        nom = parmi(m, "model", "id", "name")
        if not isinstance(nom, str) or not nom:
            continue
        nom = sans_prefixe(ident, nom)
        regle = reglages.get(nom, {})
        # A hidden model serves no channel: the one it would serve is what was set for it, if anything.
        canaux_du_modele = noms_de(m.get("channels")) or regle.get("channels", [])
        modeles[nom] = {"id": f"{ident}/{nom}", "nom": nom, "canaux": canaux_du_modele,
                        "cache": bool(m.get("hidden") or regle.get("hidden"))}
    for nom, regle in reglages.items():
        modeles.setdefault(nom, {"id": f"{ident}/{nom}", "nom": nom, "canaux": regle.get("channels", []),
                                 "cache": bool(regle.get("hidden"))})
    return list(modeles.values())


def connexion_lue(fiche):
    """A connection as the gateway gives it -> (as the page reads it, its per-model settings).
    The key never comes along: only whether one is stored. None when it has no id."""
    if not isinstance(fiche, dict) or not isinstance(fiche.get("id"), str) or not fiche["id"]:
        return None
    ident = fiche["id"]
    reglages = reglages_lus(ident, fiche)
    message, code = refus_lu(fiche)
    # "repond": True, False with the reason, or None while the gateway has not reached it yet.
    repond = parmi(fiche, "ok", "reachable", "answers")
    repond = True if repond is True else False if message else None
    ms = parmi(fiche, "time_ms", "ms", "latency_ms")
    return {"id": ident, "nom": str(fiche.get("name") or ident), "genre": str(fiche.get("kind") or "openai"),
            "adresse": str(fiche.get("address") or ""), "canaux": noms_de(fiche.get("channels")),
            "distante": bool(fiche.get("remote")), "cle": bool(parmi(fiche, "has_key", "key_set", "key")),
            "repond": repond, "ms": round(ms) if isinstance(ms, (int, float)) and not isinstance(ms, bool) else None,
            "erreur": None if repond else message, "code": None if repond else code,
            "modeles": modeles_lus(ident, fiche, reglages)}, reglages


VERROU_CONNEXIONS = threading.Lock()
CONNEXIONS = {"quand": None, "attente": 0, "reponse": None, "reglages": {}, "tour": 0}


def temperature(zones):
    """Degrees of the processor: the warmest of its zones, else the first zone that says something possible.
    A phone has dozens, of its battery or its modem, and some that answer -274."""
    lues = []
    for zone in sorted(zones.glob("thermal_zone*"), key=lambda z: (len(z.name), z.name)):
        try:
            degres = int((zone / "temp").read_text().strip()) // 1000
            genre = (zone / "type").read_text().strip().lower() if (zone / "type").exists() else ""
        except (OSError, ValueError):
            continue
        if 0 < degres < 130:
            lues.append((degres, "cpu" in genre))
    return max((d for d, cpu in lues if cpu), default=lues[0][0] if lues else None)


def oublier():
    """After a change: the next reading asks the gateway again, for the connections and the channels."""
    CONNEXIONS.update(quand=None, tour=CONNEXIONS["tour"] + 1)
    with VERROU_ETATS:
        ETATS["quand"] = None


def retenir_connexion(ident, lue):
    """After a change of a connection the gateway accepted: what it answered replaces what was known
    of it (None: the connection is gone), so that /api/etat never shows the channels as they were
    before. When the answer could not be read, the gateway is asked for the list again."""
    oublier()
    reponse = CONNEXIONS["reponse"]
    if not reponse or reponse["statut"] != "ok":
        return
    if lue is False:
        connexions(fraiches=True)
        return
    liste, reglages = list(reponse["connexions"]), dict(CONNEXIONS["reglages"])
    place = next((i for i, c in enumerate(liste) if c["id"] == ident), None)
    if place is not None:
        del liste[place]
    reglages.pop(ident, None)
    if lue:
        liste.insert(len(liste) if place is None else place, lue[0])
        reglages[ident] = lue[1]
    CONNEXIONS.update(reponse=dict(reponse, connexions=liste), reglages=reglages)


def connexions(fraiches=False):
    """What GET /api/connexions answers: {"statut", "message", "connexions": [...]}.
    statut is "ok", "ancienne" (a gateway from before the connections), "absente" (no answer) or
    "refus" (it answered something else: its own words are in "message").
    The gateway reaches each program to answer, which can take seconds: one call at a time, and
    its answer is kept for a moment. /api/etat never waits for it: it reads what was last said."""
    with VERROU_CONNEXIONS:
        maintenant = time.monotonic()
        if (not fraiches and CONNEXIONS["quand"] is not None
                and maintenant - CONNEXIONS["quand"] < CONNEXIONS["attente"]):
            return CONNEXIONS["reponse"]
        liste, reglages, attente, tour = [], {}, RETENUE, CONNEXIONS["tour"]
        try:
            code, reponse = passerelle("GET", "/connections", delai=DELAI_CONNEXIONS)
        except PANNES:
            statut, message = "absente", SANS_CONNEXIONS["absente"]
        else:
            fiches = reponse.get("connections") if isinstance(reponse, dict) else reponse
            if code == 200 and isinstance(fiches, list):
                statut, message, attente = "ok", "", FRAICHEUR
                for fiche in fiches:
                    lue = connexion_lue(fiche)
                    if lue:
                        liste.append(lue[0])
                        reglages[lue[0]["id"]] = lue[1]
            elif code in (404, 405, 501):  # no such route
                statut, message = "ancienne", SANS_CONNEXIONS["ancienne"]
            else:
                statut, message = "refus", refus_lu(reponse)[0] or f"The gateway answered HTTP {code}."
        lue = {"statut": statut, "message": message, "connexions": liste}
        if tour == CONNEXIONS["tour"]:
            CONNEXIONS.update(quand=time.monotonic(), attente=attente, reglages=reglages, reponse=lue)
        return lue  # read while a change was made: given once, not kept


def connexions_connues():
    """The connections as last read, without asking the gateway: [] when it never answered."""
    reponse = CONNEXIONS["reponse"]
    return reponse["connexions"] if reponse and reponse["statut"] == "ok" else []


def relayer(methode, chemin, corps=None, delai=DELAI_CONNEXIONS):
    """One change sent to the gateway: (answer, None) when it accepted, else (None, the refusal as
    the page gets it: {"ok": False, "sortie", "code"}), in the gateway's own words."""
    try:
        code, reponse = passerelle(methode, chemin, corps, delai)
    except PANNES as erreur:
        if hors_delai(erreur):
            return None, {"ok": False, "sortie": "The gateway did not answer in time: look at the result "
                                                 "before trying again."}
        return None, {"ok": False, "sortie": SANS_ETATS["absente"]}
    if 200 <= code < 300:
        return (reponse if isinstance(reponse, dict) else {}), None
    message, raison = refus_lu(reponse)
    # "No such route" from a gateway that has no connections at all: said as what it means.
    sans_route = code in (404, 405, 501) and chemin.startswith("/connections")
    if sans_route and connexions(fraiches=True)["statut"] == "ancienne":
        return None, {"ok": False, "sortie": SANS_CONNEXIONS["ancienne"]}
    return None, {"ok": False, "sortie": message or f"The gateway refused (HTTP {code}).", "code": raison}


def champ_texte(donnees, champ, oblige=True):
    """A text field of a request, trimmed. ValueError when it is missing, empty or too long."""
    valeur = donnees.get(champ)
    if valeur is None and not oblige:
        return None
    if not isinstance(valeur, str) or (oblige and not valeur.strip()):
        raise ValueError(f"{champ}: text expected")
    if len(valeur) > MAX_CHAMP[champ]:
        raise ValueError(f"{champ}: too long")
    return valeur.strip()


def canaux_voulus(donnees):
    voulus = donnees.get("canaux")
    if not isinstance(voulus, list) or not all(isinstance(c, str) and c for c in voulus):
        raise ValueError("canaux: a list of channels expected")
    return list(dict.fromkeys(voulus))


def identifiant(nom, pris):
    """The short name of a new connection, which prefixes its models: "LM Studio" -> "lmstudio"."""
    base = re.sub(r"[^a-z0-9]+", "", nom.lower())[:24] or "connection"
    ident, suite = base, 2
    while ident in pris:
        ident, suite = f"{base}{suite}", suite + 1
    return ident


def pluriel(nombre, mot):
    return f"{nombre} {mot}" if nombre == 1 else f"{nombre} {mot}s"


def phrase_connexion(affiche, lue, fait):
    """What became of a connection just added or saved, with what the gateway found there."""
    if not lue:
        return f"{affiche} is {fait}."
    if lue["repond"] is False:
        return f"{affiche} is {fait}, but it does not answer: {lue['erreur'] or 'no reason given'}"
    return f"{affiche} is {fait}: {pluriel(len(lue['modeles']), 'model')} found."


def connexion_rendue(reponse):
    """The connection the gateway answers a change with: at the top level, or under "connection"."""
    return connexion_lue(reponse["connection"] if isinstance(reponse.get("connection"), dict) else reponse)


def ajouter_connexion(donnees):
    """POST /api/connexions {nom, genre, adresse, canaux[, cle][, distante]} -> {"ok", "sortie"[, "code"]}."""
    nom, adresse = champ_texte(donnees, "nom"), champ_texte(donnees, "adresse")
    cle = champ_texte(donnees, "cle", oblige=False)
    genre = donnees.get("genre", "openai")
    if genre not in GENRES:
        raise ValueError(f"genre: one of {', '.join(GENRES)} expected")
    etat_connexions = connexions()
    if etat_connexions["statut"] in SANS_CONNEXIONS:
        return {"ok": False, "sortie": etat_connexions["message"]}
    corps = {"id": identifiant(nom, {c["id"] for c in etat_connexions["connexions"]}), "name": nom,
             "kind": genre, "address": adresse, "channels": canaux_voulus(donnees)}
    if cle:
        corps["key"] = cle
    if donnees.get("distante") is True:
        corps["remote"] = True
    reponse, non = relayer("POST", "/connections", corps)
    if non:
        return non
    lue = connexion_rendue(reponse)
    retenir_connexion(lue[0]["id"] if lue else corps["id"], lue or False)
    muette = bool(lue) and lue[0]["repond"] is False  # kept all the same: its program may only be stopped
    return {"ok": True, "sortie": phrase_connexion(nom, lue and lue[0], "added" if muette else "connected")}


def modifier_connexion(ident, donnees):
    """PUT /api/connexions/<id> with any of {nom, adresse, canaux, cle, distante, modeles}.
    "cle": "" forgets the stored key; without "cle" it is kept. "modeles" holds only the models to
    change: {model: {"canaux": [...]} and/or {"cache": true|false}}, or null to forget what was set.
    The gateway is sent the whole connection, so that it need not guess what is kept."""
    nom, adresse = champ_texte(donnees, "nom", oblige=False), champ_texte(donnees, "adresse", oblige=False)
    cle = donnees.get("cle")
    if cle is not None and (not isinstance(cle, str) or len(cle) > MAX_CHAMP["cle"]):
        raise ValueError("cle: text expected")
    voulus = canaux_voulus(donnees) if "canaux" in donnees else None
    changes = donnees.get("modeles", {})
    if not isinstance(changes, dict) or not all(isinstance(m, str) and (r is None or isinstance(r, dict))
                                                for m, r in changes.items()):
        raise ValueError("modeles: {model: {canaux, cache}} expected")
    etat_connexions = connexions()
    if etat_connexions["statut"] in SANS_CONNEXIONS:
        return {"ok": False, "sortie": etat_connexions["message"]}
    actuelle = next((c for c in etat_connexions["connexions"] if c["id"] == ident), None)
    corps, reglages = {}, {}
    if actuelle:
        reglages = {m: dict(r) for m, r in CONNEXIONS["reglages"].get(ident, {}).items()}
        corps = {"name": actuelle["nom"], "kind": actuelle["genre"], "address": actuelle["adresse"],
                 "channels": actuelle["canaux"], "remote": actuelle["distante"]}
    for champ, valeur in (("name", nom), ("address", adresse), ("channels", voulus), ("key", cle)):
        if valeur is not None:
            corps[champ] = valeur
    if isinstance(donnees.get("distante"), bool):
        corps["remote"] = donnees["distante"]
    phrases = []
    declares = titres_connus()
    for modele, change in changes.items():
        regle = dict(reglages.get(modele, {}))
        if change is None:
            regle = {}
            phrases.append(f"{modele} is back where the gateway puts it.")
        if change and "canaux" in change:
            regle["channels"] = canaux_voulus(change)
            ou = ", ".join(declares.get(c, c) for c in regle["channels"]) or "no channel"
            phrases.append(f"{modele} now serves {ou}.")
        if change and "cache" in change:
            if not isinstance(change["cache"], bool):
                raise ValueError("cache: true or false expected")
            regle.pop("hidden", None)
            if change["cache"]:
                regle["hidden"] = True
            phrases.append(f"{modele} is hidden: no channel offers it." if change["cache"]
                           else f"{modele} is shown again.")
        if regle:
            reglages[modele] = regle
        else:
            reglages.pop(modele, None)
    if actuelle or changes:
        corps["models"] = reglages
    reponse, non = relayer("PUT", "/connections/" + urllib.parse.quote(ident, safe=""), corps)
    if non:
        return non
    lue = connexion_rendue(reponse)
    retenir_connexion(ident, lue or False)
    affiche = corps.get("name") or ident
    if not phrases:
        phrases.append(phrase_connexion(affiche, lue and lue[0], "saved"))
    return {"ok": True, "sortie": "\n".join(phrases)}


def retirer_connexion(ident):
    """DELETE /api/connexions/<id> -> {"ok", "sortie"}."""
    affiche = next((c["nom"] for c in connexions_connues() if c["id"] == ident), ident)
    reponse, non = relayer("DELETE", "/connections/" + urllib.parse.quote(ident, safe=""))
    if non:
        return non
    retenir_connexion(ident, None)
    return {"ok": True, "sortie": f"{affiche} is removed: its models have left the channels."}


def essayer_connexion(ident):
    """POST /api/connexions/<id>/test -> {"ok", "sortie", "ms", "modeles"}: what the gateway found
    when it reached the program just now, or why it could not, in its own words."""
    affiche = next((c["nom"] for c in connexions_connues() if c["id"] == ident), ident)
    reponse, non = relayer("POST", "/connections/" + urllib.parse.quote(ident, safe="") + "/test", {})
    if non:
        return non
    message, code = refus_lu(reponse)
    if reponse.get("ok") is False or (message and reponse.get("ok") is not True):
        return {"ok": False, "sortie": message or f"{affiche} does not answer.", "code": code}
    ms = parmi(reponse, "time_ms", "ms", "latency_ms")
    ms = round(ms) if isinstance(ms, (int, float)) and not isinstance(ms, bool) else None
    modeles = [m["nom"] for m in modeles_lus(ident, reponse, {})]
    oublier()  # what the program lists may have changed since the list was read
    return {"ok": True, "ms": ms, "modeles": modeles,
            "sortie": f"{affiche} answered" + ("" if ms is None else " in under 1 ms" if ms < 1 else f" in {ms} ms")
                      + f": {pluriel(len(modeles), 'model')} found."}


def titres_connus():
    """{channel: its title}, for the channels of the catalogue and those the gateway reports."""
    declares = canaux_declares(catalogue())
    titres = {canal: titre_du(canal, declares) for canal in declares}
    for canal, e in ETATS["canaux"].items():
        titres.setdefault(canal, e.get("name") or TITRES.get(canal, canal))
    return titres


def fiche_reliee(ident, titres):
    """A model another program serves, for the page: "lmstudio/gemma-4-e4b" -> its name there and
    the connection, or the machine of the network, it comes through."""
    connexion, _, nom = ident.partition("/")
    return {"id": ident, "nom": nom, "connexion": connexion, "machine": connexion in MACHINES.names,
            "titre": titres.get(connexion) or MACHINES.names.get(connexion, connexion)}


def est_relie(ident, cat):
    """Is this model id one another program serves? They are named <connection>/<model>, and are
    not in the catalogue."""
    return (isinstance(ident, str) and "/" in ident.strip("/")
            and not (cat and ident in cat.get("models", {})))


def modeles_relies(canal, cat, etats):
    """(the connected model the gateway holds as this channel's active one or None, the connected
    models that serve the channel). From what the gateway says of the channel, and of its
    connections when the page has asked for them."""
    liste = connexions_connues()
    titres = {c["id"]: c["nom"] for c in liste}
    du_canal = etats.get(canal, {})
    idents = [m for m in du_canal.get("models", []) if est_relie(m, cat)]
    idents += [m["id"] for c in liste for m in c["modeles"] if canal in m["canaux"] and not m["cache"]]
    actif = du_canal.get("model") if est_relie(du_canal.get("model"), cat) else None
    if actif:
        idents.append(actif)
    fiches = [fiche_reliee(ident, titres) for ident in dict.fromkeys(idents)]
    return (fiche_reliee(actif, titres) if actif else None), fiches


def modeles_du_canal(cat, canal):
    return {ident: fiche for ident, fiche in cat["models"].items() if canal in fiche.get("channels", ())}


def dossier(canal, fiche):
    """Where a model's files live on the machine (see the start scripts and systemd/)."""
    if canal == "tts":
        return MAISON / "piper" / "voix" if fiche.get("engine") == "piper" else MAISON / "kokoro" / "models"
    service = service_du(canal)  # ~/transcription/models, ~/plamo/models, ~/chat/models
    return MAISON / service / "models" if service else None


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
    # After the catalogue's channels, those only the gateway reports: a connection may bring one.
    for canal in list(declares) + [c for c in etats if c not in declares]:
        service = service_du(canal)
        place = canal in declares and service in services and en_place(service)
        # A channel with no service here keeps the same fields, empty: its card has no control.
        base = services[service] if place else SANS_SERVICE
        # "choix": the machine has a command to change this channel's model (chatctl, voixctl).
        # "connecte": the model of another program the gateway uses for this channel, None when
        # the channel is served by the machine's own; "connectes": those that can serve it.
        connecte, connectes = modeles_relies(canal, cat, etats)
        nom = titre_du(canal, declares) if canal in declares else etats[canal].get("name") or TITRES.get(canal, canal)
        c = dict(base, service=service if place else None, nom=nom, en_place=place,
                 verrou=bool(etats.get(canal, {}).get("locked")), arme=bool(etats.get(canal, {}).get("warm")),
                 ferme=bool(etats.get(canal, {}).get("off")),
                 modele=None, modeles=[], choix=place and canal in ("tts", "llm"),
                 connecte=connecte, connectes=connectes)
        # What this machine takes: seconds to load the model, and what its benchmark found.
        tenu = etats.get(canal, {})
        if tenu.get("managed") and (tenu.get("load_s") or tenu["measured"]):
            c["mesure"] = dict(tenu["measured"], load_s=tenu.get("load_s"))
        c["mesurable"] = bool(tenu.get("managed"))
        resultat[canal] = c
        if not cat or canal not in declares:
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
        fichier = {"llm": fichier_chat, "stt": lire_env(MAISON / "transcription" / "modele.env")}.get(canal)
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


def modele_propre(canal, cat):
    """(model, voice) the machine's own service of this channel is set to, as canaux() says."""
    if canal == "tts":
        voix = lire_env(MAISON / "voix" / "voix.env") or "jessica"
        return next((i for i, f in modeles_du_canal(cat, canal).items() if voix in f.get("voices", {})), None), voix
    fiches = modeles_du_canal(cat, canal)
    fichier = {"llm": lire_env(MAISON / "chat" / "chat.env"),
               "stt": lire_env(MAISON / "transcription" / "modele.env")}.get(canal)
    if fichier:
        return next((i for i, f in fiches.items() if fichier in f.get("files", ())), None), None
    defaut = cat.get("channels", {}).get(canal, {}).get("default")
    return (defaut if defaut in fiches else None), None


def modele_passerelle(canal, ident, titre):
    """PUT /channels/<channel> {"model"}: the gateway makes a connected model the channel's active
    one, or with None goes back to the machine's own. Returns (ok, the sentence to show)."""
    reponse, non = relayer("PUT", "/channels/" + urllib.parse.quote(canal, safe=""), {"model": ident}, DELAI_RELAIS)
    if non:
        return False, non["sortie"]
    oublier()
    avis = reponse.get("warnings")
    phrases = [str(a) for a in avis] if isinstance(avis, list) else []
    if ident is None:
        return True, "\n".join([f"{titre} no longer uses a connected model."] + phrases)
    fiche = fiche_reliee(ident, {c["id"]: c["nom"] for c in connexions_connues()})
    return True, "\n".join([f"{titre} now uses {fiche['nom']}, served by {fiche['titre']}."] + phrases)


def choix_relie(donnees, cat):
    """{canal, modele} where the gateway has a say: a connected model ("<connection>/<model>")
    becomes the channel's active one, null leaves it, and one of the machine's own takes the
    channel back from a connected one. Returns (the answer when all is done or refused, else None;
    a sentence to put before what the machine's own command says)."""
    canal, ident = str(donnees["canal"]), donnees["modele"]
    ident = None if ident is None else str(ident)
    statut, par_canal = etats_passerelle()
    tenu = est_relie(par_canal.get(canal, {}).get("model"), cat)  # a connected model holds the channel
    vers_relie = ident is None or est_relie(ident, cat)
    if not vers_relie and not tenu:
        return None, ""  # as always: the machine's own command
    declares = canaux_declares(cat)
    if canal not in declares and canal not in par_canal:
        raise ValueError(f"unknown channel: {canal}")
    titre = titre_du(canal, declares) if canal in declares else par_canal[canal].get("name") or canal
    if statut != "ok":
        return {"ok": False, "sortie": SANS_ETATS["absente"] if statut == "absente" else SANS_CONNEXIONS["ancienne"]}, ""
    if par_canal.get(canal, {}).get("locked"):
        return {"ok": False, "sortie": f"{titre} is locked: unlock it before changing its model."}, ""
    if vers_relie:
        ok, sortie = modele_passerelle(canal, ident, titre)
        return {"ok": ok, "sortie": sortie}, ""
    # Back to the machine's own. Its command runs only when the machine is set to another model,
    # and a choice the machine cannot make is refused before anything changes.
    if cat is None or ident not in modeles_du_canal(cat, canal):
        raise ValueError(f"unknown model for {canal}: {ident}")
    if not en_place(service_du(canal)):
        raise ValueError(f"{canal} is not set up on this machine")
    actuel, voix = modele_propre(canal, cat)
    deja = actuel == ident and donnees.get("voix") in (None, voix)
    if not deja:
        commande_du_choix(donnees)
    ok, sortie = modele_passerelle(canal, None, titre)
    if not ok:
        return {"ok": False, "sortie": sortie}, ""
    retour = f"{titre} is back on {modeles_du_canal(cat, canal)[ident].get('name', ident)}, on this machine."
    return ({"ok": True, "sortie": retour}, "") if deja else (None, retour)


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
    if not autres or SANS_SYSTEMD:  # the gateway refuses by itself, in its own words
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
    """Runs a service's command, or asks the gateway for the same. Returns (ok, what it says)."""
    if SANS_SYSTEMD:
        return demander_moteur(next(s for s in {*SERVICES, Path(ctl).name[:-3]} if ctl_du(s) == Path(ctl).name), *arguments)
    r = subprocess.run([str(BIN / ctl), *arguments], capture_output=True, text=True)
    return r.returncode == 0, (r.stdout + r.stderr).strip()


def demander_moteur(service, action, choix=None):
    """What a command does, asked of the gateway that starts the engines itself."""
    tenu, cat = moteur_tenu(service), catalogue()
    if not tenu:
        return False, "this machine has no service to drive"
    canal = tenu[0]
    titre = titre_du(canal, canaux_declares(cat))
    corps, dit = {"on": ({"loaded": True}, "is ready"), "off": ({"loaded": False}, "is stopped"),
                  "redemarrer": ({"restart": True}, "is ready"), "choisir": ({}, "is set to")}.get(action, (None, ""))
    if corps is None:
        raise ValueError(f"unknown action here: {action}")
    if action == "choisir":
        fiches = modeles_du_canal(cat, canal) if cat else {}
        ident = choix if choix in fiches else next((i for i, f in fiches.items() if choix in f.get("voices", {})), None)
        if not ident:
            raise ValueError(f"unknown model for {canal}: {choix}")
        corps = {"model": ident, **({"voice": choix} if choix != ident and choix in fiches[ident].get("voices", {}) else {})}
        dit += " " + (majuscule(choix) if "voice" in corps else fiches[ident].get("name", ident))
    reponse, non = relayer("PUT", "/channels/" + urllib.parse.quote(canal, safe=""), corps, DELAI_RELAIS)
    if non:
        return False, non["sortie"]
    oublier()
    return True, f"{titre} {dit}."


def majuscule(mot):
    return mot[:1].upper() + mot[1:]


def regler(canal, donnees, cat):
    """{canal, verrou, arme and/or ferme}: the gateway decides, the panel relays. Returns (ok, sortie):
    a refusal is the gateway's own sentence, with its memory figures.
    Keep warm also sets the service's start at boot (ctl "demarrage oui|non", which neither starts
    nor stops it), where the service has one; a service loaded on demand relies on the gateway
    alone."""
    corps = {}
    for cle, champ in (("verrou", "locked"), ("arme", "warm"), ("ferme", "off")):
        if cle in donnees:
            if not isinstance(donnees[cle], bool):
                raise ValueError(f"{cle}: true or false expected")
            corps[champ] = donnees[cle]
    statut, par_canal = etats_passerelle()
    if statut != "ok":
        return False, SANS_ETATS[statut]
    titre, service = titre_du(canal, canaux_declares(cat)), service_du(canal)
    demarrage = None  # the service's start at boot follows "warm"
    if "warm" in corps and not SANS_SYSTEMD and en_place(service):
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
    if "off" in corps:
        phrases.append(f"{titre} is closed: its requests are refused, and it holds no memory." if corps["off"]
                       else f"{titre} is open again.")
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
        if (service == "chat" and action == "on") or not en_place(service):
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
    if "canal" in donnees and ("verrou" in donnees or "arme" in donnees or "ferme" in donnees):
        canal = str(donnees["canal"])
        if canal not in canaux_declares(cat):
            raise ValueError(f"unknown channel: {canal}")
        ok, sortie = regler(canal, donnees, cat)
        return {"ok": ok, "sortie": sortie}
    if "canal" in donnees and donnees.get("mesurer") is True:
        return mesurer(str(donnees["canal"]), cat)
    avant = ""
    if "canal" in donnees and "modele" in donnees:  # a channel's model: a catalogue id, or a connected model
        fini, avant = choix_relie(donnees, cat)
        if fini:
            return fini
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
        if not en_place(service):
            raise ValueError("this machine has no service to drive")
        ctl = services_connus(cat)[service]
        action = "choisir" if "choisir" in donnees else str(donnees["action"])
        cmd = [str(BIN / ctl), action] + ([str(donnees["choisir"])] if action == "choisir" else [])
    non = refus(service, action, cat)
    if non:
        return {"ok": False, "sortie": "\n".join(s for s in (avant, non) if s)}
    ok, sortie = lancer(*cmd)
    return {"ok": ok, "sortie": "\n".join(s for s in (avant, sortie) if s)}


def mesurer(canal, cat):
    """{canal, mesurer: true}: the gateway measures the model this channel's own engine is set to."""
    tenu = etats_passerelle()[1].get(canal, {})
    modele = modele_propre(canal, cat)[0] if cat and canal in canaux_declares(cat) else None
    if not (tenu.get("managed") and modele):
        raise ValueError(f"nothing to measure on {canal}")
    reponse, non = relayer("POST", "/benchmarks", {"model": modele}, DELAI_BANC)
    if non:
        return non
    oublier()
    m, nom = reponse.get("measured", {}), modeles_du_canal(cat, canal)[modele].get("name", modele)
    fils = m.get("threads", {})
    vitesse = (f"writes {m['write_tps']:g} and reads {m['read_tps']:g} tokens a second, best with {fils.get('write')} and "
               f"{fils.get('read')} threads" if "write_tps" in m else
               f"{m.get('realtime_factor', 0):g} times faster than real time, best with {fils.get('read')} threads")
    suite = ("These settings are used from now on." if reponse.get("applied") else
             "This machine has settings of its own for it, which go first: change them there.")
    return {"ok": True, "sortie": f"{nom}: {vitesse}. {suite}"}


def etat():
    m = meminfo()
    cat = catalogue()
    statut, etats = etats_passerelle()
    services = {nom: unite(nom) for nom in services_connus(cat)}
    voix = lire_env(MAISON / "voix" / "voix.env") or "jessica"
    modele = lire_env(MAISON / "chat" / "chat.env")
    try:
        par_canal = canaux(services, voix, modele, cat, etats)
    except (AttributeError, KeyError, TypeError):  # a catalogue that does not have the expected shape
        cat = None
        par_canal = canaux(services, voix, modele, None, etats)
    memoire = {"dispo": m["MemAvailable"] // 1024, "total": m["MemTotal"] // 1024}
    if "SwapTotal" in m:  # a figure the machine does not give is left out, not shown as zero
        memoire.update(swap_util=(m["SwapTotal"] - m["SwapFree"]) // 1024, swap_total=m["SwapTotal"] // 1024)
    # The first five keys are read by the desktop app (interface/): they keep their shape.
    # "etats": the gateway keeps the locked and warm states; "passerelle" says why when it does not.
    return {"services": services, "voix": voix, "modele": modele,
            "systeme": systeme(),
            "memoire": memoire,
            "canaux": par_canal, "catalogue": cat is not None,
            "etats": statut == "ok", "passerelle": statut}


def systeme():
    """Temperature, load and uptime, with the number of cores. What the machine does not give is left
    out, and the page then shows the cores instead: Windows has no temperature or load without
    another program, Android keeps its load and /proc/uptime to itself."""
    if WINDOWS:
        import ctypes
        ctypes.windll.kernel32.GetTickCount64.restype = ctypes.c_ulonglong
        return {"uptime": int(ctypes.windll.kernel32.GetTickCount64() // 1000), "coeurs": os.cpu_count()}
    systeme = {"temp": None, "coeurs": os.cpu_count()}
    systeme["temp"] = temperature(Path("/sys/class/thermal"))
    try:
        systeme["charge"] = list(os.getloadavg())
    except (AttributeError, OSError):
        pass
    systeme["uptime"] = int(time.clock_gettime(time.CLOCK_BOOTTIME))  # what /proc/uptime says
    return systeme


ACCES = access.Access()


def titre_du_modele(ident):
    return ((catalogue() or {}).get("models", {}).get(ident) or {}).get("name", ident)


MACHINES = machines.Machines(passerelle, relayer, PANNES, ACCES.protected, titre_du_modele)
COOKIE = "moawee_panel"


def page():
    """index.html, with machines.css and machines.js put in: the two files it shares with the app (interface/).
    One answer, so a browser never holds the page of one version with the script of another."""
    texte = (ICI / "index.html").read_text(encoding="utf-8")
    for lien, avant, fichier, apres in (('<link rel="stylesheet" href="machines.css">', "<style>\n", "machines.css", "</style>"),
                                        ('<script src="machines.js"></script>', "<script>\n", "machines.js", "</script>")):
        texte = texte.replace(lien, avant + (ICI / fichier).read_text(encoding="utf-8") + apres, 1)
    return texte.encode()


class Handler(BaseHTTPRequestHandler):
    def envoyer(self, code, corps, mime="application/json", cache=None, entetes=()):
        if not isinstance(corps, bytes):
            corps = json.dumps(corps).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(corps)))
        if cache:
            self.send_header("Cache-Control", cache)
        for nom, valeur in entetes:
            self.send_header(nom, valeur)
        self.end_headers()
        self.wfile.write(corps)

    # --- who may use the page

    def jeton(self):
        """The session's token this request shows, or ""."""
        genre, _, jeton = self.headers.get("Authorization", "").partition(" ")
        if genre.lower() == "bearer":
            return jeton.strip()
        try:
            biscuit = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return ""
        return biscuit.value if biscuit else ""

    def ferme(self):
        """Refuses a request without a session, once a password is set. True when it did."""
        if ACCES.allows(self.jeton()):
            return False
        self.envoyer(401, {"error": "This page is protected by a password.", "code": "login_required"})
        return True

    def session(self, jeton):
        """The answer that opens (or with "" ends) a session. The page never sees the token: the
        browser keeps it in a cookie its scripts cannot read, and sends it to this page only."""
        attributs = "; Path=/; HttpOnly; SameSite=Strict" + ("; Secure" if isinstance(self.connection, ssl.SSLSocket) else "")
        corps = {"ok": True}
        if jeton and not self.headers.get("Origin"):
            corps["token"] = jeton
        self.envoyer(200, corps, entetes=[("Set-Cookie", f"{COOKIE}={jeton}; Max-Age={access.LIFE if jeton else 0}{attributs}")])

    def acces(self, quoi):
        """POST /api/access/<quoi>."""
        adresse = self.client_address[0]
        try:
            if quoi == "logout":
                ACCES.leave(self.jeton())
                return self.session("")
            donnees = self.objet()
            champs = {"login": ("password",), "password": ("new", "current")}[quoi]
            mots = [donnees.get(champ, "") for champ in champs]
            if not all(isinstance(mot, str) and len(mot) <= access.LONGEST for mot in mots):
                raise ValueError(f"{' and '.join(champs)}: text expected, {access.LONGEST} characters at most")
            self.session(ACCES.enter(*mots, adresse) if quoi == "login" else ACCES.set(*mots, adresse))
        except access.Refused as refus_acces:
            self.envoyer(refus_acces.http, {"error": refus_acces.message, "code": refus_acces.code})
        except KeyError:
            self.envoyer(404, {"error": "unknown path"})
        except ValueError as erreur:
            self.envoyer(400, {"error": str(erreur)})

    def do_GET(self):
        chemin = self.path.split("?", 1)[0]
        if chemin == "/api/access":
            return self.envoyer(200, {"password": ACCES.protected(), "open": ACCES.allows(self.jeton()),
                                      "network": not self.server.server_address[0].startswith("127.")}, cache="no-store")
        if chemin.startswith("/api/") and self.ferme():
            return None
        if chemin == "/health":  # pour panneauctl, comme les autres services
            return self.envoyer(200, {"status": "ok"})
        if chemin == "/api/etat":
            return self.envoyer(200, etat())
        if chemin == "/api/connexions":
            return self.envoyer(200, connexions())
        if chemin == "/api/machines":
            return self.envoyer(200, MACHINES.read())
        if chemin in ("/", "/index.html"):
            return self.envoyer(200, page(), "text/html; charset=utf-8")
        if chemin == "/logo.svg" and (ICI / "logo.svg").is_file():  # also the page's icon
            return self.envoyer(200, (ICI / "logo.svg").read_bytes(), "image/svg+xml", cache="public, max-age=86400")
        self.envoyer(404, {"error": "unknown path"})

    def autre_site(self):
        """Une page d'un autre site ne doit pas piloter les services."""
        origine = self.headers.get("Origin")
        return bool(origine) and origine not in (f"https://{self.headers.get('Host')}",
                                                 f"http://{self.headers.get('Host')}")

    def donnees(self):
        """The JSON body of the request. ValueError when there is none, or it is too long."""
        longueur = int(self.headers.get("Content-Length", "0"))
        if not 0 < longueur <= MAX_BODY:
            raise ValueError("invalid body")
        return json.loads(self.rfile.read(longueur))

    def changer(self, methode):
        """POST /api/action, and the connections: POST /api/connexions, PUT and DELETE
        /api/connexions/<id>, POST /api/connexions/<id>/test. Every answer is {"ok", "sortie"}:
        a refusal of the gateway is not an error of the panel, and comes in the gateway's words."""
        if self.autre_site():
            return self.envoyer(403, {"error": "web pages of other sites may not call this"})
        morceaux = self.path.split("?", 1)[0].strip("/").split("/")
        if methode == "POST" and morceaux[:2] == ["api", "access"] and len(morceaux) == 3:
            return self.acces(morceaux[2])
        if self.ferme():
            return None
        ident = urllib.parse.unquote(morceaux[2]) if len(morceaux) > 2 else ""
        try:
            if methode == "POST" and morceaux == ["api", "action"]:
                reponse = agir(self.donnees())
            elif morceaux[0] == "api" and morceaux[1:2] in (["machines"], ["placement"]):  # machines.py
                reponse = MACHINES.change(methode, [urllib.parse.unquote(m) for m in morceaux[1:]], self.objet)
                if reponse is None:
                    return self.envoyer(404, {"error": "unknown path"})
                oublier()  # the channels may have changed hands
            elif morceaux[:2] != ["api", "connexions"] or len(morceaux) > 4 or (len(morceaux) > 2 and not ident):
                return self.envoyer(404, {"error": "unknown path"})
            elif methode == "POST" and len(morceaux) == 2:
                reponse = ajouter_connexion(self.objet())
            elif methode == "POST" and len(morceaux) == 4 and morceaux[3] == "test":
                reponse = essayer_connexion(ident)
            elif methode == "PUT" and len(morceaux) == 3:
                reponse = modifier_connexion(ident, self.objet())
            elif methode == "DELETE" and len(morceaux) == 3:
                reponse = retirer_connexion(ident)
            else:
                return self.envoyer(404, {"error": "unknown path"})
        except (ValueError, KeyError, TypeError, AttributeError) as erreur:
            return self.envoyer(400, {"error": str(erreur)})
        self.envoyer(200, reponse)

    def objet(self):
        donnees = self.donnees()
        if not isinstance(donnees, dict):
            raise ValueError("a JSON object is expected")
        return donnees

    def do_POST(self):
        self.changer("POST")

    def do_PUT(self):
        self.changer("PUT")

    def do_DELETE(self):
        self.changer("DELETE")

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


def regler_mot_de_passe(option):
    """From the machine itself: --password asks for a new one, --reset-password removes it."""
    if option == "--reset-password":
        print("The password is removed: the page is open again." if ACCES.reset() else "No password was set.")
        return
    import getpass
    nouveau = getpass.getpass("New password for the administration page: ")
    if nouveau != getpass.getpass("Again: "):
        sys.exit("The two are different: nothing changed.")
    try:
        ACCES.set(nouveau, "", "", owner=True)
    except access.Refused as refus_acces:
        sys.exit(refus_acces.message)
    print("The password is set.")


if __name__ == "__main__":
    if sys.argv[1:] in (["--password"], ["--reset-password"]):
        sys.exit(regler_mot_de_passe(sys.argv[1]))
    # A PC that is not set up as a server answers itself only, unless told otherwise.
    hote = os.environ.get("MOAWEE_PANEL_HOST") or ("127.0.0.1" if WINDOWS else "0.0.0.0")
    serveur = Serveur((hote, PORT), Handler)
    schema = "http"
    if (TLS / "panneau.crt").exists() and (TLS / "panneau.key").exists():
        serveur.contexte = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        serveur.contexte.minimum_version = ssl.TLSVersion.TLSv1_2
        serveur.contexte.load_cert_chain(TLS / "panneau.crt", TLS / "panneau.key")
        schema = "https"
    print(f"administration page: {schema}://{hote}:{PORT}", flush=True)
    serveur.serve_forever()