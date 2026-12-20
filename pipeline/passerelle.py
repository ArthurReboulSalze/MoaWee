#!/usr/bin/env python3
"""Passerelle MoaWee : une seule adresse pour écouter, traduire, discuter et parler.

GET  /v1/models                les rôles disponibles
POST /v1/audio/transcriptions  voix -> texte            (format OpenAI)
POST /v1/chat/completions      discussion, traduction   (format OpenAI)
POST /v1/audio/speech          texte -> voix            (format OpenAI)
POST /v1/pipeline              plusieurs étapes en un appel
GET  /health

Chaque route répond en une fois ou en flux (SSE). Le format complet est dans FORMAT.md.
Aucun modèle ici : la passerelle appelle les services locaux, qui traitent chacun une
demande à la fois. Bibliothèque standard seulement, Python 3.9.
"""
import base64
import hmac
import json
import os
import re
import socket
import subprocess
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
from urllib.parse import urlencode, urlsplit

PORT = int(os.environ.get("MOAWEE_PORT", "8884"))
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
# Fiche des modèles de texte, sous le nom donné aux programmes. Le traducteur ne fait que
# traduire ; les modèles de discussion suivent une consigne, et savent aussi traduire.
# « pic_mo » : la mémoire qu'il lui faut, au pic du chargement (mesuré le 20/12/2026 sur
# l'Orange Pi : PLaMo 720 Mo chargé ; Ministral tué à 1,8 Go pendant son chargement, puis
# chargé seul). Les modèles chargés en entier (« --load-mode none ») montent à environ
# 1,5 fois leur fichier ; Gemma, lu en mmap, à la taille de son fichier.
MODELE_TRADUCTION = "plamo-3-translate"
CATALOGUE = {
    MODELE_TRADUCTION: {"role": "traduction", "fichier": None, "pic_mo": 750},
    "lfm3-1.7b": {"role": "discussion", "fichier": "LFM3-1.7B-QAD-Q4_0.gguf", "pic_mo": 1500},
    "qwen3.5-2b": {"role": "discussion", "fichier": "Qwen3.5-2B-Q4_0.gguf", "pic_mo": 1750},
    "ministral-3-3b": {"role": "discussion", "fichier": "Ministral-3-3B-Instruct-2512-Q4_0.gguf", "pic_mo": 2950},
    "gemma-4-e2b": {"role": "discussion", "fichier": "gemma-4-E2B_q4_0-it.gguf", "pic_mo": 3200},
}
MODELES_DISCUSSION = {nom: m["fichier"] for nom, m in CATALOGUE.items() if m["role"] == "discussion"}
# La transcription et la voix, chargées en même temps que le texte (voix : plusieurs langues).
COMBO_MO = {"transcription": 450, "voix": 350}
RESERVE_MO = 700  # système, Hermès et un peu de cache, qui ne se libèrent pas
MARGE_MO = 300    # gardée libre au chargement, pour ne pas finir dans le swap


def memoire_totale():
    try:
        for ligne in Path("/proc/meminfo").read_text().splitlines():
            if ligne.startswith("MemTotal:"):
                return int(ligne.split()[1]) // 1024
    except OSError:
        pass
    return 3847  # l'Orange Pi Zero 3W, pour les essais hors de la machine


def memoire_libre():
    """Mémoire que le système peut donner tout de suite, sans swap (MemAvailable)."""
    for ligne in Path("/proc/meminfo").read_text().splitlines():
        if ligne.startswith("MemAvailable:"):
            return int(ligne.split()[1]) // 1024
    raise OSError("MemAvailable absent")


def est_lourd(nom):
    """Ne tient pas avec la transcription et la voix : se charge seul, pour discuter."""
    return CATALOGUE[nom]["pic_mo"] + sum(COMBO_MO.values()) + RESERVE_MO > memoire_totale()


LOURDS = {nom for nom in CATALOGUE if est_lourd(nom)}
MODELE_PAR_DEFAUT = "lfm3-1.7b"  # « discussion » sans nom ne charge jamais un gros modèle
# Sur la machine (MOAWEE_PILOTE=1), la passerelle charge elle-même les modèles :
# - un seul modèle de texte à la fois, le traducteur ou un modèle de discussion ;
# - la voix seulement quand on la demande ;
# - un gros modèle seul : la transcription et la voix s'arrêtent, et reviennent à la
#   première demande qui en a besoin, à la place du gros modèle ;
# - rien qui ne tienne pas dans la mémoire libre : la demande est refusée, expliquée.
PILOTE = os.environ.get("MOAWEE_PILOTE") == "1"
UNITES = {"traduction": "plamo.service", "discussion": "chat.service",
          "transcription": "transcription.service", "voix": "voix.service"}
CHAT = Path.home() / "chat"  # chat.env (modèle de discussion choisi) et models/
DELAI_CHARGEMENT = 180
VERROU_TEXTE = threading.RLock()  # les changements de modèle, et les demandes de texte, une à une
# Demandes en cours sur la transcription et la voix : un gros modèle attend qu'elles finissent.
EN_COURS = {"transcription": 0, "voix": 0}
ETAT = threading.Condition()
BASCULE = False  # un gros modèle est en train de prendre la place de la dictée et de la voix
VOIX_OPENAI = {"alloy", "ash", "ballad", "cedar", "coral", "echo", "fable", "marin", "nova",
               "onyx", "sage", "shimmer", "verse"}
# Langues de PLaMo 3 Translate. Hors de cette liste, il rend le texte d'origine sans erreur.
LANGUES_TRADUCTION = set(
    "ja en zh zh-hans zh-hant ko ar az be bg bn ca ceb de es et eu fa fr gu he hi hr hu hy id it "
    "jv ka kk km lt lv ml mr ms my ne nl pa pl ru si sk sl sr sw ta te th tl ur uz vi".split())
# Langues qui ont une voix : les mêmes que VOIX_LANG dans voix/server.py.
LANGUES_VOIX = ("fr", "en", "es", "de", "it", "nl", "pl", "vi", "zh", "ja", "ko", "ar")
MIMES = {"wav": "audio/wav", "mp3": "audio/mpeg", "opus": "audio/ogg", "ogg": "audio/ogg"}

OUVREUR = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Erreur(Exception):
    """Une erreur à rendre au client, au format OpenAI."""

    def __init__(self, http, code, message):
        super().__init__(message)
        self.http, self.code, self.message = http, code, message

    def corps(self):
        genre = "invalid_request_error" if self.http < 500 else "server_error"
        return {"message": self.message, "type": genre, "code": self.code}


# ---------------------------------------------------------------- appels aux services

def appeler(role, chemin, corps, mime="application/json"):
    """Envoie une demande à un service local et rend sa réponse ouverte."""
    if not isinstance(corps, bytes):
        corps = json.dumps(corps, ensure_ascii=False).encode()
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
        raise Erreur(http, "service_error", f"{role} : {detail}") from None
    except OSError as erreur:
        raise panne(role, erreur) from None


def panne(role, erreur):
    """Traduit une erreur réseau : service éteint, trop lent, ou coupé en route."""
    cause = getattr(erreur, "reason", erreur)
    if isinstance(cause, (socket.timeout, TimeoutError)):
        return Erreur(504, "service_timeout", f"{role} : pas de réponse en {DELAI} s")
    if isinstance(cause, ConnectionRefusedError):
        return Erreur(503, "service_unavailable", f"{role} : service éteint")
    return Erreur(502, "service_error", f"{role} : {cause}")


def lire(role, reponse):
    try:
        with reponse:
            return reponse.read()
    except OSError as erreur:
        raise panne(role, erreur) from None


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


def demande_traduction(texte, langue):
    """Réglages imposés par PLaMo : pas de hasard, et arrêt sur ses propres marqueurs."""
    return {"messages": [{"role": "user", "content": texte}],
            "chat_template_kwargs": {"target_lang": langue} if langue else {},
            "temperature": 0, "max_tokens": 2048, "stop": ["<|plamo:tag|>", "<|plamo:bos|>"]}


def systemctl(action, unite):
    subprocess.run(["systemctl", "--user", action, unite], check=True, timeout=90, capture_output=True)


def pret(role):
    """Le service répond et son modèle est chargé."""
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


def lourd_charge():
    """Un gros modèle de discussion occupe la mémoire."""
    lourds = {MODELES_DISCUSSION[nom] for nom in LOURDS}
    return fichier_discussion() in lourds and pret("discussion")


def attendre(role):
    limite = time.monotonic() + DELAI_CHARGEMENT
    while not pret(role):
        if time.monotonic() > limite:
            raise Erreur(503, "model_loading", f"{role} : modèle trop long à charger")
        time.sleep(0.5)


def panne_systeme(role, erreur):
    return Erreur(503, "service_unavailable", f"{role} : impossible de charger le modèle ({erreur})")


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
    if pret(role):
        return
    besoin = COMBO_MO[role] + MARGE_MO
    try:
        if lourd_charge() or memoire_libre() < besoin:
            # Le modèle de texte se rechargera à sa prochaine demande.
            for texte in ("discussion", "traduction"):
                if pret(texte):
                    systemctl("stop", UNITES[texte])
        if memoire_libre() < besoin:
            raise Erreur(503, "insufficient_memory",
                         f"MoaWee n'a pas assez de mémoire libre pour charger la {role} : "
                         f"il lui faut {besoin} Mo, il en reste {memoire_libre()}.")
        systemctl("start", UNITES[role])
    except (subprocess.SubprocessError, OSError) as erreur:
        raise panne_systeme(role, erreur) from None
    attendre(role)


def liberer_pour_un_gros_modele():
    """Arrête le traducteur, la transcription et la voix, une fois leurs demandes finies."""
    global BASCULE
    with ETAT:
        BASCULE = True
        while any(EN_COURS.values()):
            ETAT.wait()
    try:
        for role in ("traduction", "transcription", "voix"):
            systemctl("stop", UNITES[role])
    finally:
        with ETAT:
            BASCULE = False
            ETAT.notify_all()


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
    libre = memoire_libre() + occupe(autre) + (occupe(role) if role == "discussion" else 0)
    # La transcription revient avec un modèle léger ; la voix attend qu'on la demande.
    manque = 0 if pret("transcription") else COMBO_MO["transcription"]
    if besoin + manque <= libre:
        return "avec"
    if besoin <= libre + sum(occupe(service) for service in COMBO_MO):
        return "seul"
    nom = nom_du_fichier(fichier) if role == "discussion" else MODELE_TRADUCTION
    raise Erreur(503, "insufficient_memory",
                 f"MoaWee n'a pas assez de mémoire pour charger {nom or fichier} : il lui faut "
                 f"{besoin} Mo, il peut en libérer {libre + sum(occupe(s) for s in COMBO_MO)}. "
                 "Choisis un modèle plus petit.")


def preparer(role, fichier=None):
    """Charge le modèle de texte demandé et décharge ce qui ne tient pas avec lui.
    À appeler sous VERROU_TEXTE."""
    if not PILOTE:
        return
    lourds = {MODELES_DISCUSSION[nom] for nom in LOURDS}
    if role == "discussion" and not fichier and fichier_discussion() in lourds:
        fichier = MODELES_DISCUSSION[MODELE_PAR_DEFAUT]
    autre = "discussion" if role == "traduction" else "traduction"
    changer = bool(fichier) and fichier != fichier_discussion()
    try:
        if changer and not CHAT.joinpath("models", fichier).is_file():
            raise Erreur(404, "model_not_found", "ce modèle n'est pas sur la machine")
        if changer or not pret(role):
            if place_pour(role, fichier or fichier_discussion()) == "seul":
                liberer_pour_un_gros_modele()
            else:
                systemctl("stop", UNITES[autre])
                if not pret("transcription"):  # après un gros modèle ; la voix attend qu'on la demande
                    systemctl("start", UNITES["transcription"])
            if changer:
                CHAT.joinpath("chat.env").write_text(f"MODELE={fichier}\n", encoding="utf-8")
            systemctl("restart" if changer else "start", UNITES[role])
            attendre(role)
        elif pret(autre):  # allumé à la main : le décharger rend sa mémoire
            systemctl("stop", UNITES[autre])
    except (subprocess.SubprocessError, OSError) as erreur:
        raise panne_systeme(role, erreur) from None


def generer(role, demande, sur_morceau=None):
    """Fait écrire un modèle de texte ; rend (texte, coupé). `sur_morceau` reçoit le flux."""
    with VERROU_TEXTE:
        preparer(role)
        return ecrire(role, demande, sur_morceau)


def ecrire(role, demande, sur_morceau):
    reponse = appeler(role, "/v1/chat/completions", dict(demande, stream=bool(sur_morceau)))
    if not sur_morceau:
        choix = json.loads(lire(role, reponse))["choices"][0]
        return choix["message"]["content"].strip(), choix.get("finish_reason") == "length"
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
                raise Erreur(502, "service_error", f"{role} : {donnee['error'].get('message', 'échec')}")
            for choix in donnee.get("choices", []):
                fin = choix.get("finish_reason") or fin
                morceau = choix.get("delta", {}).get("content")
                if morceau:
                    morceaux.append(morceau)
                    sur_morceau(morceau)
    if fin is None:  # flux interrompu : ne pas faire passer un texte partiel pour complet
        raise Erreur(502, "service_error", f"{role} : réponse interrompue")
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
    if role not in SERVICES:
        raise Erreur(404, "model_not_found", f"modèle inconnu : {modele}")
    permis = ("discussion", "traduction") if attendu == "discussion" else (attendu,)
    if role not in permis or (langue and role != "traduction"):
        raise Erreur(400, "model_not_supported", f"le modèle « {modele} » ne sert pas à cette route")
    return role, langue, fichier


def langue_traduction(langue):
    langue = langue.strip().lower()
    if not langue:
        raise Erreur(400, "missing_language", "langue cible absente : choisir un modèle comme « traduction:en »")
    if langue not in LANGUES_TRADUCTION:
        raise Erreur(400, "unsupported_language", f"traduction impossible vers « {langue} »")
    return langue


def voix_et_langue(voix, langue):
    """Choisit entre un nom de voix et la voix d'une langue, sans repli muet sur le français."""
    if voix and voix.lower() not in VOIX_OPENAI:
        return voix, ""
    langue = (langue or "").strip().lower().split("-")[0]
    if langue and langue not in LANGUES_VOIX:
        raise Erreur(400, "unsupported_language", f"pas de voix pour « {langue} »")
    return "", langue


def vrai(valeur):
    return str(valeur or "").strip().lower() in ("1", "true", "oui", "yes")


def lire_formulaire(type_contenu, corps):
    """Champs d'un multipart/form-data, sans recopier l'audio plus que nécessaire."""
    entete = Message()
    entete["Content-Type"] = type_contenu
    separateur = entete.get_boundary()
    if entete.get_content_type() != "multipart/form-data" or not separateur:
        raise Erreur(400, "invalid_body", "attendu : multipart/form-data")
    champs = {}
    for partie in (b"\r\n" + corps).split(b"\r\n--" + separateur.encode())[1:]:
        if partie.startswith(b"--"):
            break
        lignes, trouve, contenu = partie.partition(b"\r\n\r\n")
        if not trouve:
            raise Erreur(400, "invalid_body", "formulaire illisible")
        lignes = BytesParser(policy=HTTP).parsebytes(lignes.lstrip() + b"\r\n\r\n")
        nom = lignes.get_param("name", header="content-disposition")
        if nom == "file":
            champs[nom] = contenu
        elif nom:
            try:
                champs[str(nom)] = contenu.decode("utf-8").strip()
            except UnicodeDecodeError:
                raise Erreur(400, "invalid_body", f"champ « {nom} » illisible") from None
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
        self.audio = champs.get("file")
        self.texte = champs.get("text", "")
        if bool(self.audio) == bool(self.texte):
            raise Erreur(400, "missing_input", "donner soit « file », soit « text »")
        if len(self.texte) > MAX_TEXTE:
            raise Erreur(413, "text_too_long", f"« text » dépasse {MAX_TEXTE} caractères")
        self.langue = champs.get("language", "")
        self.clean = vrai(champs.get("clean"))
        self.consigne = champs.get("prompt", "")
        self.cible = langue_traduction(champs["translate_to"]) if champs.get("translate_to") else ""
        parler = champs.get("speak", "")
        self.parler = parler.lower() not in ("", "0", "false", "non", "no")
        if self.parler:
            langue = self.cible or ("" if self.langue == "auto" else self.langue)
            self.voix = voix_et_langue("" if vrai(parler) else parler, langue)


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
        texte = transcrire(demande.audio, demande.langue, demande.clean)
        mesurer("transcription", debut)
        emettre("transcript.text.done", text=texte)

    arret = threading.Event()
    lecture = ThreadPoolExecutor(max_workers=1)
    lectures, reste = [], ""

    def dire(phrase):
        if arret.is_set() or not prononcable(phrase):
            return
        depuis = time.perf_counter()
        audio = synthetiser(phrase, "opus", *demande.voix)
        mesurer("voix", depuis)
        emettre("speech.audio.delta", audio=base64.b64encode(audio).decode())

    def morceau(delta):
        nonlocal reste
        emettre("result.delta", delta=delta)
        if demande.parler:
            phrases, reste = couper(reste + delta)
            lectures.extend(lecture.submit(dire, phrase) for phrase in phrases)

    etapes = []
    if demande.consigne:
        etapes.append(("post_traitement", "discussion",
                       lambda t: demande_discussion(demande.consigne, t)))
    if demande.cible:
        etapes.append(("traduction", "traduction", lambda t: demande_traduction(t, demande.cible)))
    resultat, coupe = texte, False
    try:
        if prononcable(texte):  # un silence ne doit pas faire inventer une réponse
            for rang, (nom, role, preparer) in enumerate(etapes, 1):
                depuis = time.perf_counter()
                # Seule la dernière étape part en flux : les autres ne sont pas le résultat.
                suivre = morceau if flux and rang == len(etapes) else None
                resultat, tronque = generer(role, preparer(resultat), suivre)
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

class Handler(BaseHTTPRequestHandler):
    server_version = "MoaWee"
    protocol_version = "HTTP/1.1"  # la connexion reste ouverte entre deux demandes
    timeout = 60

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
            raise Erreur(403, "origin_refused", "origine refusée")
        if CLE:
            donnee = self.headers.get("Authorization", "").encode("utf-8", "replace")
            if not hmac.compare_digest(donnee, b"Bearer " + CLE.encode()):
                raise Erreur(401, "invalid_api_key", "clé absente ou fausse")

    def corps(self, maximum):
        try:
            taille = int(self.headers.get("Content-Length", ""))
        except ValueError:
            raise Erreur(411, "length_required", "en-tête Content-Length absent") from None
        if not 0 < taille <= maximum:
            raise Erreur(413, "body_too_large", "corps vide ou trop long")
        corps = self.rfile.read(taille)
        if len(corps) < taille:
            raise Erreur(400, "invalid_body", "corps incomplet")
        self.corps_lu = True
        return corps

    def json(self):
        try:
            donnees = json.loads(self.corps(MAX_JSON))
        except ValueError:
            raise Erreur(400, "invalid_body", "JSON illisible") from None
        if not isinstance(donnees, dict):
            raise Erreur(400, "invalid_body", "objet JSON attendu")
        return donnees

    def formulaire(self):
        return lire_formulaire(self.headers.get("Content-Type", ""), self.corps(MAX_AUDIO))

    def traiter(self, routes):
        self.commence, self.corps_lu, self.partiel = False, self.command == "GET", {}
        try:
            try:
                self.garde()
                route = routes.get(urlsplit(self.path).path.rstrip("/"))
                if not route:
                    raise Erreur(404, "not_found", "chemin inconnu")
                route(self)
            except (Erreur, ConnectionError):
                raise
            except Exception as erreur:  # une demande inattendue ne doit pas tuer la passerelle
                print(f"echec : {type(erreur).__name__}: {erreur}", flush=True)
                raise Erreur(500, "internal_error", "erreur interne") from erreur
        except Erreur as erreur:
            self.echec(erreur)
        except ConnectionError:  # client parti
            self.close_connection = True

    def echec(self, erreur):
        if erreur.http >= 500:
            print(f"echec : {erreur.code} {erreur.message}", flush=True)
        try:
            if self.commence:  # en plein flux, le code HTTP est déjà parti
                self.evenement({"type": "error", "error": erreur.corps()})
                return
            if not self.corps_lu:  # sinon le corps non lu passerait pour la demande suivante
                self.close_connection = True
            self.envoyer(erreur.http, dict(self.partiel, error=erreur.corps()))
        except OSError:
            self.close_connection = True

    # --- routes

    def sante(self):
        self.envoyer(200, {"status": "ok"})

    def modeles(self):
        # Les modèles réels. Les rôles (« discussion », « traduction:en »…) restent acceptés.
        # « lourd » : chargé seul, il arrête la transcription et la voix le temps de servir.
        noms = ["transcription", "voix", MODELE_TRADUCTION]
        noms += [nom for nom, fichier in MODELES_DISCUSSION.items()
                 if not PILOTE or CHAT.joinpath("models", fichier).is_file()]
        def fiche(nom):
            if nom not in CATALOGUE:
                return {}
            return {"role": CATALOGUE[nom]["role"], "memoire_mo": CATALOGUE[nom]["pic_mo"],
                    **({"lourd": True} if nom in LOURDS else {})}
        self.envoyer(200, {"object": "list", "data": [
            dict({"id": nom, "object": "model", "created": 0, "owned_by": "moawee"}, **fiche(nom))
            for nom in noms]})

    def ecouter(self):
        champs = self.formulaire()
        modele_de(champs.get("model"), "transcription")
        if not champs.get("file"):
            raise Erreur(400, "missing_input", "champ « file » absent")
        forme = champs.get("response_format") or "json"
        if forme not in ("json", "text"):
            raise Erreur(400, "unsupported_format", f"response_format « {forme} » non géré : json ou text")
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
        role, langue, fichier = modele_de(donnees.get("model"), "discussion")
        messages = donnees.get("messages")
        if not isinstance(messages, list) or not all(isinstance(m, dict) for m in messages):
            raise Erreur(400, "missing_input", "« messages » absent ou invalide")
        if role == "traduction":
            texte = next((texte_de(m) for m in reversed(messages) if m.get("role") == "user"), "")
            if not texte.strip():
                raise Erreur(400, "missing_input", "rien à traduire")
            reglages = donnees.get("chat_template_kwargs")
            langue = langue or str((reglages if isinstance(reglages, dict) else {}).get("target_lang", ""))
            # Une consigne PLaMo écrite à la main porte déjà sa langue.
            if langue or not texte.startswith("<|plamo:tag|>"):
                langue = langue_traduction(langue)
            demande = demande_traduction(texte, langue)
            for cle in ("stream", "stream_options", "max_tokens"):
                if donnees.get(cle) is not None:
                    demande[cle] = donnees[cle]
        else:
            demande = dict(donnees, model=role)
        with VERROU_TEXTE:
            preparer(role, fichier)
            reponse = appeler(role, "/v1/chat/completions", demande)
            if not demande.get("stream"):
                return self.envoyer(200, lire(role, reponse))
            with reponse:
                self.entetes(200, "text/event-stream")
                while True:
                    try:
                        bloc = reponse.read1(4096)
                    except OSError as erreur:
                        raise panne(role, erreur) from None
                    if not bloc:
                        break
                    self.wfile.write(bloc)
                    self.wfile.flush()

    def parler(self):
        donnees = self.json()
        modele_de(donnees.get("model"), "voix")
        texte = str(donnees.get("input") or "").strip()
        if not prononcable(texte):
            raise Erreur(400, "missing_input", "« input » vide")
        if len(texte) > MAX_TEXTE:
            raise Erreur(413, "text_too_long", f"« input » dépasse {MAX_TEXTE} caractères")
        fmt = str(donnees.get("response_format") or "mp3")
        if fmt not in MIMES:
            raise Erreur(400, "unsupported_format", f"response_format « {fmt} » non géré : {', '.join(MIMES)}")
        try:
            vitesse = float(donnees.get("speed") or 1.0)
        except (TypeError, ValueError):
            raise Erreur(400, "invalid_body", "« speed » invalide") from None
        voix = donnees.get("voice")
        choix = voix_et_langue(voix if isinstance(voix, str) else "", str(donnees.get("lang") or ""))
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

    def do_GET(self):
        self.traiter({"/health": Handler.sante, "/v1/models": Handler.modeles})

    def do_POST(self):
        self.traiter({"/v1/audio/transcriptions": Handler.ecouter, "/v1/chat/completions": Handler.discuter,
                      "/v1/audio/speech": Handler.parler, "/v1/pipeline": Handler.pipeline})

    def do_OPTIONS(self):  # question préalable d'un navigateur, pour les origines autorisées
        autorisee = self.headers.get("Origin") in ORIGINES
        self.send_response(204 if autorisee else 403)
        if autorisee:
            self.send_header("Access-Control-Allow-Origin", self.headers["Origin"])
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type")
        self.send_header("Content-Length", "0")
        self.end_headers()


if __name__ == "__main__":
    print(f"passerelle prete sur 0.0.0.0:{PORT}, cle {'demandee' if CLE else 'non demandee'}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
