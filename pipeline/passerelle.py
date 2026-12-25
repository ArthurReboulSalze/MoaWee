#!/usr/bin/env python3
"""Passerelle MoaWee : une seule adresse pour écouter, traduire, discuter et parler.

GET  /v1/models                les rôles disponibles
GET  /moawee/v1/capabilities   what this machine serves (docs/spec-v2.md)
POST /v1/audio/transcriptions  voix -> texte            (format OpenAI)
POST /v1/chat/completions      discussion, traduction   (format OpenAI)
POST /v1/audio/speech          texte -> voix            (format OpenAI)
POST /moawee/v1/pipeline       plusieurs étapes en un appel
     /moawee/v1/transcriptions audio sent while the user speaks, transcribed at each pause (live.py)
POST /v1/images/generations, /v1/videos     what connected programs make       (format OpenAI)
POST /moawee/v1/music/generations, /moawee/v1/sound/generations
     /moawee/v1/jobs/<id>      what takes long to make: its progress, its events, its files (jobs.py)
PUT  /moawee/v1/channels/<channel>  lock a channel, keep it warm, load, stop or change its model, from the machine itself
     /moawee/v1/connections         other programs' APIs that serve channels (connections.py), from the machine itself
GET  /health

The routes OpenAI does not define are MoaWee's own, under /moawee/v1/. They answer under /v1/
too, where clients already call them.

Chaque route répond en une fois ou en flux (SSE). Le format complet est dans FORMAT.md.
Aucun modèle ici : la passerelle appelle les services locaux, qui traitent chacun une
demande à la fois. Bibliothèque standard seulement, Python 3.9.
"""
import atexit
import base64
import ipaddress
import json
import os
import platform
import re
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

import benchmark  # next to this file: the folder is deployed as it is
import connections
import jobs
import launcher
import live
import measures
import network
import studios

VERSION = "0.2.0"  # of this server: /health and /v1/capabilities give it
SPEC = 2           # of the interface it speaks, docs/spec-v2.md
# The routes that OpenAI does not define are MoaWee's own: under /moawee, and as before without it.
PROPRES = ("/v1/capabilities", "/v1/channels/", "/v1/pipeline")
PORT = int(os.environ.get("MOAWEE_PORT", "8884"))
HOTE = os.environ.get("MOAWEE_HOST") or "0.0.0.0"  # 127.0.0.1: this machine's programs only
SERVICES = {
    "transcription": os.environ.get("MOAWEE_TRANSCRIPTION", "http://127.0.0.1:8882"),
    "traduction": os.environ.get("MOAWEE_TRADUCTION", "http://127.0.0.1:8881"),
    "discussion": os.environ.get("MOAWEE_DISCUSSION", "http://127.0.0.1:8883"),
    "voix": os.environ.get("MOAWEE_VOIX", "http://127.0.0.1:8880"),
}
CLE = os.environ.get("MOAWEE_CLE", "")  # vide : accès libre sur le réseau local
ORIGINES = {o.strip() for o in os.environ.get("MOAWEE_ORIGINES", "").split(",") if o.strip()}
DELAI = 300  # attente maximale d'un service, file d'attente comprise
MAX_AUDIO = 30_000_000
MAX_JSON = 1_000_000
MAX_TEXTE = 20_000

# Noms que des programmes envoient d'office, acceptés comme le rôle correspondant.
ALIAS = {
    "whisper-1": "transcription", "gpt-4o-transcribe": "transcription",
    "gpt-4o-mini-transcribe": "transcription",
    "tts-1": "voix", "tts-1-hd": "voix", "gpt-4o-mini-tts": "voix",
}
# The channels the routes of this gateway serve. The catalogue declares them, and may declare
# others (docs/spec-v2.md): those are listed, and wait for a route.
CANAUX_SERVIS = ("stt", "tts", "translation", "llm")


def lire_catalogue(chemin):
    """Reads catalogue/models.json, the only place a model is described: (channels, models).

    Anything missing or wrong stops the gateway at start: a catalogue read by halves
    would give wrong memory decisions, or a model that nobody can name.
    """
    def exiger(condition, message):
        if not condition:
            raise SystemExit(f"MoaWee catalogue {chemin}: {message}")

    try:
        donnees = json.loads(Path(chemin).read_text(encoding="utf-8"))
    except (OSError, ValueError) as erreur:
        exiger(False, f"cannot be read ({erreur})")
    exiger(isinstance(donnees, dict) and isinstance(donnees.get("channels"), dict)
           and isinstance(donnees.get("models"), dict), "'channels' and 'models' are expected")
    canaux, modeles = donnees["channels"], donnees["models"]
    exiger(all(isinstance(c, dict) and isinstance(c.get(champ), str) and c[champ]
               for c in canaux.values() for champ in ("name", "streaming")),
           "each channel needs a 'name' and a 'streaming' grain")
    exiger(set(canaux) >= set(CANAUX_SERVIS),
           f"the channels must be at least {', '.join(CANAUX_SERVIS)}: the routes serve them")
    # A channel without a route may do without a role: its name stands for it.
    roles = [str(c.get("role", canal)) for canal, c in canaux.items()]
    exiger(sorted(str(canaux[canal].get("role")) for canal in CANAUX_SERVIS) == sorted(SERVICES)
           and len(set(roles)) == len(roles) and not set(canaux) & set(SERVICES),
           f"each channel needs its own 'role': {', '.join(SERVICES)} for {', '.join(CANAUX_SERVIS)}")
    for nom, m in modeles.items():
        def modele(condition, message):
            exiger(condition, f"model '{nom}': {message}")

        modele(isinstance(m, dict) and nom == nom.strip().lower(), "an object under a lower-case id is expected")
        servis, fichiers, voix = m.get("channels"), m.get("files", []), m.get("voices", {})
        modele(isinstance(servis, list) and servis and all(isinstance(c, str) and c in canaux for c in servis),
               "'channels' must name at least one channel")
        modele(type(m.get("memory_mb")) is int and m["memory_mb"] > 0, "'memory_mb' must be a number")
        modele(isinstance(fichiers, list) and all(isinstance(f, str) and f for f in fichiers),
               "'files' must be a list of file names")
        modele(isinstance(m.get("languages", []), list), "'languages' must be a list")
        modele(isinstance(voix, dict)
               and all(isinstance(v, dict) and isinstance(v.get("language"), str) for v in voix.values()),
               "each of its 'voices' needs a 'language'")
        modele(voix or "tts" not in servis, "a tts model needs 'voices'")
        # Only a voice model does without 'files': it may have one file per voice instead.
        modele(fichiers or "llm" not in servis and voix
               and all(isinstance(v.get("file"), str) for v in voix.values()), "'files' missing")
        defauts = m.get("default_voices", {})
        modele(isinstance(defauts, dict) and all(isinstance(v, str) and v in voix for v in defauts.values()),
               "'default_voices' must name its voices")
    for canal, c in canaux.items():
        defaut = c.get("default")
        exiger(isinstance(defaut, str) and canal in modeles.get(defaut, {}).get("channels", ()),
               f"channel '{canal}': 'default' must be one of its models")
    # Outside its list a translation model gives the text back as it is, without an error.
    exiger("languages" in modeles[canaux["translation"]["default"]],
           "the default translation model needs its 'languages'")
    return canaux, modeles


# MOAWEE_CATALOGUE, or the catalogue/ folder next to pipeline/: the repository's folders are
# copied as they are to the machine.
CANAUX, MODELES = lire_catalogue(os.environ.get("MOAWEE_CATALOGUE")
                                 or Path(__file__).resolve().parent.parent / "catalogue" / "models.json")
ROLE = {canal: c.get("role", canal) for canal, c in CANAUX.items()}  # stt -> transcription
CANAL = {role: canal for canal, role in ROLE.items()}


def role_de(nom):
    """Version 1 role of a model. A chat model that also listens or speaks is a chat model."""
    servis = MODELES[nom]["channels"]
    return ROLE["llm" if "llm" in servis else servis[0]]


MODELE_TRADUCTION = CANAUX["translation"]["default"]
MODELE_PAR_DEFAUT = CANAUX["llm"]["default"]  # « discussion » sans nom ne charge jamais un gros modèle
# Fiche des modèles de texte, sous le nom donné aux programmes. Le traducteur ne fait que
# traduire ; les modèles de discussion suivent une consigne, et savent aussi traduire.
# « pic_mo » : la mémoire qu'il lui faut, au pic du chargement (mesuré le 20/12/2026 sur
# l'Orange Pi : PLaMo 720 Mo chargé ; Ministral tué à 1,8 Go pendant son chargement, puis
# chargé seul). Les modèles chargés en entier (« --load-mode none ») montent à environ
# 1,5 fois leur fichier ; Gemma, lu en mmap, à la taille de son fichier.
# These figures are now « memory_mb » in the catalogue.
CATALOGUE = {nom: {"role": role_de(nom), "fichier": m["files"][0] if "llm" in m["channels"] else None,
                   "pic_mo": m["memory_mb"]}
             for nom, m in MODELES.items() if role_de(nom) in ("discussion", "traduction")}
MODELES_DISCUSSION = {nom: m["fichier"] for nom, m in CATALOGUE.items() if m["role"] == "discussion"}
# The channels, and the models of the other channels, are accepted like their role.
ALIAS.update(ROLE)
ALIAS.update({nom: role_de(nom) for nom in MODELES if nom not in MODELES_DISCUSSION})
# La transcription et la voix, chargées en même temps que le texte (voix : plusieurs langues).
COMBO_MO = {ROLE[canal]: MODELES[CANAUX[canal]["default"]]["memory_mb"] for canal in ("stt", "tts")}
RESERVE_MO = 700  # système, Hermès et un peu de cache, qui ne se libèrent pas (mesuré ailleurs : reserver())
MARGE_MO = 300    # gardée libre au chargement, pour ne pas finir dans le swap


def memoire_windows():
    """(total, free) in MB, as Windows gives them (GlobalMemoryStatusEx)."""
    import ctypes
    champs = ("dwLength", "dwMemoryLoad", "ullTotalPhys", "ullAvailPhys", "ullTotalPageFile", "ullAvailPageFile",
              "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")

    class Etat(ctypes.Structure):
        _fields_ = [(champ, ctypes.c_ulong if champ.startswith("dw") else ctypes.c_ulonglong) for champ in champs]
    etat = Etat(dwLength=ctypes.sizeof(Etat))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(etat)):
        raise OSError("GlobalMemoryStatusEx failed")
    return etat.ullTotalPhys >> 20, etat.ullAvailPhys >> 20


def memoire_totale():
    try:
        if os.name == "nt":
            return memoire_windows()[0]
        for ligne in Path("/proc/meminfo").read_text().splitlines():
            if ligne.startswith("MemTotal:"):
                return int(ligne.split()[1]) // 1024
    except OSError:
        pass
    return 3847  # l'Orange Pi Zero 3W, pour les essais hors de la machine


def memoire_libre():
    """Mémoire que le système peut donner tout de suite, sans swap (MemAvailable)."""
    if os.name == "nt":
        return memoire_windows()[1]
    for ligne in Path("/proc/meminfo").read_text().splitlines():
        if ligne.startswith("MemAvailable:"):
            return int(ligne.split()[1]) // 1024
    raise OSError("no MemAvailable")


def machine():
    """What /v1/capabilities says of the machine. The tier comes from the memory it can give to models."""
    memoire, arch = memoire_totale(), platform.machine().lower()
    try:
        libre = memoire_libre()  # read at each call
    except OSError:
        libre = None  # a system that does not say
    palier = next((nom for nom, limite in (("tiny", 4096), ("small", 8192), ("medium", 16384))
                   if memoire <= limite), "large")
    try:
        charge_moyenne = round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):  # Windows has none, Android keeps it to itself
        charge_moyenne = None
    # One name per architecture, whatever the system calls it.
    return {"os": platform.system().lower(), "arch": {"amd64": "x86_64", "arm64": "aarch64"}.get(arch, arch),
            "cores": os.cpu_count() or 1, **({} if charge_moyenne is None else {"load": charge_moyenne}), "memory_mb": memoire, "memory_free_mb": libre, "tier": palier,
            **({"storage": mesures().storage} if mesures().storage else {})}


def est_lourd(nom):
    """Ne tient pas avec la transcription et la voix : se charge seul, pour discuter."""
    # A model that listens or speaks itself does not need the model it stands for.
    autres = sum(COMBO_MO[ROLE[canal]] for canal in ("stt", "tts") if canal not in MODELES[nom]["channels"])
    return MODELES[nom]["memory_mb"] + autres + RESERVE_MO > memoire_totale()


LOURDS = {nom for nom in CATALOGUE if est_lourd(nom)}
# Sur la machine (MOAWEE_PILOTE=1), la passerelle charge elle-même les modèles :
# - un seul modèle de texte à la fois, le traducteur ou un modèle de discussion ;
# - la voix seulement quand on la demande ;
# - un gros modèle seul : la transcription et la voix s'arrêtent, et reviennent à la
#   première demande qui en a besoin, à la place du gros modèle ;
# - rien qui ne tienne pas dans la mémoire libre : la demande est refusée, expliquée ;
# - a locked channel is never stopped to make room: the request that would need it is refused;
# - a warm channel is loaded at start, and again when it is found unloaded and nothing has to
#   be unloaded for it; a channel that is not warm is never started for a state's sake.
PILOTE = os.environ.get("MOAWEE_PILOTE") == "1"
# Without MOAWEE_PILOTE, Windows counts no model of the catalogue as installed and only connections
# serve. MOAWEE_PILOTE=0 says that the engines answer all the same, at the addresses of SERVICES.
MOTEURS = os.name != "nt" or "MOAWEE_PILOTE" in os.environ
UNITES = {"traduction": "plamo.service", "discussion": "chat.service",
          "transcription": "transcription.service", "voix": "voix.service"}
TEXTES = ("discussion", "traduction")  # one text model in memory at a time, as the units say (Conflicts=)
MAISON = Path(os.environ.get("MOAWEE_HOME") or Path.home())  # chat/, plamo/, transcription/, piper/… with their models
CHAT = MAISON / "chat"  # chat.env (modèle de discussion choisi) et models/
DELAI_CHARGEMENT = 180
VEILLE = 30         # seconds between two looks at the warm channels
PAUSE_ECHEC = 600   # after a warm reload that failed, before trying that channel again
ECHECS = {}         # channel -> when it may be tried again
REVEIL = 600        # seconds of silence after which an « awake » channel is given a little work
SERVIS = {}         # role -> when its engine was last asked for something
A_EPINGLER = set()  # channels whose engine is being started with its memory pinned, before the state says so
ARRETES = set()     # warm channels stopped by hand: not loaded again by the watch until something loads them
# « locked », « warm » and « awake » of each channel, kept across restarts (docs/spec-v2.md). The gateway
# is the only one to write this file, so it is read once.
FICHIER_ETAT = Path(os.environ.get("MOAWEE_STATE") or Path.home() / ".config" / "moawee" / "state.json")
ETATS = None
# The engines are systemd's services where there is a systemctl (MOAWEE_LAUNCHER=systemd), and the
# gateway's own children elsewhere (MOAWEE_LAUNCHER=own).
SYSTEMD = (os.environ.get("MOAWEE_LAUNCHER") or ("systemd" if shutil.which("systemctl") else "own")) == "systemd"
LANCEUR = None  # the launcher of those children, made at its first use
MESURES = None  # what this machine takes to load each model, read at its first use
RESEAU = None      # this machine's keys and its place among others (network.py), made at its first use
CONNEXIONS = None  # other programs' APIs that serve channels, read once like the states
# These are made at their first use, by whichever thread comes first, and once: with two networks, the
# lines to the host were open on one while the other was asked for them.
CREATION = threading.RLock()
VERROU_TEXTE = threading.RLock()  # les changements de modèle, et les demandes de texte, une à une
# Demandes en cours sur la transcription et la voix : un gros modèle attend qu'elles finissent.
EN_COURS = {"transcription": 0, "voix": 0}
ETAT = threading.Condition()
BASCULE = False  # un gros modèle est en train de prendre la place de la dictée et de la voix
VOIX_OPENAI = {"alloy", "ash", "ballad", "cedar", "coral", "echo", "fable", "marin", "nova",
               "onyx", "sage", "shimmer", "verse"}
# Langues du traducteur. Hors de cette liste, il rend le texte d'origine sans erreur.
LANGUES_TRADUCTION = set(MODELES[MODELE_TRADUCTION]["languages"])
# Langues qui ont une voix : les mêmes que VOIX_LANG dans voix/server.py.
LANGUES_VOIX = tuple(langue for m in MODELES.values() for langue in m.get("default_voices", {}))
MIMES = {"wav": "audio/wav", "mp3": "audio/mpeg", "opus": "audio/ogg", "ogg": "audio/ogg"}
# Languages by their name, for the instruction a connected model that is not a PLaMo is given.
NOMS_LANGUES = {code: nom.replace("_", " ") for code, _, nom in (paire.partition(":") for paire in (
    "ar:Arabic az:Azerbaijani be:Belarusian bg:Bulgarian bn:Bengali ca:Catalan ceb:Cebuano cs:Czech da:Danish "
    "de:German el:Greek en:English es:Spanish et:Estonian eu:Basque fa:Persian fi:Finnish fr:French gu:Gujarati "
    "he:Hebrew hi:Hindi hr:Croatian hu:Hungarian hy:Armenian id:Indonesian it:Italian ja:Japanese jv:Javanese "
    "ka:Georgian kk:Kazakh km:Khmer ko:Korean lt:Lithuanian lv:Latvian ml:Malayalam mr:Marathi ms:Malay "
    "my:Burmese ne:Nepali nl:Dutch no:Norwegian pa:Punjabi pl:Polish pt:Portuguese ro:Romanian ru:Russian "
    "si:Sinhala sk:Slovak sl:Slovenian sr:Serbian sv:Swedish sw:Swahili ta:Tamil te:Telugu th:Thai tl:Tagalog "
    "tr:Turkish uk:Ukrainian ur:Urdu uz:Uzbek vi:Vietnamese zh:Chinese zh-hans:Simplified_Chinese "
    "zh-hant:Traditional_Chinese").split())}
NOM_DU_FICHIER = "file.name"  # where a form's fields keep the name its audio file came with

OUVREUR = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def etats():
    """« locked » and « warm » of every channel. A missing or unreadable file: nothing is locked or warm."""
    global ETATS
    if ETATS is None:
        try:
            lus = json.loads(FICHIER_ETAT.read_text(encoding="utf-8"))["channels"]
            # « model »: the connected model made the channel's active model, when there is one.
            ETATS = {canal: dict({cle: lus.get(canal, {}).get(cle) is True for cle in ("locked", "warm")},
                                 # « awake »: written only when it is on, and nothing without the lock.
                                 **({"awake": True} if lus.get(canal, {}).get("awake") is True
                                    and lus[canal].get("locked") is True else {}),
                                 # « off »: a channel its owner closed. Written only when it is.
                                 **({"off": True} if lus.get(canal, {}).get("off") is True else {}),
                                 **{cle: nom for cle, nom in lus.get(canal, {}).items()
                                    if cle == "model" and isinstance(nom, str)})
                     for canal in CANAUX}
        except FileNotFoundError:  # nothing was ever set on this machine
            ETATS = {canal: {"locked": False, "warm": False} for canal in CANAUX}
        except (OSError, ValueError, LookupError, TypeError, AttributeError) as erreur:
            print(f"state file {FICHIER_ETAT} not read ({type(erreur).__name__}: {erreur}): "
                  "nothing is locked or warm", flush=True)
            ETATS = {canal: {"locked": False, "warm": False} for canal in CANAUX}
    return ETATS


def ecrire_etats(nouveaux):
    """Replaces the state file in one move: a reader never finds half a file, a failed write changes nothing."""
    global ETATS
    FICHIER_ETAT.parent.mkdir(parents=True, exist_ok=True)
    provisoire = FICHIER_ETAT.with_name(FICHIER_ETAT.name + ".tmp")
    try:
        provisoire.write_text(json.dumps({"channels": nouveaux}, indent=2) + "\n", encoding="utf-8")
        os.replace(provisoire, FICHIER_ETAT)
    finally:
        provisoire.unlink(missing_ok=True)
    ETATS = nouveaux


def connexions():
    """The connections of this machine (connections.py): MOAWEE_CONNECTIONS, or next to the state file."""
    global CONNEXIONS
    with CREATION:
        if CONNEXIONS is None:
            CONNEXIONS = connections.Connections(
                os.environ.get("MOAWEE_CONNECTIONS") or FICHIER_ETAT.with_name("connections.json"),
                CANAUX_SERVIS, studios.KINDS)
        return CONNEXIONS


def reseau():
    """The network of this machine (network.py): alone, a host or a node, and its keys."""
    global RESEAU
    with CREATION:
        if RESEAU is None:
            RESEAU = network.Network(FICHIER_ETAT.parent, Handler, lambda: (capacites(), liste_modeles()),
                                     shared_key=lambda: CLE)
        return RESEAU


def ailleurs():
    """The models served elsewhere: by the connections, and by the nodes of a host."""
    return reseau().elsewhere(connexions())


def connecte(canal, nom=None, voix="", langue=""):
    """(connection, its model's name) when another program serves the channel; None: the machine's own.
    It is the connected model made the channel's active model (`nom`, or the one the state file keeps),
    or, on a machine that has no model of its own for the channel, the first one a connection gives.
    Nothing of the machine's own is started, stopped, locked or kept warm for such a channel.
    `voix`, `langue`: what a text to read asks for, as voix_voulue() gives it. Machines without it are
    passed over."""
    relies = ailleurs()
    if not relies.all():
        return None
    choisi = relies.find(etats()[canal].get("model", "") if nom is None else nom, voix, langue)
    if choisi and canal in relies.channels_of(*choisi):
        return choisi
    ici = voix and modele_de_voix(voix) or modele_actif(canal)
    place = reseau().placed(ici, voix, langue) if ici in MODELES and installe(ici) else None
    if place:
        return place  # this machine has it too: the user put it on a node
    if any(canal in m["channels"] and installe(modele) for modele, m in MODELES.items()):
        return None
    offerts = sorted(relies.listed(canal), key=lambda offert: not offert[1]["loaded"])  # in memory first
    lies = [(connexion, fiche["id"]) for connexion, fiche, _ in offerts]
    if voix or langue:  # each model is offered once, by one of the nodes that have it: another may have the voice
        lies = [lie[0].get("node") and relies.find(lie[1], voix, langue) or lie for lie in lies]
        lies.sort(key=lambda lie: not parle(lie, voix, langue))
    return lies[0] if lies else None


def parle(lie, voix, langue):
    """Can what connecte() found read this? A connected program has its own voices: it is not judged."""
    noeud = reseau().host.nodes.get(lie[0]["id"]) if lie[0].get("node") else None
    return not noeud or network.speaks(noeud.models.get(lie[1], {}), voix, langue)


def ferme(canal):
    """The owner of the machine closed this channel: nothing serves it here, whoever holds its model."""
    return bool(etats().get(canal, {}).get("off"))


def ouvert(canal):
    """Raises the refusal of a request for a closed channel."""
    if ferme(canal):
        raise Erreur(503, "channel_off", f"{CANAUX[canal]['name']} is closed on this machine: its administration "
                                         "page opens it")


def servi(canal, voix="", langue=""):
    """connecte(), for a request. On a machine that has no model of its own for the channel, a node that
    is away is the reason to give, not the files this machine lacks."""
    ouvert(canal)
    lie = connecte(canal, None, voix, langue)
    if not lie and not any(canal in m["channels"] and installe(modele) for modele, m in MODELES.items()):
        reseau().absent(canal)
    return lie


def nom_relie(lie):
    """A connected model as clients name it: « lmstudio/gemma-4-e4b »."""
    return lie[1] if lie[0].get("node") else f"{lie[0]['id']}/{lie[1]}"


def verrouille(role):
    """Its channel is locked: its service is never stopped to make room."""
    return etats()[CANAL[role]]["locked"] and not connecte(CANAL[role])


def tenu(role):
    """Locked and in memory: memory that no request can have."""
    return verrouille(role) and pret(role)


def local(adresse):
    """The request comes from the machine itself."""
    try:
        ip = ipaddress.ip_address(adresse)
    except ValueError:
        return False
    return (getattr(ip, "ipv4_mapped", None) or ip).is_loopback


class Erreur(connections.Error):
    """Une erreur à rendre au client, au format OpenAI. Those of a connected program are
    connections.Error themselves, with « upstream_error » as their type when the program said them."""


# ---------------------------------------------------------------- appels aux services

def appeler(role, chemin, corps, mime="application/json"):
    """Envoie une demande à un service local et rend sa réponse ouverte.
    `role` may be a connection instead: another program's API, which has the /v1 in its address."""
    if not isinstance(corps, bytes):
        corps = json.dumps(corps, ensure_ascii=False).encode()
    if isinstance(role, dict):
        return ailleurs().open(role, chemin[len("/v1"):], corps, mime, DELAI)
    SERVIS[role] = time.monotonic()
    demande = urllib.request.Request(SERVICES[role] + chemin, data=corps, headers={"Content-Type": mime})
    try:
        return OUVREUR.open(demande, timeout=DELAI)
    except urllib.error.HTTPError as erreur:
        with erreur:
            detail = erreur.read(10_000)
        try:
            detail = json.loads(detail)["error"]
            detail = detail["message"] if isinstance(detail, dict) else detail
        except (ValueError, KeyError, TypeError):
            detail = f"code {erreur.code}"
        http = erreur.code if erreur.code in (400, 413, 415, 503) else 502
        raise Erreur(http, "service_error", f"{titre(role)}: {detail}") from None
    except OSError as erreur:
        raise panne(role, erreur) from None


def titre(role):
    """A service as the messages name it: « Speech to text »."""
    return CANAUX[CANAL[role]]["name"] if role in CANAL else str(role)


def panne(role, erreur):
    """Traduit une erreur réseau : service éteint, trop lent, ou coupé en route."""
    cause = getattr(erreur, "reason", erreur)
    if isinstance(cause, (socket.timeout, TimeoutError)):
        return Erreur(504, "service_timeout", f"{titre(role)}: no answer in {DELAI} s")
    if isinstance(cause, ConnectionRefusedError):
        return Erreur(503, "service_unavailable", f"{titre(role)}: its engine is not running")
    return Erreur(502, "service_error", f"{titre(role)}: {cause}")


def lire(role, reponse):
    try:
        with reponse:
            return reponse.read()
    except OSError as erreur:
        raise panne(role, erreur) from None


def incompris(source, reponse, extraire):
    """What a JSON answer holds. A connected program that answers something else is named."""
    try:
        return extraire(json.loads(lire(source, reponse)))
    except (ValueError, LookupError, TypeError, AttributeError):
        if not isinstance(source, dict):
            raise
        raise connections.Error(502, "upstream_error", f"{source['name']}: its answer is not the one this "
                                "route expects", "upstream_error") from None


def formulaire_relie(champs, modele):
    """The form of a transcription for a connected program: (body, type). Each field goes on as it
    came, but « model », which becomes the program's own name for it, and a language left to the model."""
    separateur, corps = "moawee" + os.urandom(12).hex(), b""
    for nom, valeur in dict(champs, model=modele).items():
        if nom == NOM_DU_FICHIER or not re.fullmatch(r"[\w.-]+", nom) or nom == "language" and valeur in ("", "auto"):
            continue
        entete = f'--{separateur}\r\nContent-Disposition: form-data; name="{nom}"'
        if nom == "file":  # the name says what kind of audio it is to programs that go by it
            fichier = re.sub(r"[^\w.-]", "_", champs.get(NOM_DU_FICHIER) or "") or "audio.wav"
            entete += f'; filename="{fichier}"\r\nContent-Type: application/octet-stream'
        corps += entete.encode() + b"\r\n\r\n" + (valeur if isinstance(valeur, bytes) else valeur.encode()) + b"\r\n"
    return corps + f"--{separateur}--\r\n".encode(), f"multipart/form-data; boundary={separateur}"


def entendre(audio, nom, langue, clean):
    """The step of /v1/pipeline that listens: the stt channel's active model, a connected one or not."""
    return entendre_par(servi("stt"), audio, nom, langue, clean)


def entendre_par(lie, audio, nom, langue, clean):
    if not lie:
        return transcrire(audio, langue, clean)
    champs = {"file": audio, NOM_DU_FICHIER: nom, "language": langue, **({"clean": "1"} if clean else {})}
    reponse = appeler(lie[0], "/v1/audio/transcriptions", *formulaire_relie(champs, lie[1]))
    return incompris(lie[0], reponse, lambda recu: str(recu["text"]))


def refaire(etape, encore=lambda: True):
    """Runs one step of a longer work. When a node failed it, and another machine may do its work, the step
    alone is done again: what was done before it stays, and may be at the client's already. The machines are
    tried in turn, until one of them fails a second time. `encore`: can the step still be done again, or
    did the client receive a part of its answer?"""
    vus = set()
    while True:
        try:
            return etape()
        except connections.Error as erreur:
            noeud = getattr(erreur, "node", None)
            if noeud in vus or not encore() or not reseau().replaced(erreur):
                raise
            vus.add(noeud)
            print(f"network: {erreur.message}: done again without it", flush=True)


def oreille(modele, langue, clean):
    """What transcribes the passages of a session (live.py). Where the model runs is asked for each one: it
    may move to another machine, or come back, while the user speaks."""
    def entendre_passage(audio):
        return refaire(lambda: entendre_par(relie(modele, "transcription"), audio, "audio.wav", langue, clean))
    if not relie(modele, "transcription"):
        modele_de(modele, "transcription")  # a wrong name is refused when the session opens
    return entendre_passage


SESSIONS = live.Sessions(oreille)
TRAVAUX = jobs.Jobs()


def fabricant(canal, modele):
    """(connection, its model's name) for something to make: the model named, or the first one this
    machine's connections give for the channel."""
    relies, titre = connexions(), jobs.CHANNELS[canal]
    nom = str(modele or "").strip()
    if nom.lower() in ("", canal):
        offerts = relies.listed(canal)
        if not offerts:
            raise Erreur(503, "service_unavailable", f"nothing serves {titre} on this machine: connect a program "
                         "that does from the administration page")
        return offerts[0][0], offerts[0][1]["id"]
    trouve = relies.find(nom)
    if not trouve and nom in {fiche["id"] for _, fiche, _ in ailleurs().listed()}:
        raise Erreur(400, "model_not_supported", f"« {nom} » is on another machine: what takes long to make is not "
                     "passed on to it yet, ask that machine itself")
    if not trouve or not relies.lists(*trouve):
        raise Erreur(404, "model_not_found", f"no connection of this machine gives « {nom} »")
    if canal not in relies.channels_of(*trouve):
        raise Erreur(400, "model_not_supported", f"« {nom} » does not serve {titre}")
    return trouve


def commander_un_travail(canal, donnees):
    """Starts the job a request describes. Every program gets the same few fields, checked here."""
    def refuser(message):
        raise Erreur(400, "invalid_body", message)

    demande = {}
    for champ in ("prompt", "lyrics"):
        texte = donnees.get(champ) or ""
        if not isinstance(texte, str) or len(texte) > MAX_TEXTE:
            refuser(f"« {champ} » is a text of {MAX_TEXTE} characters at most")
        if texte.strip():
            demande[champ] = texte.strip()
    if "prompt" not in demande:
        raise Erreur(400, "missing_input", "« prompt » describes what to make")
    if str(donnees.get("n") or 1) != "1":
        refuser("« n »: one result per request")
    taille = donnees.get("size")
    if taille not in (None, "", "auto"):
        cotes = re.fullmatch(r"([0-9]{2,5})x([0-9]{2,5})", str(taille))
        demande["size"] = list(map(int, cotes.groups())) if cotes else refuser("« size » is WIDTHxHEIGHT, such as 1024x1024")
    try:
        if donnees.get("seconds") not in (None, ""):
            demande["seconds"] = float(donnees["seconds"])
            if type(donnees["seconds"]) is bool or not 0 < demande["seconds"] <= 3600:
                raise ValueError
        if donnees.get("seed") not in (None, ""):
            demande["seed"] = int(donnees["seed"])
    except (TypeError, ValueError, OverflowError):
        refuser("« seconds » and « seed » are numbers")
    connexion, modele = fabricant(canal, donnees.get("model"))
    return TRAVAUX.start(connexions(), studios.KINDS[connexion["kind"]], connexion, canal, modele, demande)


def video_openai(travail):
    """A job as OpenAI's videos API gives it."""
    vue = travail.view()
    erreur = vue.get("error") or ({"code": "cancelled", "message": "cancelled"} if vue["status"] == "cancelled" else None)
    return {"id": vue["id"], "object": "video", "created_at": vue["created"], "model": vue["model"],
            "status": {"running": "in_progress", "cancelled": "failed"}.get(vue["status"], vue["status"]),
            "progress": 100 if vue["status"] == "completed" else round(100 * (vue["progress"] or 0)),
            **({"seconds": f"{travail.asked['seconds']:g}"} if "seconds" in travail.asked else {}),
            **({"size": "{}x{}".format(*travail.asked["size"])} if "size" in travail.asked else {}),
            "error": erreur}


def prononcer(texte, voix="", langue=""):
    """The step of /v1/pipeline that speaks, in Ogg/Opus: the tts channel's active model. The voice is as
    the client gave it: only this machine's own is looked for among the voices of the catalogue."""
    lie = servi("tts", *voix_voulue(voix, langue))
    if not lie:
        return synthetiser(texte, "opus", *voix_et_langue(voix, langue))
    corps = {"model": lie[1], "input": texte, "response_format": "opus",
             **({"voice": voix} if voix else {}), **({"lang": langue} if langue else {})}
    return lire(lie[0], appeler(lie[0], "/v1/audio/speech", corps))


def transcrire(audio, langue, clean):
    with utiliser("transcription"):
        return _transcrire(audio, langue, clean)


def _transcrire(audio, langue, clean):
    parametres = {}
    if langue and langue != "auto":  # sans langue, le service prend la sienne
        parametres["language"] = langue
    if clean:
        parametres["clean"] = "1"
    chemin = "/v1/audio/transcriptions" + ("?" + urlencode(parametres) if parametres else "")
    reponse = appeler("transcription", chemin, audio, "application/octet-stream")
    return json.loads(lire("transcription", reponse))["text"]


def synthetiser(texte, fmt, voix="", langue="", vitesse=1.0):
    voix, langue = voix_presente(voix, langue)
    with utiliser("voix"):
        return _synthetiser(texte, fmt, voix, langue, vitesse)


def _synthetiser(texte, fmt, voix, langue, vitesse):
    corps = {"input": texte, "response_format": fmt, "speed": vitesse}
    if voix:
        corps["voice"] = voix
    if langue:
        corps["lang"] = langue
    return lire("voix", appeler("voix", "/v1/audio/speech", corps))


def demande_discussion(consigne, texte):
    return {"messages": [{"role": "system", "content": consigne}, {"role": "user", "content": texte}],
            "max_tokens": 600}


def plamo(modele):
    """The translation model is a PLaMo, which takes its own prompt: the machine's own (None), or a
    connected model whose name says so."""
    return not modele or modele.rpartition("/")[2].lower().startswith("plamo")


def demande_traduction(texte, langue, modele=None):
    """Réglages imposés par PLaMo : pas de hasard, et arrêt sur ses propres marqueurs.
    A connected model that is not a PLaMo is told in plain words what to do."""
    if not plamo(modele):
        cible = f"{NOMS_LANGUES[langue]} ({langue})" if langue in NOMS_LANGUES else f"the language « {langue} »"
        return {"messages": [{"role": "user", "content": f"Translate the following text into {cible}. "
                              f"Reply with the translation only.\n\n{texte}"}],
                "temperature": 0, "max_tokens": 2048}
    # A connected PLaMo is told its language twice: its template reads it in a settings line too, which
    # reaches it through programs that do not pass chat_template_kwargs on, such as LM Studio. Without
    # either it would switch between Japanese and English, and say nothing.
    reglage = [{"role": "system", "content": f"[plamo-translate] target_lang={langue}"}] if modele and langue else []
    return {"messages": reglage + [{"role": "user", "content": texte}],
            "chat_template_kwargs": {"target_lang": langue} if langue else {},
            "temperature": 0, "max_tokens": 2048, "stop": ["<|plamo:tag|>", "<|plamo:bos|>"]}


def traducteur():
    """The name of the model that translates when another program or machine serves it, or None."""
    return (connecte("translation") or (None, None))[1]


def traduire(texte, langue):
    """demande_traduction() for the model that translates now: another may have taken over since the
    request came, which does not have to know the same languages."""
    modele = traducteur()
    return demande_traduction(texte, langue_traduction(langue, modele), modele)


def systemctl(action, unite):
    if SYSTEMD:
        subprocess.run(["systemctl", "--user", action, unite], check=True, timeout=90, capture_output=True)
    else:
        lanceur().run(action, unite)


def lanceur():
    global LANCEUR
    with CREATION:
        if LANCEUR is None:
            LANCEUR = launcher.Launcher(commande, FICHIER_ETAT.parent / "engines")
        return LANCEUR


def mesures():
    global MESURES
    with CREATION:
        if MESURES is None:
            MESURES = measures.Measures(os.environ.get("MOAWEE_MEASURES") or FICHIER_ETAT.parent / "measures.json")
        return MESURES


BANC = threading.Lock()  # one benchmark at a time


def evaluer(nom):
    """Measures a model of this machine, alone in memory: the engines that run leave, and come back after.
    The requests wait meanwhile. Returns what was kept."""
    modele, unite = MODELES[nom], "benchmark"
    if not PILOTE or not installe(nom):
        raise Erreur(404 if PILOTE else 409, "model_not_found" if PILOTE else "not_managed",
                     f"{nom} is not on the machine" if PILOTE else "this gateway does not start the engines")
    tenus = [CANAUX[canal]["name"] for canal in CANAUX if verrouille(ROLE[canal])]
    if tenus:
        raise Erreur(409, "channel_locked", f"{enumere(tenus)} {'is' if len(tenus) == 1 else 'are'} locked: a benchmark "
                                            "needs the machine to itself, unlock first.")
    if not BANC.acquire(blocking=False):
        raise Erreur(409, "benchmark_running", "a benchmark is already running")
    try:
        with VERROU_TEXTE, sans_demande():
            presents = [role for role in UNITES if pret(role)]
            for role in presents:
                systemctl("stop", UNITES[role])
            with socket.socket() as libre:
                libre.bind(("127.0.0.1", 0))
                port = libre.getsockname()[1]
            essai = {}
            moteurs = launcher.Launcher(lambda _: depart_de(nom, port, voix_reglee() if "tts" in modele["channels"] else "",
                                                            essai), FICHIER_ETAT.parent / "engines")
            try:
                son = parole(moteurs, port, essai) if modele["engine"] == "transcribe.cpp" else None
                garde, temps = benchmark.run(modele["engine"], port, moteurs, unite,
                                             lambda voulu: (essai.clear(), essai.update(voulu)), son)
            except benchmark.Failed as erreur:
                raise Erreur(503, "benchmark_failed", f"{nom} could not be measured: {erreur}") from None
            finally:
                moteurs.close()
                for role in presents:
                    systemctl("start", UNITES[role])
                for role in presents:  # over when they are back
                    try:
                        attendre(role, noter=False)
                    except Erreur as erreur:
                        print(f"failed: after a benchmark: {erreur.message}", flush=True)
        mesures().loaded(nom, temps[0])  # the next ones found the file in memory
        mesures().keep(nom, **dict({"cores": None}, **garde), date=time.strftime("%Y-%m-%d"))
        return dict(mesures().of(nom), tried=garde["tried"])
    finally:
        BANC.release()


def parole(moteurs, port, essai):
    """A sentence said by this machine's own voice, to measure how fast it listens; None without a voice."""
    if not installe("piper"):
        return None
    dire = launcher.Launcher(lambda _: depart_de("piper", port, voix_reglee(), {"read": len(launcher.available_cores())}),
                             moteurs.folder)
    try:
        dire.run("start", "benchmark-voice")
        benchmark.until_ready(port, lambda: dire.failed("benchmark-voice"))
        return benchmark.work("piper", port, None)["audio"]
    except (benchmark.Failed, OSError, ValueError):
        return None
    finally:
        dire.close()


def reserver():
    """What the system and everything else keep for themselves: measured before any engine runs, where the
    gateway holds them. A phone keeps close to 2 GB, a board 700 MB."""
    global RESERVE_MO, LOURDS
    RESERVE_MO = max(RESERVE_MO, memoire_totale() - memoire_libre())
    LOURDS = {nom for nom in CATALOGUE if est_lourd(nom)}


def commande(unite):
    """What starts a service that systemd does not hold: its channel's model, on its port."""
    canal = next(CANAL[role] for role, nom in UNITES.items() if nom == unite)
    nom = modele_regle(canal)
    if not nom:
        raise launcher.EngineError(f"{fichier_discussion()} is not a model of the catalogue")
    if not installe(nom):
        print(f"{nom}: its files are not in {dossier(nom)}", flush=True)  # here only: a client gets no path
        raise launcher.EngineError(f"the files of {nom} are not on this machine")
    return depart_de(nom, urlsplit(SERVICES[ROLE[canal]]).port, voix_reglee() if canal == "tts" else "",
                     epingle=canal in A_EPINGLER or etats()[canal].get("awake", False))


def machine_dite():
    """What the owner of the machine wrote in its machine file."""
    return launcher.read_machine(os.environ.get("MOAWEE_MACHINE") or FICHIER_ETAT.parent / "machine.json")


def depart_de(nom, port, voix="", essai=None, epingle=False):
    """What starts a model's engine on a port, with the settings of the machine file, else those the
    benchmark kept; `essai`: the setting it is trying now."""
    dite = machine_dite()
    trouve = essai or mesures().of(nom)
    fils = {cle: trouve[cle] for cle in ("write", "read") if cle in trouve} if essai else trouve.get("threads")
    for cle, valeur in (("threads", fils), ("cores", trouve.get("cores"))):
        if essai or nom not in (dite.get(cle) or {}):
            dite[cle] = {**(dite.get(cle) or {}), nom: valeur}
    return launcher.command(nom, MODELES[nom], MAISON, dossier(nom), port, dite, Path(__file__).resolve().parents[1], voix,
                            epingle)


def voix_reglee():
    """The voice chosen on this machine, "" when none was."""
    try:
        return CHAT.parent.joinpath("voix", "voix.env").read_text(encoding="utf-8").strip().partition("=")[2]
    except OSError:
        return ""


def pret(role):
    """Le service répond et son modèle est chargé."""
    if role not in SERVICES:  # a channel of the catalogue that the gateway has no service for
        return False
    if PILOTE and not SYSTEMD and not lanceur().alive(UNITES[role]):
        return False  # its own engine is not running: Windows would take 2 s to say that nobody answers
    try:
        with OUVREUR.open(SERVICES[role] + "/health", timeout=3) as reponse:
            return reponse.status == 200
    except OSError:
        return False


def fichier_discussion():
    try:
        return CHAT.joinpath("chat.env").read_text(encoding="utf-8").strip().partition("=")[2]
    except OSError:
        return ""


def dossier(nom):
    """Where a model's files are: next to chat/, as the older scripts lay them out."""
    servis, moteur = MODELES[nom]["channels"], MODELES[nom].get("engine")
    if "llm" in servis:
        return CHAT / "models"
    if "translation" in servis:
        return CHAT.parent / "plamo" / "models"
    if "stt" in servis:
        return CHAT.parent / "transcription" / "models"
    return CHAT.parent / "piper" / "voix" if moteur == "piper" else CHAT.parent / str(moteur) / "models"


def installe(nom):
    """Its files are on the machine. Off the machine nothing is looked at: every model counts as there,
    or none where the machine has no engine of its own."""
    if not PILOTE:
        return MOTEURS
    modele, ici = MODELES[nom], dossier(nom)
    if modele.get("files"):
        return all(ici.joinpath(fichier).is_file() for fichier in modele["files"])
    return bool(voix_presentes(nom))


def voix_presentes(nom):
    """The voices of a model that this machine can speak with. Those of Piper are one file each, and a
    machine may have some of them only."""
    voix, ici = MODELES[nom]["voices"], dossier(nom)
    if not PILOTE or MODELES[nom].get("files"):
        return voix if installe(nom) else {}
    return {une: v for une, v in voix.items() if ici.joinpath(v["file"] + ".onnx").is_file()}


def modele_de_voix(voix):
    """The model a voice belongs to: the voice server picks its engine from the voice it is asked for."""
    return next((nom for nom, m in MODELES.items() if voix in m.get("voices", {})), None)


def voix_de_langue(noms, langue):
    """The voice of these models that reads a language here: the default one, or another one when this
    machine does not have it. None: it has no voice for this language."""
    presentes = {voix: v for nom in noms for voix, v in voix_presentes(nom).items()}
    for nom in noms:
        if MODELES[nom].get("default_voices", {}).get(langue) in presentes:
            return MODELES[nom]["default_voices"][langue]
    return next((voix for voix, v in presentes.items() if v["language"] == langue), None)


def voix_presente(voix, langue):
    """(voice, language) to ask the voice server for. Raises, before anything is loaded, when a machine has
    some voices but not the one a request needs. For a host this is work that was not done, not a refusal:
    another machine may have the voice."""
    if not voix and langue:
        defaut = next((m["default_voices"][langue] for m in MODELES.values()
                       if langue in m.get("default_voices", {})), "")
        ici = voix_de_langue([nom for nom, m in MODELES.items() if m.get("voices")], langue)
        if ici and ici != defaut:
            return ici, ""  # the voice server would look for its default one
        voix_presente(defaut, "")
        return voix, langue
    nom = modele_de_voix(voix)
    if nom and voix_presentes(nom) and voix not in voix_presentes(nom):
        raise Erreur(503, "service_unavailable", f"{CANAUX['tts']['name']}: the voice « {voix} » is not on the machine")
    return voix, langue


def modele_du_service(canal):
    """Model a channel's service holds or would load, read where the older scripts write it."""
    if PILOTE and canal == "llm":
        return nom_du_fichier(fichier_discussion())  # None: a file the catalogue does not know
    if PILOTE and canal == "tts":
        return modele_de_voix(voix_reglee()) or CANAUX[canal]["default"]
    return CANAUX[canal]["default"]


def modele_regle(canal):
    """Model a channel's engine loads when it starts: the one chosen, or the default one when none was;
    None for a file the catalogue does not know."""
    return modele_du_service(canal) or (CANAUX[canal]["default"] if not fichier_discussion() else None)


def modele_actif(canal):
    """Model that a request naming only the channel gets."""
    nom = modele_du_service(canal)
    return MODELE_PAR_DEFAUT if canal == "llm" and (not nom or nom in LOURDS) else nom


def lourd_charge():
    """Un gros modèle de discussion occupe la mémoire."""
    lourds = {MODELES_DISCUSSION[nom] for nom in LOURDS}
    return fichier_discussion() in lourds and pret("discussion")


def attendre(role, noter=True):
    """Waits for an engine that has just been started, and notes how long its model takes on this machine."""
    depart = time.monotonic()
    limite = depart + DELAI_CHARGEMENT
    while not pret(role):
        if time.monotonic() > limite:
            raise Erreur(503, "model_loading", f"{titre(role)}: its model takes too long to load")
        mort = None if SYSTEMD or not LANCEUR else LANCEUR.failed(UNITES[role])
        if mort:  # no need to wait for an engine that is gone
            raise panne_systeme(role, mort)
        time.sleep(0.2)
    nom = modele_regle(CANAL[role])
    if nom and noter:
        mesures().loaded(nom, time.monotonic() - depart)


def panne_systeme(role, erreur):
    return Erreur(503, "service_unavailable", f"{titre(role)}: its model cannot be loaded ({erreur})")


@contextmanager
def utiliser(role):
    """Garde la transcription ou la voix en mémoire le temps d'une demande, en les
    rechargeant à la place d'un gros modèle si besoin."""
    if not PILOTE:
        yield
        return
    while True:
        with ETAT:
            while BASCULE:
                ETAT.wait()
            EN_COURS[role] += 1
        if pret(role):
            break
        with ETAT:
            EN_COURS[role] -= 1
            ETAT.notify_all()
        with VERROU_TEXTE:  # attend la fin d'une réponse du gros modèle
            ramener(role)
    try:
        yield
    finally:
        with ETAT:
            EN_COURS[role] -= 1
            ETAT.notify_all()


def ramener(role):
    """Charge la transcription ou la voix, en déchargeant le modèle de texte s'il n'y a pas
    la place pour les deux. Sous VERROU_TEXTE."""
    ouvert(CANAL[role])  # closed while this request waited for its turn
    if pret(role):
        return
    besoin = COMBO_MO[role] + MARGE_MO
    try:
        if SYSTEMD and (lourd_charge() or memoire_libre() < besoin):
            # Le modèle de texte se rechargera à sa prochaine demande.
            for texte in TEXTES:
                if pret(texte) and not verrouille(texte):
                    systemctl("stop", UNITES[texte])
        elif not SYSTEMD:
            faire_place(role, besoin)
        libre = memoire_libre()
        tenus = sum(occupe(texte) for texte in TEXTES if tenu(texte))
        if libre < besoin or SYSTEMD and tenus and lourd_charge():
            if tenus:  # a locked text model stays: the refusal says so, with the figures
                raise refus("model_locked" if besoin <= libre + tenus else "insufficient_memory",
                            modele_actif(CANAL[role]), besoin, f"{libre} MB are free")
            raise Erreur(503, "insufficient_memory",
                         f"{titre(role)} needs {besoin} MB to load: {libre} MB are free.")
        systemctl("start", UNITES[role])
    except (subprocess.SubprocessError, OSError) as erreur:
        raise panne_systeme(role, erreur) from None
    attendre(role)


def faire_place(role, besoin):
    """Where the gateway holds the engines, as many models stay loaded as the memory takes. When one more
    needs room, those that are not locked leave one by one until there is enough: the ones kept warm last,
    and first the quickest to load again on this machine. Under VERROU_TEXTE."""
    def cout(autre):
        nom = modele_du_service(CANAL[autre]) or modele_actif(CANAL[autre])
        return etats()[CANAL[autre]]["warm"], mesures().load_s(nom, poids(nom)) or MODELES[nom]["memory_mb"] / 100

    partants = [autre for autre in UNITES if autre != role and pret(autre) and not verrouille(autre)]
    if memoire_libre() >= besoin or not partants:
        return
    with sans_demande():
        for autre in sorted(partants, key=cout):
            if memoire_libre() >= besoin:
                break
            systemctl("stop", UNITES[autre])


def poids(nom):
    """Bytes of a model's files on this machine."""
    try:
        return sum(dossier(nom).joinpath(fichier).stat().st_size for fichier in MODELES[nom].get("files", ()))
    except OSError:
        return 0


@contextmanager
def sans_demande():
    """Once the requests in progress on the transcription and the voice are over, and no other comes in."""
    global BASCULE
    with ETAT:
        BASCULE = True
        while any(EN_COURS.values()):
            ETAT.wait()
    try:
        yield
    finally:
        with ETAT:
            BASCULE = False
            ETAT.notify_all()


def liberer_pour_un_gros_modele():
    """Arrête le traducteur, la transcription et la voix, une fois leurs demandes finies.
    A locked channel stays: place_pour() did not count on its memory."""
    with sans_demande():
        for role in ("traduction", "transcription", "voix"):
            if not verrouille(role):
                systemctl("stop", UNITES[role])


def nom_du_fichier(fichier):
    return next((nom for nom, m in CATALOGUE.items() if m["fichier"] == fichier), None)


def pic_de(role, fichier):
    """Mémoire qu'il faut pour charger ce modèle ; un fichier hors fiche compte comme le plus gros."""
    if role == "traduction":
        return CATALOGUE[MODELE_TRADUCTION]["pic_mo"]
    nom = nom_du_fichier(fichier)
    return CATALOGUE[nom]["pic_mo"] if nom else max(m["pic_mo"] for m in CATALOGUE.values())


def occupe(role):
    """Mémoire que rendrait l'arrêt de ce service, d'après la fiche."""
    if role in COMBO_MO:
        return COMBO_MO[role] if pret(role) else 0
    if not pret(role):
        return 0
    return pic_de(role, fichier_discussion()) if role == "discussion" else CATALOGUE[MODELE_TRADUCTION]["pic_mo"]


def place_pour(role, fichier):
    """« avec » la transcription et la voix, « seul » sans elles, ou une erreur claire
    plutôt que de saturer la mémoire et figer la machine."""
    autre = "discussion" if role == "traduction" else "traduction"
    besoin = pic_de(role, fichier) + MARGE_MO
    # What stopping each of the others would give back: nothing from a locked channel.
    rendu = {service: 0 if verrouille(service) else occupe(service) for service in (autre, *COMBO_MO)}
    libre = memoire_libre() + rendu[autre] + (occupe(role) if role == "discussion" else 0)
    # La transcription revient avec un modèle léger ; la voix attend qu'on la demande.
    manque = 0 if pret("transcription") else COMBO_MO["transcription"]
    if besoin + manque <= libre:
        return "avec"
    possible = libre + sum(rendu[service] for service in COMBO_MO)
    if besoin <= possible:
        return "seul"
    nom = nom_du_fichier(fichier) if role == "discussion" else MODELE_TRADUCTION
    tenus = sum(occupe(service) for service in rendu if tenu(service))
    if tenus:  # « model_locked » when the locks alone stand in the way
        raise refus("model_locked" if besoin <= possible + tenus else "insufficient_memory",
                    nom or fichier, besoin, f"{possible} MB can be freed",
                    "" if besoin <= possible + tenus else "Choose a smaller model.")
    raise Erreur(503, "insufficient_memory",
                 f"{nom or fichier} needs {besoin} MB: {possible} MB can be freed. Choose a smaller model.")


def preparer(role, fichier=None):
    """Charge le modèle de texte demandé et décharge ce qui ne tient pas avec lui.
    À appeler sous VERROU_TEXTE."""
    ouvert(CANAL[role])
    if not PILOTE:
        return
    lourds = {MODELES_DISCUSSION[nom] for nom in LOURDS}
    if role == "discussion" and not fichier and fichier_discussion() in lourds:
        fichier = MODELES_DISCUSSION[MODELE_PAR_DEFAUT]
    autre = "discussion" if role == "traduction" else "traduction"
    changer = bool(fichier) and fichier != fichier_discussion()
    try:
        if changer and not CHAT.joinpath("models", fichier).is_file():
            raise Erreur(404, "model_not_found", "this model is not on the machine")
        if changer or not pret(role):
            # Changing a text model stops the one it replaces, and under systemd starting one stops the other.
            bloque = autre if SYSTEMD and tenu(autre) else role if (
                changer and verrouille(role) and fichier != MODELES_DISCUSSION[modele_actif("llm")]) else None
            if bloque:
                voulu, canal = fichier or fichier_discussion(), CANAL[bloque]
                nom = (nom_du_fichier(voulu) or voulu) if role == "discussion" else MODELE_TRADUCTION
                raise refus("model_locked", nom, pic_de(role, voulu) + MARGE_MO, f"{memoire_libre()} MB are free",
                            f"{CANAUX[canal]['name']} is locked on {modele_actif(canal)}, and this machine holds "
                            "one text model at a time: unlock it first.")
            place = place_pour(role, fichier or fichier_discussion())
            if not SYSTEMD:
                if changer and pret(role):
                    systemctl("stop", UNITES[role])
                faire_place(role, pic_de(role, fichier or fichier_discussion()) + MARGE_MO)
            elif place == "seul":
                liberer_pour_un_gros_modele()
            else:
                systemctl("stop", UNITES[autre])
                if not pret("transcription"):  # après un gros modèle ; la voix attend qu'on la demande
                    systemctl("start", UNITES["transcription"])
            if changer:
                CHAT.joinpath("chat.env").write_text(f"MODELE={fichier}\n", encoding="utf-8")
            systemctl("restart" if changer else "start", UNITES[role])
            attendre(role)
        elif SYSTEMD and pret(autre) and not verrouille(autre):  # allumé à la main : le décharger rend sa mémoire
            systemctl("stop", UNITES[autre])
    except (subprocess.SubprocessError, OSError) as erreur:
        raise panne_systeme(role, erreur) from None


# ---------------------------------------------------------------- locked and warm channels

def nomme(canal):
    """A channel as the messages name it, with the memory of its active model: « Chat (1500 MB) »."""
    return f"{CANAUX[canal]['name']} ({MODELES[modele_actif(canal)]['memory_mb']} MB)"


def enumere(noms):
    return ", ".join(noms[:-1]) + " and " + noms[-1] if len(noms) > 1 else noms[0]


def refus(code, nom, besoin, libre, conseil=""):
    """A refusal about memory or locks, with its figures: the model, what it needs, what is free
    and what is locked (docs/spec-v2.md)."""
    tenus = [nomme(canal) for canal in CANAUX if tenu(ROLE[canal])]
    verrous = f" and {enumere(tenus)} {'is' if len(tenus) == 1 else 'are'} locked" if tenus else ""
    conseil = conseil or ("Unload a model or choose a smaller one." if code != "model_locked" else
                          f"Unlock {'it' if len(tenus) == 1 else 'one of them'} or choose a smaller model.")
    return Erreur(503, code, f"{nom} needs {besoin} MB: {libre}{verrous}. {conseil}")


def charge(canal):
    """The channel's active model is in memory. Only known where the gateway pilots the services."""
    return PILOTE and pret(ROLE[canal]) and modele_du_service(canal) == modele_actif(canal)


def fiche_canal(canal):
    """A channel as /v1/capabilities gives it; None when the machine has none of its models and no
    connection serves it."""
    modeles = [nom for nom, m in MODELES.items() if canal in m["channels"] and installe(nom)]
    lie = connecte(canal)
    if ailleurs().all():
        modeles += [nom for nom in (nom_relie((connexion, modele["id"])) for connexion, modele, _
                                    in ailleurs().listed(canal)) if nom not in modeles]
        if lie and nom_relie(lie) not in modeles:  # its program does not answer now: the channel's model all the same
            modeles.append(nom_relie(lie))
    if modeles:
        return {"name": CANAUX[canal]["name"], "model": nom_relie(lie) if lie else modele_actif(canal),
                "models": modeles, "streaming": CANAUX[canal]["streaming"],
                "loaded": ailleurs().loaded(*lie) if lie else charge(canal), **({"sessions": True} if canal == "stt" else {}),
                # Neither applies while another program holds the model.
                **{cle: etats()[canal][cle] and not lie for cle in ("locked", "warm")},
                **({"off": True} if ferme(canal) else {}),
                **(tenue(canal) if PILOTE and ROLE[canal] in UNITES and installe(modele_du_service(canal) or modele_actif(canal)) else {})}


def fiche_a_faire(canal):
    """A channel of what takes long to make, served by connections alone; None when none does."""
    modeles = [nom_relie((connexion, modele["id"])) for connexion, modele, _ in connexions().listed(canal)]
    if modeles:
        return {"name": jobs.CHANNELS[canal], "model": modeles[0], "models": modeles, "streaming": "job",
                "loaded": False, "locked": False, "warm": False}


def tenue(canal):
    """More about a channel whose engine this gateway starts and stops itself (« managed »): is that engine
    running, also while a connection serves the channel; the memory it holds, where the system says it."""
    unite = UNITES[ROLE[canal]]
    memoire = LANCEUR.memory(unite) if LANCEUR and not SYSTEMD else None
    nom = modele_actif(canal)
    temps, mesure = mesures().load_s(nom, poids(nom)), mesures().of(nom)
    eveille = {}
    if etats()[canal].get("awake"):
        eveille = {"awake": True, "memory_pinned_mb": LANCEUR.pinned(unite) if LANCEUR and not SYSTEMD else 0}
    return {"managed": True, "running": pret(ROLE[canal]), **eveille, **({"load_s": temps} if temps else {}),
            **({"measured": mesure} if mesure else {}), **({"memory_used_mb": memoire} if memoire else {}),
            **({"voice": voix_reglee() or next(iter(MODELES[modele_actif(canal)]["voices"]))} if canal == "tts" else {})}


def commander(canal, voulu):
    """What the administration page asks of a channel's own engine: `loaded` true or false, `restart`,
    another of the machine's models (`model`, with a `voice` for the speech). Under VERROU_TEXTE."""
    role, titre = ROLE[canal], CANAUX[canal]["name"]
    if not (PILOTE and role in UNITES):
        raise Erreur(409, "not_managed", f"this gateway does not start or stop the engine of {titre}")
    nom, charger_ensuite = voulu.get("model"), voulu.get("loaded") or voulu.get("restart")
    lie = None if nom else connecte(canal)
    if lie and charger_ensuite:
        raise Erreur(409, "connected_model", f"{titre} is served by {nom_relie(lie)}, a model of {lie[0]['name']}: "
                                             "this machine's own engine is not in use")
    if verrouille(role) and (nom or voulu.get("loaded") is False):
        raise Erreur(409, "channel_locked", f"{titre} is locked: unlock it before "
                                            f"{'changing its model' if nom else 'stopping it'}.")
    if nom:
        changer_de_modele(canal, nom, voulu.get("voice"))
    try:
        if voulu.get("loaded") is False or voulu.get("restart"):
            with sans_demande():
                systemctl("stop", UNITES[role])
            if not voulu.get("restart"):
                ARRETES.add(canal)  # stopped by hand: warm or not, it stays so until someone needs it
        if charger_ensuite:
            if role in TEXTES:
                preparer(role, (fichier_discussion() or None) if role == "discussion" else None)
            else:
                ramener(role)
    except (subprocess.SubprocessError, OSError) as erreur:
        raise panne_systeme(role, erreur) from None


def changer_de_modele(canal, nom, voix=None):
    """Sets the model (or the voice) the machine's own engine of a channel loads, and loads it if that
    engine is running. The older scripts read and write the same two files."""
    role, modele = ROLE[canal], MODELES[nom]
    if not installe(nom):
        raise Erreur(404, "model_not_found", f"{nom} is not on the machine")
    if canal == "llm":
        if pret(role):
            return preparer(role, modele["files"][0])
        CHAT.joinpath("chat.env").write_text(f"MODELE={modele['files'][0]}\n", encoding="utf-8")
    elif canal == "tts":
        voix = voix or next(iter(modele["voices"]))
        if voix not in modele["voices"]:
            raise Erreur(400, "voice_not_found", f"{nom} has no voice « {voix} »")
        fichier = modele["voices"][voix].get("file")
        if fichier and not dossier(nom).joinpath(fichier + ".onnx").is_file():
            raise Erreur(404, "voice_not_found", f"the voice {voix} is not on the machine")
        CHAT.parent.joinpath("voix").mkdir(exist_ok=True)
        CHAT.parent.joinpath("voix", "voix.env").write_text(f"VOIX={voix}\n", encoding="utf-8")
        if pret(role):
            with sans_demande():
                systemctl("restart", UNITES[role])
            attendre(role)
    elif nom != modele_du_service(canal):
        raise Erreur(400, "model_not_supported", f"the model of {CANAUX[canal]['name']} cannot be changed yet")


def obstacle(canal):
    """What keeps a channel's active model from being loaded without unloading anything, as
    the refusal to give; None when it can be loaded. Under VERROU_TEXTE."""
    role, nom = ROLE[canal], modele_actif(canal)
    if not installe(nom):
        return Erreur(404, "model_not_found", f"{nom} is not on the machine")
    besoin, reste = MODELES[nom]["memory_mb"] + MARGE_MO, memoire_libre()
    libre = f"{reste} MB are free"
    if SYSTEMD and role in TEXTES:
        gene = next((CANAUX[CANAL[texte]]["name"] for texte in TEXTES if pret(texte)), None)
        if gene:  # the other text model, or another chat model: starting this one would stop it
            return refus("insufficient_memory", nom, besoin, libre, f"{gene} is loaded, and this machine "
                         "holds one text model at a time: it has to be unloaded first.")
    elif SYSTEMD and lourd_charge():
        return refus("insufficient_memory", nom, besoin, libre, f"{CANAUX['llm']['name']} holds a model "
                     "that only fits alone: it has to be unloaded first.")
    if besoin > reste:
        return refus("insufficient_memory", nom, besoin, libre)


def charger(canal):
    """Starts a channel's active model, once obstacle() has found nothing against it."""
    role, nom = ROLE[canal], modele_actif(canal)
    try:
        if canal == "llm" and MODELES_DISCUSSION[nom] != fichier_discussion():
            CHAT.joinpath("chat.env").write_text(f"MODELE={MODELES_DISCUSSION[nom]}\n", encoding="utf-8")
        systemctl("start", UNITES[role])
    except (subprocess.SubprocessError, OSError) as erreur:
        raise panne_systeme(role, erreur) from None
    attendre(role)


def consequences(verrous, total):
    """What the locks cost the other channels, in sentences for the administration page: a lock
    is not refused for that, it is explained. Loading a model takes MARGE_MO above its memory,
    as for a request."""
    reste, autres, avertis = memoire_totale() - total, [], []
    texte = next((canal for canal in verrous if ROLE[canal] in TEXTES), None)
    for canal in CANAUX:
        nom = modele_actif(canal)
        if canal in verrous or ferme(canal) or connecte(canal) or not installe(nom) or nom in map(modele_actif, verrous):
            continue
        besoin = MODELES[nom]["memory_mb"] + MARGE_MO
        if SYSTEMD and ROLE[canal] in TEXTES and texte:
            avertis.append(f"{nomme(canal)} cannot be served while {CANAUX[texte]['name']} is locked: "
                           "this machine holds one text model at a time.")
        elif besoin > reste:
            avertis.append(f"{nomme(canal)} cannot be served while {enumere([nomme(v) for v in verrous])} "
                           f"{'is' if len(verrous) == 1 else 'are'} locked: {nom} needs {besoin} MB to load "
                           f"and {reste} MB are left of this machine's {memoire_totale()} MB.")
        else:
            autres.append(canal)
    # Under systemd the two text models never stay together: they count as the larger one.
    besoins = [MODELES[modele_actif(canal)]["memory_mb"] for canal in autres]
    textes = [besoin for canal, besoin in zip(autres, besoins) if ROLE[canal] in TEXTES] if SYSTEMD else []
    if len(autres) > 1 and sum(besoins) - sum(textes) + max(textes, default=0) + MARGE_MO > reste:
        temps = {canal: mesures().load_s(modele_actif(canal), poids(modele_actif(canal))) for canal in autres}
        dits = [f"{CANAUX[canal]['name']} {temps[canal]:g} s" for canal in autres if temps[canal]]
        avertis.append(f"{enumere([nomme(canal) for canal in autres])} no longer fit together in the {reste} MB "
                       "left next to the locked models: each will be loaded when asked and unloaded for the "
                       "others, which adds a loading time to the request"
                       + (f" (here: {enumere(dits)})." if dits else "."))
    return avertis


def peut_epingler(canal):
    """Raises the reason, with its figures, why a channel cannot be « awake » on this machine."""
    nom, titre = modele_actif(canal), CANAUX[canal]["name"]
    if SYSTEMD or not PILOTE or ROLE[canal] not in UNITES:
        raise Erreur(409, "not_managed", f"this gateway does not start the engine of {titre} itself, so it "
                                         "cannot pin its memory")
    besoin, limite = MODELES[nom]["memory_mb"], launcher.pin_limit_mb()
    if limite is None:
        raise Erreur(409, "cannot_pin", "this system does not say how much memory a program may pin: "
                                        f"{titre} can be locked and kept warm, not awake")
    if limite < besoin:
        raise Erreur(409, "cannot_pin", f"{nom} needs {besoin} MB of pinned memory: this machine lets a program "
                                        f"pin {limite} MB (its « memlock » limit). Raise that limit, or keep "
                                        f"{titre} locked and warm.")


def verifier_epingle(canal):
    """Once the engine runs: its model must really be pinned, all of it."""
    nom = modele_actif(canal)
    tenus, attendus = lanceur().pinned(UNITES[ROLE[canal]]), poids(nom) // 1048576
    if tenus < max(1, attendus * 0.9):  # a part of the files is not kept once read
        raise Erreur(409, "cannot_pin", f"the system pinned {tenus} MB of {nom}, whose files take {attendus} MB: "
                                        f"{CANAUX[canal]['name']} stays as it was")


def relancer(canal):
    """Stops then starts a channel's engine, once its requests are over. Under VERROU_TEXTE."""
    try:
        with sans_demande():
            systemctl("restart", UNITES[ROLE[canal]])
    except (subprocess.SubprocessError, OSError) as erreur:
        raise panne_systeme(ROLE[canal], erreur) from None
    attendre(ROLE[canal])


def regler(canal, voulu):
    """regler_etats(), with the engine started again when its channel becomes « awake »: memory is pinned as
    a model loads. Whatever fails, the engine goes back to what it was."""
    if voulu.get("awake") is not True or etats()[canal].get("awake"):
        return regler_etats(canal, voulu)
    if not dict(etats()[canal], **voulu)["locked"]:
        raise Erreur(409, "not_locked", f"only a locked channel can be awake: lock {CANAUX[canal]['name']} too")
    if not connecte(canal):  # else regler_etats() says why
        peut_epingler(canal)
    tournait, relance = pret(ROLE[canal]), []

    def epingler():
        if tournait:
            relance.append(canal)
            relancer(canal)
        elif not charge(canal):  # locked already, but nothing had asked for it since the start
            refuse = obstacle(canal)
            if refuse:
                raise refuse
            charger(canal)
        verifier_epingle(canal)

    A_EPINGLER.add(canal)
    try:
        return regler_etats(canal, voulu, epingler)
    except Erreur:
        A_EPINGLER.discard(canal)
        if relance:
            relancer(canal)
        elif not tournait and not connecte(canal) and pret(ROLE[canal]):
            systemctl("stop", UNITES[ROLE[canal]])
        raise
    finally:
        A_EPINGLER.discard(canal)


def regler_etats(canal, voulu, avant=lambda: None):
    """Sets « locked », « warm » and « awake » of a channel, and returns the warnings. Under VERROU_TEXTE.
    A lock that the memory cannot hold is refused with its figures, and nothing changes.
    « model » in `voulu` makes a connected model the channel's active model; None, the machine's own.
    `avant`: what must succeed before anything is written."""
    pilote, avertis = PILOTE and ROLE[canal] in UNITES, []  # elsewhere the states are only kept and given
    nouveau = {cle: valeur for cle, valeur in dict(etats()[canal], **voulu).items() if valeur is not None}
    if not (nouveau["locked"] and nouveau.get("awake")):  # without its lock a channel is not awake either
        nouveau.pop("awake", None)
    if not nouveau.get("off"):
        nouveau.pop("off", None)
    nouveaux = dict(etats(), **{canal: nouveau})
    lies = {c: connecte(c, nouveaux[c].get("model", "")) for c in CANAUX}
    if lies[canal]:
        if voulu.get("model") and etats()[canal]["locked"] and nouveau["locked"]:
            raise Erreur(409, "channel_locked",
                         f"{CANAUX[canal]['name']} is locked: unlock it before changing its model.")
        if voulu.get("locked") or voulu.get("warm") or voulu.get("awake"):
            raise Erreur(409, "connected_model",
                         f"{CANAUX[canal]['name']} is served by {nom_relie(lies[canal])}, a model of "
                         f"{lies[canal][0]['name']}: MoaWee does not hold it, so it can neither lock it nor "
                         "keep it warm.")
    if voulu.get("locked"):
        verrous = [c for c in CANAUX if nouveaux[c]["locked"] and not lies[c]]
        # A model that serves several channels is in memory once.
        total = sum(MODELES[nom]["memory_mb"] for nom in {modele_actif(c) for c in verrous}) + RESERVE_MO
        if total > memoire_totale():
            avec = [f"{nomme(c)} locked" for c in verrous if c != canal] + [f"{RESERVE_MO} MB kept for the system"]
            raise Erreur(409, "lock_too_large",
                         f"{modele_actif(canal)} needs {MODELES[modele_actif(canal)]['memory_mb']} MB: with "
                         f"{enumere(avec)}, that is {total} MB and this machine has {memoire_totale()} MB. "
                         "Unlock a channel or choose a smaller model.")
        if pilote and not charge(canal):
            refuse = obstacle(canal)
            if refuse:
                raise refuse
            charger(canal)
        avertis = consequences(verrous, total) if PILOTE else []
    avant()
    try:
        ecrire_etats(nouveaux)
    except OSError as erreur:
        raise Erreur(500, "state_not_saved", f"the state file {FICHIER_ETAT} cannot be written ({erreur})") from None
    if voulu.get("warm") and pilote and not charge(canal):  # now rather than at the next look
        try:
            refuse = obstacle(canal)
            if refuse:
                raise refuse
            charger(canal)
        except Erreur as erreur:
            avertis.append(f"{CANAUX[canal]['name']} is kept warm but is not loaded now: {erreur.message}")
    return avertis


def rechauffer():
    """Loads again each warm channel found unloaded, when nothing has to be unloaded for it.
    Takes the lock of the requests: a reload never races one."""
    if not PILOTE:
        return
    with VERROU_TEXTE:
        for canal in CANAUX:
            if not (etats()[canal]["warm"] or etats()[canal].get("awake")) or ferme(canal) or connecte(canal) or ROLE[canal] not in UNITES:
                continue
            if charge(canal):
                ARRETES.discard(canal)
                continue
            if canal in ARRETES or time.monotonic() < ECHECS.get(canal, 0) or obstacle(canal):
                continue
            try:
                charger(canal)
            except Erreur as erreur:  # a service that does not come up must not hold the requests every 30 s
                ECHECS[canal] = time.monotonic() + PAUSE_ECHEC
                print(f"failed: warm reload of {canal}: {erreur.message}", flush=True)


def reveiller():
    """Gives a little work to each « awake » channel that nobody has used for REVEIL seconds, so that its first
    answer after hours does not wait for a processor and a memory that rest. Never in the way of a request."""
    for canal in CANAUX:
        role = ROLE[canal]
        if not (PILOTE and etats()[canal].get("awake")) or ferme(canal) or time.monotonic() - SERVIS.get(role, -REVEIL) < REVEIL:
            continue
        if not VERROU_TEXTE.acquire(blocking=False):
            continue  # someone is served or a model is loading: at the next look
        try:
            if EN_COURS.get(role) or connecte(canal) or not charge(canal):
                continue
            if canal == "stt":
                transcrire(live.Passage(0, bytes(32000), 0, 1, 0).wav(16000), "", False)
            elif canal == "tts":
                synthetiser("Hello.", "wav")
            else:
                ecrire(role, dict(demande_traduction("Hello.", "en") if canal == "translation" else
                                  {"messages": [{"role": "user", "content": "Hello."}]}, max_tokens=1), None)
        except Erreur as erreur:
            print(f"failed: waking {canal}: {erreur.message}", flush=True)
        finally:
            VERROU_TEXTE.release()


def veiller():
    """Daemon thread: the warm channels are loaded at start, then looked at every VEILLE seconds."""
    try:  # once in the life of the machine, and before any engine reads the same disk
        mesures().read_storage(dossier(nom).joinpath(fichier) for nom, m in MODELES.items() for fichier in m.get("files", ()))
    except OSError as erreur:
        print(f"failed: speed of the disk: {erreur}", flush=True)
    while True:
        try:
            rechauffer()
            reveiller()
        except Exception as erreur:  # the watch outlives whatever a look runs into
            print(f"failed: warm reload: {type(erreur).__name__}: {erreur}", flush=True)
        time.sleep(VEILLE)


def generer(role, demande, sur_morceau=None):
    """Fait écrire un modèle de texte ; rend (texte, coupé). `sur_morceau` reçoit le flux."""
    lie = servi(CANAL[role])
    if lie:  # another program writes: nothing of the machine's own is loaded or unloaded for it
        return ecrire(lie[0], dict(demande, model=lie[1]), sur_morceau)
    with VERROU_TEXTE:
        preparer(role)
        return ecrire(role, demande, sur_morceau)


def rate(source, message):
    """An answer that failed on the way: a service's, or a connected program's, named as the spec says."""
    if isinstance(source, dict):
        return connections.Error(502, "upstream_error", f"{source['name']}: {message}", "upstream_error")
    return Erreur(502, "service_error", f"{source} : {message}")


def ecrire(role, demande, sur_morceau):
    """`role`: the service that writes, or the connection whose program does."""
    reponse = appeler(role, "/v1/chat/completions", dict(demande, stream=bool(sur_morceau)))
    if not sur_morceau:
        return incompris(role, reponse, lambda recu: (recu["choices"][0]["message"]["content"].strip(),
                                                      recu["choices"][0].get("finish_reason") == "length"))
    morceaux, fin = [], None
    with reponse:  # si le client part, la fermeture arrête aussi le calcul
        lignes = iter(reponse)
        while True:
            try:
                ligne = next(lignes, None)
            except OSError as erreur:
                raise panne(role, erreur) from None
            if ligne is None:
                break
            if not ligne.startswith(b"data:"):
                continue
            donnee = ligne[5:].strip()
            if donnee == b"[DONE]":
                break
            donnee = json.loads(donnee)
            if "error" in donnee:
                erreur = donnee["error"]  # a connected program may say it in one string
                raise rate(role, str(erreur) if isinstance(role, dict) and not isinstance(erreur, dict)
                           else erreur.get("message", "it failed"))
            for choix in donnee.get("choices", []):
                fin = choix.get("finish_reason") or fin
                morceau = choix.get("delta", {}).get("content")
                if morceau:
                    morceaux.append(morceau)
                    sur_morceau(morceau)
    if fin is None:  # flux interrompu : ne pas faire passer un texte partiel pour complet
        raise rate(role, "its answer stopped before the end" if isinstance(role, dict) else "its answer stopped before the end")
    return "".join(morceaux).strip(), fin == "length"


# ---------------------------------------------------------------- découpage en phrases

FIN_PHRASE = re.compile(r"[.!?…]+[»”\")\]]*\s+|[。！？]+|\n+")
ABREGES = {"m.", "mm.", "mme.", "mr.", "mrs.", "dr.", "st.", "av.", "pg.", "etc."}


def couper(tampon):
    """Sépare les phrases complètes du reste ; « M. » ou « 1. » ne terminent pas une phrase."""
    phrases, debut = [], 0
    for fin in FIN_PHRASE.finditer(tampon):
        phrase = tampon[debut:fin.end()].strip()
        if not phrase:
            debut = fin.end()
        elif "\n" in fin.group() or fin.group()[0] in "。！？" or (
                len(phrase) > 2 and phrase.lower().split()[-1] not in ABREGES):
            phrases.append(phrase)
            debut = fin.end()
    return phrases, tampon[debut:]


def prononcable(texte):
    return any(c.isalnum() for c in texte)


# ---------------------------------------------------------------- lecture des demandes

def modele_de(modele, attendu):
    """Rôle, langue et fichier d'un nom de modèle : « traduction:en » -> (traduction, en, None).

    Le fichier n'est donné que pour un modèle de discussion nommé ; « discussion » seul
    garde celui qui est choisi sur la machine.
    """
    nom, _, langue = str(modele or attendu).strip().lower().partition(":")
    fichier = MODELES_DISCUSSION.get(nom)
    role = "discussion" if fichier else "traduction" if nom == MODELE_TRADUCTION else ALIAS.get(nom, nom)
    if role not in CANAL:  # a channel without a route has its role too: it is refused below, not unknown
        raise Erreur(404, "model_not_found", f"unknown model: {modele}")
    permis = ("discussion", "traduction") if attendu == "discussion" else (attendu,)
    if role not in permis or (langue and role != "traduction"):
        raise Erreur(400, "model_not_supported", f"the model « {modele} » does not serve this route")
    return role, langue, fichier


def relie(modele, attendu, voix="", langue=""):
    """relie_a(), for a request: a channel that its owner closed is refused here, by any name."""
    lie = relie_a(modele, attendu, voix, langue)
    if any(ferme(canal) for canal in CANAUX):
        ouvert(CANAL[lie[2] if lie else modele_de(modele, attendu)[0]])
    return lie


def relie_a(modele, attendu, voix="", langue=""):
    """What another program serves of a request, as (connection, its model's name, role, language):
    « model » names a connected model, or a channel whose active model is one. None: the machine's own.
    `voix`, `langue`: see connecte()."""
    relies = ailleurs()
    if not relies.all() and MOTEURS:
        return None
    nom = str(modele or "").strip()
    ici = nom.lower() in MODELES and installe(nom.lower())  # a catalogue model may be on a node only
    trouve = None if ici else relies.find(nom, voix, langue)
    if trouve:
        permis = ("llm", "translation") if attendu == "discussion" else (CANAL[attendu],)
        if not set(permis) & set(relies.channels_of(*trouve)):
            raise Erreur(400, "model_not_supported", f"model « {modele} » does not serve this route")
        # Some programs answer an unknown name with whichever model they have in memory: a typo
        # would be served by another model without a word. The program's own list decides.
        if not relies.lists(*trouve):
            raise Erreur(404, "model_not_found", f"{trouve[0]['name']} has no model « {trouve[1]} »")
        return (*trouve, attendu, "")
    role, cible, _ = modele_de(modele, attendu)
    nomme_ici = nom.lower().partition(":")[0]
    if nomme_ici in MODELES:
        lie = reseau().placed(nomme_ici, voix, langue)
    else:
        lie = servi(CANAL[role], voix, langue)
    if lie:
        return (*lie, role, cible)
    if not MOTEURS:
        raise Erreur(503, "service_unavailable", f"nothing serves {CANAUX[CANAL[role]]['name']} on this machine: "
                     "connect a program to it from the administration page")
    return None


def modele_a_relier(canal, nom):
    """The connected model an administrator makes a channel's active model, as the state file keeps it.
    Its program is asked when its last list does not have the model."""
    relies = ailleurs()
    trouve = relies.find(nom) if isinstance(nom, str) else None
    if not trouve:
        if isinstance(nom, str) and "/" in nom:
            raise Erreur(404, "model_not_found", f"no connection of this machine gives « {nom} »")
        raise Erreur(400, "invalid_body", "« model » takes one of this machine's models, such as lfm3-1.7b, a connected "
                     "one, such as lmstudio/gemma-4-e4b, or null to leave a connected one")
    if not relies.lists(*trouve):
        raise Erreur(404, "model_not_found", f"{trouve[0]['name']} has no model « {trouve[1]} »")
    if canal not in relies.channels_of(*trouve):
        raise Erreur(400, "model_not_supported", f"« {nom_relie(trouve)} » does not serve {CANAUX[canal]['name']}: "
                     "the « channels » and « models » of its connection say what it may serve")
    return nom_relie(trouve)


def langue_traduction(langue, modele=None):
    """`modele`: the connected model that translates, when one does."""
    langue = langue.strip().lower()
    if not langue:
        raise Erreur(400, "missing_language", "no target language: choose a model such as « translation:en »")
    if not plamo(modele):  # a general model has no closed list: any language code
        if not re.fullmatch(r"[a-z]{2,3}(-[a-z0-9]{2,8})*", langue):
            raise Erreur(400, "unsupported_language", f"« {langue} » is not a language code such as en or zh-hant")
        return langue
    if langue not in LANGUES_TRADUCTION:
        raise Erreur(400, "unsupported_language", f"the translation model does not know « {langue} »")
    return langue


def voix_voulue(voix, langue):
    """What a request asks for: a voice, or else a language (« fr » for « fr-FR »), or neither. The names of
    OpenAI's voices are none of ours."""
    if voix and voix.lower() not in VOIX_OPENAI:
        return voix, ""
    return "", (langue or "").strip().lower().split("-")[0]


def voix_et_langue(voix, langue):
    """Choisit entre un nom de voix et la voix d'une langue, sans repli muet sur le français."""
    voix, langue = voix_voulue(voix, langue)
    if langue and langue not in LANGUES_VOIX:
        raise Erreur(400, "unsupported_language", f"no voice speaks « {langue} »")
    return voix, langue


def voix_du_modele(nom, voix, langue):
    """A request that names a voice model speaks with one of its voices: the voice server
    picks its engine from the voice it is asked for."""
    modele = MODELES[nom]
    if voix:
        if voix not in modele["voices"]:
            raise Erreur(400, "voice_not_found", f"model « {nom} » has no voice « {voix} »")
        return voix, ""
    if langue:
        voix = voix_de_langue([nom], langue) or modele.get("default_voices", {}).get(langue) or next(
            (v for v, d in modele["voices"].items() if d["language"] == langue), None)
        if not voix:
            raise Erreur(400, "unsupported_language", f"model « {nom} » has no voice for « {langue} »")
        return voix, ""
    # Without a voice, the voice server speaks with the one chosen on the machine.
    return ("" if nom == modele_actif("tts") else next(iter(modele["voices"]))), ""


def vrai(valeur):
    return str(valeur or "").strip().lower() in ("1", "true", "oui", "yes")


def lire_formulaire(type_contenu, corps):
    """Champs d'un multipart/form-data, sans recopier l'audio plus que nécessaire."""
    entete = Message()
    entete["Content-Type"] = type_contenu
    separateur = entete.get_boundary()
    if entete.get_content_type() != "multipart/form-data" or not separateur:
        raise Erreur(400, "invalid_body", "expected: multipart/form-data")
    champs = {}
    for partie in (b"\r\n" + corps).split(b"\r\n--" + separateur.encode())[1:]:
        if partie.startswith(b"--"):
            break
        lignes, trouve, contenu = partie.partition(b"\r\n\r\n")
        if not trouve:
            raise Erreur(400, "invalid_body", "unreadable form")
        lignes = BytesParser(policy=HTTP).parsebytes(lignes.lstrip() + b"\r\n\r\n")
        nom = lignes.get_param("name", header="content-disposition")
        if nom == "file":
            champs[nom], champs[NOM_DU_FICHIER] = contenu, lignes.get_filename() or ""
        elif nom:
            try:
                champs[str(nom)] = contenu.decode("utf-8").strip()
            except UnicodeDecodeError:
                raise Erreur(400, "invalid_body", f"the field « {nom} » cannot be read") from None
    return champs


def texte_de(message):
    """Texte d'un message OpenAI, dont le contenu est une chaîne ou une liste de parties."""
    contenu = message.get("content")
    if isinstance(contenu, list):
        contenu = "\n".join(str(p.get("text", "")) for p in contenu
                            if isinstance(p, dict) and p.get("type") == "text")
    return str(contenu or "")


# ---------------------------------------------------------------- plusieurs étapes en un appel

class Demande:
    """Les champs de /v1/pipeline, vérifiés avant de lancer le moindre calcul."""

    def __init__(self, champs):
        self.audio, self.nom_audio = champs.get("file"), champs.get(NOM_DU_FICHIER, "")
        self.texte = champs.get("text", "")
        if bool(self.audio) == bool(self.texte):
            raise Erreur(400, "missing_input", "give either « file » or « text »")
        if len(self.texte) > MAX_TEXTE:
            raise Erreur(413, "text_too_long", f"« text » is longer than {MAX_TEXTE} characters")
        self.langue = champs.get("language", "")
        self.clean = vrai(champs.get("clean"))
        self.consigne = champs.get("prompt", "")
        self.cible = langue_traduction(champs["translate_to"], traducteur()) if champs.get("translate_to") else ""
        parler = champs.get("speak", "")
        self.parler = parler.lower() not in ("", "0", "false", "non", "no")
        if self.parler:
            langue = self.cible or ("" if self.langue == "auto" else self.langue)
            self.voix = ("" if vrai(parler) else parler, langue)
            if not connecte("tts"):  # another program has its own names of voices, and no list of languages
                voix_et_langue(*self.voix)


def enchainer(demande, emettre, flux):
    """Transcrit, applique la consigne, traduit, puis lit, selon ce qui est demandé.

    `emettre(evenement, **donnees)` reçoit chaque étape. En flux, la voix se calcule dans un
    second fil : une phrase est lue dès qu'elle est écrite, pendant que la suite s'écrit.
    """
    temps, debut = {}, time.perf_counter()

    def mesurer(nom, depuis):
        temps[nom] = round(temps.get(nom, 0) + time.perf_counter() - depuis, 2)

    texte = demande.texte
    if demande.audio:
        texte = refaire(lambda: entendre(demande.audio, demande.nom_audio, demande.langue, demande.clean))
        mesurer("transcription", debut)
        emettre("transcript.text.done", text=texte)

    arret = threading.Event()
    lecture = ThreadPoolExecutor(max_workers=1)
    lectures, reste, ecrit = [], "", False

    def dire(phrase):
        if arret.is_set() or not prononcable(phrase):
            return
        depuis = time.perf_counter()
        audio = refaire(lambda: prononcer(phrase, *demande.voix))
        mesurer("voix", depuis)
        emettre("speech.audio.delta", audio=base64.b64encode(audio).decode())

    def morceau(delta):
        nonlocal reste, ecrit
        ecrit = True
        emettre("result.delta", delta=delta)
        if demande.parler:
            phrases, reste = couper(reste + delta)
            lectures.extend(lecture.submit(dire, phrase) for phrase in phrases)

    etapes = []
    if demande.consigne:
        etapes.append(("post_traitement", "discussion",
                       lambda t: demande_discussion(demande.consigne, t)))
    if demande.cible:
        etapes.append(("traduction", "traduction",
                       lambda t: traduire(t, demande.cible)))
    resultat, coupe = texte, False
    try:
        if prononcable(texte):  # un silence ne doit pas faire inventer une réponse
            for rang, (nom, role, preparer) in enumerate(etapes, 1):
                depuis = time.perf_counter()
                # Seule la dernière étape part en flux : les autres ne sont pas le résultat.
                suivre = morceau if flux and rang == len(etapes) else None
                resultat, tronque = refaire(lambda: generer(role, preparer(resultat), suivre), lambda: not ecrit)
                coupe = coupe or tronque
                mesurer(nom, depuis)
        if etapes:
            emettre("result.done", text=resultat, **({"truncated": True} if coupe else {}))
        if demande.parler:
            if not flux:
                dire(resultat)
            else:
                phrases, reste = couper(reste if lectures or reste else resultat)
                for phrase in phrases + [reste]:
                    lectures.append(lecture.submit(dire, phrase))
                for attente in lectures:
                    attente.result()
    finally:
        arret.set()
        lecture.shutdown(wait=True)
    temps["total"] = round(time.perf_counter() - debut, 2)
    emettre("pipeline.done", timing=temps)


# ---------------------------------------------------------------- serveur

def ouverts(canaux):
    """The channels a model serves, without those that are closed. A model may have none left: it stays in
    the list, for a host that put it on this machine."""
    return [canal for canal in canaux if not ferme(canal)]


def liste_modeles():
    # Les modèles réels. Les rôles (« discussion », « traduction:en »…) restent acceptés.
    # « lourd » : chargé seul, il arrête la transcription et la voix le temps de servir.
    # The machine's own, or none; a role only where something serves it: a new machine may have one engine only.
    noms = [role for role in ("transcription", "voix") if not ferme(CANAL[role]) and fiche_canal(CANAL[role])] if MOTEURS else []
    noms += [MODELE_TRADUCTION] if MOTEURS and installe(MODELE_TRADUCTION) else []
    noms += [nom for nom in MODELES_DISCUSSION if installe(nom)]
    # Version 2: the models of the other channels, after the entries of version 1.
    noms += [nom for nom in MODELES if nom not in CATALOGUE and installe(nom)]
    ici = {nom for nom in noms if nom not in MODELES or installe(nom)}  # a node may have the others
    lies = {canal: connecte(canal) for canal in CANAUX}
    actifs = {canal: nom_relie(lie) if lie else modele_actif(canal) for canal, lie in lies.items()}
    charges = {modele_du_service(canal) for canal in CANAUX if PILOTE and pret(ROLE[canal])}

    offerts = connexions().listed() if connexions().all() else ()
    for canal in jobs.CHANNELS:  # what takes long to make: the first model a connection gives
        actifs.setdefault(canal, next((nom_relie((c, m["id"])) for c, m, canaux in offerts if canal in canaux), None))

    def fiche(nom):
        if nom not in MODELES:  # « transcription » and « voix » stay as version 1 gave them
            return {}
        modele, seul, place = MODELES[nom], est_lourd(nom), reseau().placed(nom)
        actif = [c for c in modele["channels"] if actifs[c] == nom]
        # The names of version 1, with their values, then those of version 2.
        return {"role": role_de(nom), "memoire_mo": modele["memory_mb"], **({"lourd": True} if seul else {}),
                "channels": ouverts(modele["channels"]), "memory_mb": modele["memory_mb"],
                "installed": installe(nom), "active": actif,
                "loaded": ailleurs().loaded(*place) if place else nom in charges, "exclusive": seul,
                # The states of the channels it is the active model of.
                **({cle: any(etats()[c][cle] for c in actif) for cle in ("locked", "warm")} if actif else {}),
                **({"measured": mesures().of(nom)} if mesures().of(nom) else {}),
                **({"languages": modele["languages"]} if "languages" in modele else {}),
                **({"voices": {voix: {"language": v["language"]} for voix, v in
                               (voix_presentes(nom) or modele["voices"]).items()}}
                   if "voices" in modele else {})}
    # Then the models of the connections, as their programs last listed them. Their memory is the
    # other program's: MoaWee neither counts nor unloads it.
    relies = [dict({"id": nom_relie((connexion, modele["id"])), "object": "model", "created": 0,
                    "owned_by": connexion["id"], "connection": connexion["id"],
                    "memory_mb": None, "installed": True} if "card" not in modele else dict(modele["card"]),
                   channels=ouverts(canaux),
                   active=[c for c in canaux if actifs[c] == nom_relie((connexion, modele["id"]))],
                   **({"voices": modele["voices"]} if modele.get("voices") else {}),
                   **({"loaded": modele["loaded"]} if modele["loaded"] is not None else {}))
              for connexion, modele, canaux in (ailleurs().listed() if ailleurs().all() else ())
              if nom_relie((connexion, modele["id"])) not in ici
              # A node's: such a job cannot be passed on to it yet, so it is not offered here.
              and not (connexion.get("node") and set(canaux) <= set(jobs.CHANNELS))]
    return [
        dict({"id": nom, "object": "model", "created": 0, "owned_by": "moawee"}, **fiche(nom))
        for nom in noms if nom in ici or all(relie["id"] != nom for relie in relies)] + relies


def capacites():
    canaux = {canal: fiche_canal(canal) for canal in CANAUX}
    if connexions().all():
        canaux.update({canal: fiche_a_faire(canal) for canal in jobs.CHANNELS if not canaux.get(canal)})
    return {"server": "moawee", "version": VERSION, "spec": SPEC, "machine": machine(), **reseau().about(),
            # a machine may serve only some channels
            "channels": {canal: fiche for canal, fiche in canaux.items() if fiche}}


class Handler(BaseHTTPRequestHandler):
    server_version = "MoaWee"
    protocol_version = "HTTP/1.1"  # la connexion reste ouverte entre deux demandes
    timeout = 60
    disable_nagle_algorithm = True  # headers and body leave in two writes: the second must not wait

    def log_message(self, *args):  # ne pas journaliser les demandes ni les textes
        pass

    # --- réponses

    def entetes(self, code, mime, taille=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        origine = self.headers.get("Origin")
        if origine in ORIGINES:
            self.send_header("Access-Control-Allow-Origin", origine)
            self.send_header("Vary", "Origin")
        if code == 206:
            self.send_header("Content-Range", self.portion or "")
        if taille is None:  # flux : la fermeture de la connexion marque la fin
            self.send_header("Cache-Control", "no-cache")
            self.close_connection = True
        else:
            self.send_header("Content-Length", str(taille))
        if self.close_connection:
            self.send_header("Connection", "close")
        self.end_headers()
        self.commence = True

    def envoyer(self, code, corps, mime="application/json; charset=utf-8"):
        if not isinstance(corps, bytes):
            corps = json.dumps(corps, ensure_ascii=False).encode()
        self.entetes(code, mime, len(corps))
        self.wfile.write(corps)

    def evenement(self, donnee):
        self.wfile.write(b"data: " + json.dumps(donnee, ensure_ascii=False).encode() + b"\n\n")
        self.wfile.flush()

    # --- entrées

    def garde(self):
        if self.headers.get("Origin") and self.headers["Origin"] not in ORIGINES:
            raise Erreur(403, "origin_refused", "this web page may not call MoaWee (see MOAWEE_ORIGINES)")
        if not (network.from_host(self) or connections.is_local(self.client_address[0])):
            raise Erreur(403, "not_local", "this port answers the home network only: it is not encrypted")
        chemin = urlsplit(self.path).path.rstrip("/")
        chemin = chemin[len("/moawee"):] if chemin.startswith("/moawee/") else chemin
        reseau().check(self, admin=local(self.client_address[0]) and chemin.startswith(
            ("/v1/capabilities", "/v1/models", "/v1/channels/", "/v1/connections", "/v1/benchmarks", "/v1/keys", "/v1/nodes",
             "/v1/network", "/v1/placement")))

    def corps(self, maximum):
        if self.recu is not None:  # the same request, done again
            return self.recu
        try:
            taille = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise Erreur(411, "length_required", "the Content-Length header is missing") from None
        if not 0 < taille <= maximum:
            raise Erreur(413, "body_too_large", "empty or too large a body")
        corps = self.rfile.read(taille)
        if len(corps) < taille:
            raise Erreur(400, "invalid_body", "the body was cut short")
        self.corps_lu, self.recu = True, corps
        return corps

    def json(self):
        try:
            donnees = json.loads(self.corps(MAX_JSON))
        except ValueError:
            raise Erreur(400, "invalid_body", "the body is not valid JSON") from None
        if not isinstance(donnees, dict):
            raise Erreur(400, "invalid_body", "a JSON object is expected")
        return donnees

    def formulaire(self):
        return lire_formulaire(self.headers.get("Content-Type", ""), self.corps(MAX_AUDIO))

    def sans_corps(self):
        """A request that needs no body may carry one: it is read, or it would pass for the next request."""
        if self.headers.get("Content-Length", "0").strip() != "0":
            self.corps(MAX_JSON)
        self.corps_lu = True

    def suivre(self, source, reponse):
        """Sends a stream on as it comes, piece by piece. Closing it stops the model too if the client leaves."""
        with reponse:
            self.entetes(200, "text/event-stream")
            while True:
                try:
                    bloc = reponse.read1(4096)
                except OSError as erreur:
                    raise panne(source, erreur) from None
                if not bloc:
                    break
                self.wfile.write(bloc)
                self.wfile.flush()

    def relayer(self, connexion, reponse):
        """Passes a connected program's answer on as it is: a stream piece by piece, anything else whole."""
        mime = reponse.headers.get("Content-Type") or "application/octet-stream"
        if mime.lower().startswith("text/event-stream"):
            return self.suivre(connexion, reponse)
        self.envoyer(200, lire(connexion, reponse), mime)

    def traiter(self, routes):
        self.commence, self.corps_lu, self.partiel, self.recu = False, self.command == "GET", {}, None
        try:
            try:
                self.garde()
                # MoaWee's own routes live under /moawee/v1/, and still answer under /v1/.
                routes.update({"/moawee" + chemin: route for chemin, route in routes.items()
                               if chemin.startswith(PROPRES)})
                chemin = urlsplit(self.path).path.rstrip("/")
                route = routes.get(chemin) or reseau().route(self.command, chemin)
                if not route:
                    raise Erreur(404, "not_found", "unknown path")

                def servir():
                    self.partiel = {}
                    route(self)
                # A node vanished: another machine does its work, if told so.
                refaire(servir, lambda: not self.commence and chemin in routes)
            except (connections.Error, ConnectionError):
                raise
            except Exception as erreur:  # une demande inattendue ne doit pas tuer la passerelle
                print(f"failed: {type(erreur).__name__}: {erreur}", flush=True)
                raise Erreur(500, "internal_error", "internal error") from erreur
        except connections.Error as erreur:
            self.echec(erreur)
        except ConnectionError:  # client parti
            self.close_connection = True
        finally:
            self.recu = None  # up to 30 MB of audio, that a connection kept open would hold

    def finir_de_lire(self):
        """Closing on a body nobody read resets the connection, and the client may never see why it was
        refused. A small one is read first; a large one is not worth it, nor a caller that keeps us waiting."""
        try:
            taille = int(self.headers.get("Content-Length") or 0)
            if 0 < taille <= 65536:
                self.connection.settimeout(1)
                self.rfile.read(taille)
        except (OSError, ValueError):
            pass

    def echec(self, erreur):
        if erreur.http >= 500:
            print(f"failed: {erreur.code} {erreur.message}", flush=True)
        try:
            if self.commence:  # en plein flux, le code HTTP est déjà parti
                self.evenement({"type": "error", "error": erreur.body()})
                return
            if not self.corps_lu:  # sinon le corps non lu passerait pour la demande suivante
                self.close_connection = True
                self.finir_de_lire()
            self.envoyer(erreur.http, dict(self.partiel, error=erreur.body()))
        except OSError:
            self.close_connection = True

    # --- routes

    def sante(self):
        self.envoyer(200, {"status": "ok", "version": VERSION})

    def modeles(self):
        self.envoyer(200, {"object": "list", "data": liste_modeles()})

    def capacites(self):
        self.envoyer(200, capacites())

    def etat_du_canal(self, canal):
        if not (local(self.client_address[0]) or network.from_host(self)):
            raise Erreur(403, "local_only", "a channel is locked or kept warm from the machine itself only: "
                                            "use its administration page")
        if canal not in CANAUX or not fiche_canal(canal):
            raise Erreur(404, "channel_not_found", f"this machine has no channel « {canal} »")
        donnees = self.json()
        voulu = {cle: donnees[cle] for cle in ("locked", "warm", "awake", "off") if cle in donnees}
        moteur = {cle: donnees[cle] for cle in ("loaded", "restart") if cle in donnees}
        # A model of the catalogue that only a node has is chosen like a connected one.
        propre = isinstance(donnees.get("model"), str) and donnees["model"] in MODELES and (
            installe(donnees["model"]) or not ailleurs().find(donnees["model"]))
        if propre and canal not in MODELES[donnees["model"]]["channels"]:
            raise Erreur(400, "model_not_supported", f"{donnees['model']} does not serve {CANAUX[canal]['name']}")
        if (not (voulu or moteur or "model" in donnees) or not isinstance(donnees.get("voice", ""), str)
                or not all(type(valeur) is bool for valeur in (*voulu.values(), *moteur.values()))):
            raise Erreur(400, "invalid_body", "expected: « locked », « warm », « awake », « off », « loaded » or « restart », "
                                              "true or false, and/or « model », a model of this channel or null")
        if propre:  # one of the machine's own: the channel leaves the connected model it may have had
            moteur.update({cle: donnees[cle] for cle in ("model", "voice") if cle in donnees})
            if connecte(canal):
                voulu["model"] = None
        elif "model" in donnees and network.from_host(self):
            raise Erreur(403, "local_only", "what a node is connected to is chosen on the node itself")
        elif "model" in donnees:  # asked of its program before the lock of the requests is taken
            voulu["model"] = None if donnees["model"] is None else modele_a_relier(canal, donnees["model"])
        with VERROU_TEXTE:  # no request loads or unloads a model meanwhile
            if voulu.get("off", ferme(canal)):
                self.garder_ferme(canal, voulu, moteur)
            if moteur:
                commander(canal, moteur)
            if voulu.get("warm") or voulu.get("off") is False:
                ARRETES.discard(canal)
            avertis = regler(canal, voulu) if voulu else []
            if voulu.get("off") and PILOTE and ROLE[canal] in UNITES and pret(ROLE[canal]):
                commander(canal, {"loaded": False})  # once it is written: no request brings it back
            reseau().changed()
            self.envoyer(200, dict(fiche_canal(canal), warnings=avertis))

    @staticmethod
    def garder_ferme(canal, voulu, moteur):
        """A closed channel, or one being closed, holds no memory: what would load it is refused."""
        titre_canal = CANAUX[canal]["name"]
        if etats()[canal]["locked"] and voulu.get("locked") is not False:
            raise Erreur(409, "channel_locked", f"{titre_canal} is locked: unlock it before closing it.")
        if moteur.get("loaded") or moteur.get("restart") or any(voulu.get(cle) for cle in ("locked", "warm", "awake")):
            raise Erreur(409, "channel_off", f"{titre_canal} is closed on this machine: open it first.")

    def mesurer(self):
        """POST /moawee/v1/benchmarks {"model"}: answers when it is over, a minute or two later."""
        if not (local(self.client_address[0]) or network.from_host(self)):
            raise Erreur(403, "local_only", "a benchmark is started from the machine itself only: use its "
                                            "administration page")
        nom = self.json().get("model")
        if nom not in MODELES if isinstance(nom, str) else True:
            raise Erreur(400, "invalid_body", "« model » names one of this machine's models, such as lfm3-1.7b")
        # The settings of a systemd service, or of the machine file, go before what is found here.
        self.envoyer(200, {"model": nom, "measured": evaluer(nom),
                           "applied": not SYSTEMD and nom not in (machine_dite().get("threads") or {})})

    def administrer(self):
        """The connections, for a caller on the machine itself: the administration page relays the others."""
        if not local(self.client_address[0]):
            raise Erreur(403, "local_only", "connections are managed from the machine itself only: "
                                            "use its administration page")
        return connexions()

    def lister_connexions(self):
        self.envoyer(200, {"connections": self.administrer().cards()})

    def ajouter_connexion(self):
        relies = self.administrer()
        self.envoyer(200, relies.add(self.json()))

    def changer_connexion(self, nom):
        relies = self.administrer()
        self.envoyer(200, relies.change(nom, self.json()))

    def essayer_connexion(self, nom):
        relies = self.administrer()
        self.sans_corps()
        self.envoyer(200, relies.test(nom))

    def oter_connexion(self, nom):
        relies = self.administrer()
        self.sans_corps()
        with VERROU_TEXTE:  # the states are written under it
            relies.remove(nom)
            # A channel whose active model was one of its models goes back to the machine's own.
            restes = {canal: {cle: valeur for cle, valeur in etat.items()
                              if cle != "model" or not valeur.lower().startswith(nom + "/")}
                      for canal, etat in etats().items()}
            if restes != etats():
                try:
                    ecrire_etats(restes)
                except OSError as erreur:
                    raise Erreur(500, "state_not_saved",
                                 f"the state file {FICHIER_ETAT} cannot be written ({erreur})") from None
        self.envoyer(200, {"deleted": nom})

    def ecouter(self):
        champs = self.formulaire()
        lie = relie(champs.get("model"), "transcription")
        if not lie:
            modele_de(champs.get("model"), "transcription")
        if not champs.get("file"):
            raise Erreur(400, "missing_input", "the « file » field is missing")
        if lie:  # another program listens: the request goes on to it, and its answer comes back as it is
            return self.relayer(lie[0], appeler(lie[0], "/v1/audio/transcriptions", *formulaire_relie(champs, lie[1])))
        forme = champs.get("response_format") or "json"
        if forme not in ("json", "text"):
            raise Erreur(400, "unsupported_format", f"response_format « {forme} » not supported: json or text")
        texte = transcrire(champs["file"], champs.get("language", ""), vrai(champs.get("clean")))
        if vrai(champs.get("stream")):
            # Le modèle rend tout d'un coup : un seul morceau, puis la fin.
            self.entetes(200, "text/event-stream")
            self.evenement({"type": "transcript.text.delta", "delta": texte})
            self.evenement({"type": "transcript.text.done", "text": texte})
        elif forme == "text":
            self.envoyer(200, texte.encode(), "text/plain; charset=utf-8")
        else:
            self.envoyer(200, {"text": texte})

    def discuter(self):
        donnees = self.json()
        lie = relie(donnees.get("model"), "discussion")  # another program writes
        distant = lie[1] if lie else None
        role, langue, fichier = (lie[2], lie[3], None) if lie else modele_de(donnees.get("model"), "discussion")
        messages = donnees.get("messages")
        if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
            raise Erreur(400, "missing_input", "« messages » is missing or invalid")
        if role == "traduction":
            texte = next((texte_de(m) for m in reversed(messages) if m.get("role") == "user"), "")
            if not texte.strip():
                raise Erreur(400, "missing_input", "nothing to translate")
            reglages = donnees.get("chat_template_kwargs")
            langue = langue or str((reglages if isinstance(reglages, dict) else {}).get("target_lang", ""))
            # Une consigne PLaMo écrite à la main porte déjà sa langue.
            if langue or not (plamo(distant) and texte.startswith("<|plamo:tag|>")):
                langue = langue_traduction(langue, distant)
            demande = demande_traduction(texte, langue, distant)
            for cle in ("stream", "stream_options", "max_tokens"):
                if donnees.get(cle) is not None:
                    demande[cle] = donnees[cle]
        else:
            demande = dict(donnees, model=role)
        if lie:  # nothing of the machine's own is loaded or unloaded, and its requests do not wait for this one
            return self.relayer(lie[0], appeler(lie[0], "/v1/chat/completions", dict(demande, model=distant)))
        with VERROU_TEXTE:
            preparer(role, fichier)
            reponse = appeler(role, "/v1/chat/completions", demande)
            if not demande.get("stream"):
                return self.envoyer(200, lire(role, reponse))
            self.suivre(role, reponse)

    def parler(self):
        donnees = self.json()
        voix = donnees.get("voice")
        voulue = voix if isinstance(voix, str) else "", str(donnees.get("lang") or "")
        lie = relie(donnees.get("model"), "voix", *voix_voulue(*voulue))
        if not lie:
            modele_de(donnees.get("model"), "voix")
        texte = str(donnees.get("input") or "").strip()
        if not prononcable(texte):
            raise Erreur(400, "missing_input", "« input » is empty")
        if len(texte) > MAX_TEXTE:
            raise Erreur(413, "text_too_long", f"« input » is longer than {MAX_TEXTE} characters")
        if lie:  # another program speaks, with its own voices and formats
            return self.relayer(lie[0], appeler(lie[0], "/v1/audio/speech", dict(donnees, model=lie[1])))
        fmt = str(donnees.get("response_format") or "mp3")
        if fmt not in MIMES:
            raise Erreur(400, "unsupported_format", f"response_format « {fmt} » not supported: {', '.join(MIMES)}")
        try:
            vitesse = float(donnees.get("speed") or 1.0)
        except (TypeError, ValueError):
            raise Erreur(400, "invalid_body", "« speed » is not a number") from None
        choix = voix_et_langue(*voulue)
        nom = str(donnees.get("model") or "").strip().lower()
        if nom in MODELES:
            choix = voix_du_modele(nom, *choix)
        if donnees.get("stream_format") != "sse":
            return self.envoyer(200, synthetiser(texte, fmt, *choix, vitesse), MIMES[fmt])
        phrases, reste = couper(texte)
        for phrase in filter(prononcable, phrases + [reste]):
            audio = synthetiser(phrase, fmt, *choix, vitesse)
            if not self.commence:  # la première phrase est prête : une erreur avant garde son code HTTP
                self.entetes(200, "text/event-stream")
            self.evenement({"type": "speech.audio.delta", "audio": base64.b64encode(audio).decode()})
        self.evenement({"type": "speech.audio.done"})

    def pipeline(self):
        champs = self.formulaire()
        demande, flux = Demande(champs), vrai(champs.get("stream"))
        if flux:
            verrou = threading.Lock()  # le texte et la voix écrivent depuis deux fils
            self.entetes(200, "text/event-stream")

            def emettre(evenement, **donnees):
                with verrou:
                    self.evenement(dict(donnees, type=evenement))
            return enchainer(demande, emettre, True)

        # Si une étape échoue, l'erreur emporte ce qui est déjà prêt : la dictée n'est pas perdue.
        recu = self.partiel
        if demande.texte:
            recu["text"] = demande.texte

        def retenir(evenement, **donnees):
            if evenement == "transcript.text.done":
                recu["text"] = donnees["text"]
            elif evenement == "result.done":
                recu["result"] = donnees.pop("text")
                recu.update(donnees)
            elif evenement == "speech.audio.delta":
                recu["audio"] = {"format": "opus", "data": donnees["audio"]}
            else:
                recu.update(donnees)
        enchainer(demande, retenir, False)
        recu.setdefault("result", recu["text"])
        self.envoyer(200, recu)

    # Audio sent while the user speaks: live.py

    def ouvrir_ecoute(self):
        if self.headers.get("Content-Length", "0").strip() == "0":  # every field is optional
            self.corps_lu = True
        self.envoyer(200, SESSIONS.create({} if self.corps_lu else self.json()))

    def recevoir_son(self, session):
        ou = parse_qs(urlsplit(self.path).query).get("at", [None])[0]
        if ou is not None and not re.fullmatch(r"[0-9]{1,15}", ou):
            raise Erreur(400, "invalid_body", "« at » is the number of bytes sent before this piece")
        self.envoyer(200, {"received": session.add(self.corps(MAX_AUDIO), None if ou is None else int(ou))})

    def suivre_ecoute(self, session):
        """The events of a session, from its start or after the last one the client has seen."""
        vu, fini = self.deja_vu(), False
        self.entetes(200, "text/event-stream")
        while not fini:
            evenements, fini = session.follow(vu, 10)
            for numero, donnees in evenements:
                self.wfile.write(live.event(numero, donnees))
                vu = numero
            if not evenements and not fini:
                self.wfile.write(b": still here\n\n")  # and the client, still there?
            self.wfile.flush()

    def finir_ecoute(self, session):
        self.sans_corps()
        session.close()
        try:
            self.envoyer(200, session.result())
        except connections.Error as erreur:
            self.partiel = {"text": session.text}  # what was heard is not lost
            raise erreur

    def oter_ecoute(self, session):
        self.sans_corps()
        session.drop()
        self.envoyer(200, {"deleted": session.id})

    def image(self):
        """OpenAI's route: the picture in the answer, once it is made; or at once the job, when asked."""
        donnees = self.json()
        if donnees.get("response_format") not in (None, "b64_json"):
            raise Erreur(400, "unsupported_format", "« response_format »: b64_json, the picture is in the answer")
        travail = commander_un_travail("image", donnees)
        if donnees.get("background") is True:
            return self.envoyer(202, travail.view())
        travail.finish()
        reponse, _ = travail.content(0)
        with reponse:
            image = reponse.read()
        self.envoyer(200, {"created": int(travail.created), "data": [{"b64_json": base64.b64encode(image).decode()}],
                           "job": travail.id})

    def video(self):
        # OpenAI's own client sends a form, others JSON.
        forme = self.headers.get("Content-Type", "").lower().startswith("multipart/")
        donnees = self.formulaire() if forme else self.json()
        if donnees.get("input_reference"):
            raise Erreur(400, "invalid_body", "« input_reference »: a video from a picture is not served yet")
        self.envoyer(200, video_openai(commander_un_travail("video", donnees)))

    def fabriquer(self, canal):
        self.envoyer(202, commander_un_travail(canal, self.json()).view())

    def suivre_travail(self, travail):
        """The news of a job, from the last the client has seen: only the newest counts, so it alone is sent."""
        vu, fini = self.deja_vu(), False
        self.entetes(200, "text/event-stream")
        while not fini:
            nouvelle = travail.follow(vu, 10)
            if nouvelle:
                vu, vue = nouvelle
                fini = vue["status"] in jobs.DONE
                self.wfile.write(live.event(vu, dict(vue, type="job." + (vue["status"] if fini else "progress"))))
            else:
                self.wfile.write(b": still here\n\n")
            self.wfile.flush()

    def oter_travail(self, travail, **reponse):
        self.sans_corps()
        TRAVAUX.remove(travail)
        self.envoyer(200, reponse or {"deleted": travail.id})

    def livrer(self, travail, numero):
        """A file a job made, straight from the program that holds it, or the part « Range » asks for."""
        portion = self.headers.get("Range")
        reponse, sortie = travail.content(numero, {"Range": portion} if portion else None)
        with reponse:
            taille = reponse.headers.get("Content-Length")
            if reponse.response.status == 206:
                self.portion = reponse.headers.get("Content-Range")
            self.entetes(reponse.response.status, sortie["type"], taille)
            while True:
                bloc = reponse.read(65536)
                if not bloc:
                    break
                self.wfile.write(bloc)

    def travail(self, **actions):
        """The route of a job that this request names, for `traiter`: /moawee/v1/jobs/, or OpenAI's /v1/videos/."""
        chemin = urlsplit(self.path).path.rstrip("/")
        trouve = re.fullmatch(r"(/moawee/v1/jobs|/v1/videos)/([^/]+)(?:/(events|content)(?:/([0-9]{1,3}))?)?", chemin)
        video = trouve and trouve.group(1) == "/v1/videos"
        action = trouve and actions.get(("video_" if video else "") + (trouve.group(3) or "job"))
        if not action or trouve.group(3) == "content" and video == bool(trouve.group(4)) or (
                trouve.group(3) == "events" and trouve.group(4)):
            return {}
        numero = {"numero": int(trouve.group(4) or 0)} if trouve.group(3) == "content" else {}
        return {chemin: lambda moi: action(moi, TRAVAUX.find(trouve.group(2), "video" if video else None), **numero)}

    def deja_vu(self):
        """The number of the last event the client has seen."""
        vu = self.headers.get("Last-Event-ID") or parse_qs(urlsplit(self.path).query).get("after", ["0"])[0]
        return int(vu) if re.fullmatch(r"[0-9]{1,15}", vu) else 0

    def ecoute(self, **actions):
        """The route of an open session that this request names, for `traiter`."""
        chemin = urlsplit(self.path).path.rstrip("/")
        trouve = re.fullmatch(r"/moawee/v1/transcriptions/([^/]+)(?:/([a-z]+))?", chemin)
        action = trouve and actions.get(trouve.group(2) or "session")
        return {chemin: lambda moi: action(moi, SESSIONS.find(trouve.group(1)))} if action else {}

    def do_GET(self):
        self.traiter({**self.ecoute(events=Handler.suivre_ecoute),
                      **self.travail(job=lambda moi, travail: moi.envoyer(200, travail.view()),
                                     events=Handler.suivre_travail, content=Handler.livrer,
                                     video_job=lambda moi, travail: moi.envoyer(200, video_openai(travail)),
                                     video_content=Handler.livrer),
                      "/health": Handler.sante, "/v1/models": Handler.modeles,
                      "/v1/capabilities": Handler.capacites, "/moawee/v1/connections": Handler.lister_connexions})

    def do_POST(self):
        essai = re.fullmatch(r"/moawee/v1/connections/([^/]+)/test", urlsplit(self.path).path.rstrip("/"))
        self.traiter({"/v1/audio/transcriptions": Handler.ecouter, "/v1/chat/completions": Handler.discuter,
                      "/v1/audio/speech": Handler.parler, "/v1/pipeline": Handler.pipeline,
                      "/moawee/v1/connections": Handler.ajouter_connexion, "/moawee/v1/benchmarks": Handler.mesurer,
                      "/moawee/v1/transcriptions": Handler.ouvrir_ecoute,
                      "/v1/images/generations": Handler.image, "/v1/videos": Handler.video,
                      "/moawee/v1/music/generations": lambda moi: moi.fabriquer("music"),
                      "/moawee/v1/sound/generations": lambda moi: moi.fabriquer("sound"),
                      **self.ecoute(audio=Handler.recevoir_son, close=Handler.finir_ecoute),
                      **({essai.group(): lambda moi: moi.essayer_connexion(essai.group(1))} if essai else {})})

    def do_PUT(self):
        nom = urlsplit(self.path).path.rstrip("/").rpartition("/")[2]
        self.traiter({f"/v1/channels/{nom}": lambda moi: moi.etat_du_canal(nom),
                      f"/moawee/v1/connections/{nom}": lambda moi: moi.changer_connexion(nom)})

    def do_PATCH(self):
        self.traiter({})

    def do_DELETE(self):
        nom = urlsplit(self.path).path.rstrip("/").rpartition("/")[2]
        self.traiter({f"/moawee/v1/connections/{nom}": lambda moi: moi.oter_connexion(nom),
                      **self.ecoute(session=Handler.oter_ecoute),
                      **self.travail(job=Handler.oter_travail, video_job=lambda moi, travail: moi.oter_travail(
                          travail, id=travail.id, object="video.deleted", deleted=True))})

    def do_OPTIONS(self):  # question préalable d'un navigateur, pour les origines autorisées
        autorisee = self.headers.get("Origin") in ORIGINES
        self.send_response(204 if autorisee else 403)
        if autorisee:
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        """A client that leaves is not a failure; anything else is told as usual."""
        if not isinstance(sys.exc_info()[1], (ConnectionError, TimeoutError)):
            super().handle_error(request, client_address)


if __name__ == "__main__":
    etats()
    connexions().ask_the_stale()  # their programs are asked for their models now, without waiting for them
    if PILOTE:
        if not SYSTEMD:  # the engines are this program's children: they leave with it
            lanceur().sweep()
            reserver()
            atexit.register(lanceur().close)
            for signe in {signal.SIGTERM, getattr(signal, "SIGHUP", signal.SIGTERM)}:
                signal.signal(signe, lambda *_: sys.exit(0))
        threading.Thread(target=veiller, daemon=True).start()
    reseau().start()
    # A node answers its host, by its lines, and its own machine: nobody else has to reach it.
    adresse = "127.0.0.1" if reseau().role == "node" else HOTE
    serveur = Server((adresse, PORT), Handler)
    print(f"gateway ready on {adresse}:{PORT}, key {'asked for' if CLE else 'not asked for'}", flush=True)
    serveur.serve_forever()
