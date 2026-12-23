"""A fake gateway that knows the connections of docs/spec-v2.md, for the panel's tests.

It speaks the shapes agreed with the gateway's side:
  GET  /moawee/v1/capabilities
  GET  /moawee/v1/connections              {"connections": [...]}
  POST /moawee/v1/connections              the connection, at the top level
  PUT  /moawee/v1/connections/<id>         the connection
  DELETE /moawee/v1/connections/<id>       {"deleted": "<id>"}
  POST /moawee/v1/connections/<id>/test    {"ok": true, "time_ms", "found"} or an error
  PUT  /moawee/v1/channels/<channel>       {"model": "<id>/<model>" | null}, {"locked"}, {"warm"}
Refusals are {"error": {"message", "type", "code"}}.

The "other programs" are a table of addresses: nothing is really called. Run alone, it plays a
machine with no engine of its own (a Windows PC): only the channels a connection serves exist.
Imported, it is given the machine's own channels (machine_connected.py). Like the real gateway, a channel
with no model of the machine's own is served by the first connected model until one is chosen.

Test routes: GET /__mode?ok|ancienne|ailleurs, /__recues, /__remise.
"""
import ipaddress
import json
import random
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import unquote, urlsplit

# What each program lists at GET <address>/models. Any other address does not answer.
PROGRAMMES = {
    "http://127.0.0.1:1234/v1": ["gemma-4-e4b", "qwen3.5-9b-instruct", "plamo-3-translate-1b",
                                 "text-embedding-nomic-embed-text-v1.5"],
    "http://127.0.0.1:11434/v1": ["llama4:8b", "translategemma:4b"],
    "http://203.0.113.9:1234/v1": ["big-remote-70b"],
}
# A program with a kind of its own says which channel each of its models serves.
STUDIOS = {"http://127.0.0.1:8000/mcp": {"gen_image": "image", "gen_video": "video", "gen_song": "music", "small_sfx": "sound"}}
TITRES = {"stt": "Speech to text", "tts": "Text to speech", "translation": "Translation", "llm": "Chat"}
GRAINS = {"stt": "whole", "tts": "sentences", "translation": "tokens", "llm": "tokens"}


class Refus(Exception):
    def __init__(self, http, code, message):
        super().__init__(message)
        self.http, self.code, self.message = http, code, message


class Monde:
    """Everything the fake gateway keeps. "propres" gives the machine's own channels, as
    /capabilities lists them: {channel: {"name", "model", "models", "streaming", "loaded"}}."""

    def __init__(self, propres=lambda: {}):
        self.propres = propres
        self.verrou = threading.Lock()
        self.remise()

    def remise(self):
        self.connexions, self.actifs, self.etats = {}, {}, {}
        self.mode, self.recues = "ok", []

    def etat(self, canal):
        return self.etats.setdefault(canal, {"locked": False, "warm": False})

    def local(self, adresse):
        hote = urlsplit(adresse).hostname or ""
        if hote == "localhost" or hote.endswith(".local"):
            return True
        try:
            ip = ipaddress.ip_address(hote)
        except ValueError:
            return False
        return ip.is_loopback or (ip.is_private and not ip.is_reserved and str(ip) != "203.0.113.9")

    def trouves(self, k):
        """(found models, None) or (None, the refusal) for a connection."""
        if k["kind"] != "openai" and k["address"] in STUDIOS:
            return [{"id": f"{k['id']}/{nom}", "model": nom, "channels": [canal], "hidden": False}
                    for nom, canal in STUDIOS[k["address"]].items() if canal in k["channels"]], None
        noms = PROGRAMMES.get(k["address"].rstrip("/"))
        if noms is None:
            return None, Refus(502, "connection_unreachable",
                               f"{k['name']} does not answer at {k['address']}: is the program running, "
                               "with its local server switched on?")
        liste = []
        for nom in noms:
            if "embed" in nom:  # embedding models are left out
                continue
            regle = k["models"].get(nom, {})
            devine = "translation" if "translat" in nom else "llm"
            canaux = [] if regle.get("hidden") else regle.get("channels") or (
                [devine] if devine in k["channels"] else ["llm"] if "llm" in k["channels"] else [])
            liste.append({"id": f"{k['id']}/{nom}", "model": nom, "channels": canaux, "hidden": bool(regle.get("hidden"))})
        return liste, None

    def fiche(self, k):
        liste, refus = self.trouves(k)
        return {"id": k["id"], "name": k["name"], "kind": k["kind"], "address": k["address"],
                "channels": k["channels"], "remote": k["remote"], "has_key": bool(k["key"]), "models": k["models"],
                "ok": refus is None, "time_ms": random.randint(8, 31) if refus is None else None,
                "error": None if refus is None else {"message": refus.message, "code": refus.code},
                "found": liste or []}

    def relies(self, canal):
        """The connected models that serve a channel: ["<id>/<model>", ...]."""
        idents = []
        for k in self.connexions.values():
            for m in self.trouves(k)[0] or []:
                if canal in m["channels"] and not m["hidden"]:
                    idents.append(m["id"])
        return idents

    def canaux(self):
        propres = self.propres()
        resultat = {}
        for canal in list(propres) + [c for c in TITRES if c not in propres]:
            lies = self.relies(canal)
            if self.actifs.get(canal) not in lies:
                self.actifs.pop(canal, None)
            if canal in propres:
                p = propres[canal]
                resultat[canal] = dict(p, model=self.actifs.get(canal) or p["model"], models=p["models"] + lies,
                                       **self.etat(canal))
            elif lies:
                # No model of its own for the channel: the chosen connected model, else the first one given.
                resultat[canal] = {"name": TITRES[canal], "model": self.actifs.get(canal) or lies[0], "models": lies,
                                   "streaming": GRAINS[canal], "loaded": False, **self.etat(canal)}
        return resultat

    # --- the changes

    def ajouter(self, corps):
        ident, nom = str(corps.get("id") or ""), str(corps.get("name") or "")
        if not ident or not nom or not corps.get("address"):
            raise Refus(400, "invalid_body", "expected: « id », « name », « kind », « address », « channels »")
        if ident in self.connexions:
            raise Refus(409, "connection_exists", f"there is already a connection « {ident} »")
        k = {"id": ident, "name": nom, "kind": corps.get("kind", "openai"), "address": str(corps["address"]),
             "channels": list(corps.get("channels") or []), "remote": corps.get("remote") is True,
             "key": str(corps.get("key") or ""), "models": {}}
        self.garder_locale(k)
        self.connexions[ident] = k
        return self.fiche(k)

    def garder_locale(self, k):
        if not k["remote"] and not self.local(k["address"]):
            raise Refus(403, "connection_not_local",
                        f"{k['address']} is neither this machine nor an address of the home network: what is "
                        "said and written would leave the home. Create the connection with \"remote\": true to "
                        "use it all the same.")

    def changer(self, ident, corps):
        k = self.trouver(ident)
        nouveau = dict(k)
        for champ in ("name", "kind", "address", "channels", "models", "remote"):
            if champ in corps:
                nouveau[champ] = corps[champ]
        if "key" in corps:  # absent: kept; "": removed
            nouveau["key"] = str(corps["key"] or "")
        self.garder_locale(nouveau)
        k.update(nouveau)
        return self.fiche(k)

    def trouver(self, ident):
        if ident not in self.connexions:
            raise Refus(404, "connection_not_found", f"this machine has no connection « {ident} »")
        return self.connexions[ident]

    def retirer(self, ident):
        self.trouver(ident)
        del self.connexions[ident]
        for canal, actif in list(self.actifs.items()):
            if actif.startswith(ident + "/"):
                del self.actifs[canal]
        return {"deleted": ident}

    def essayer(self, ident):
        liste, refus = self.trouves(self.trouver(ident))
        if refus:
            raise refus
        return {"ok": True, "time_ms": random.randint(8, 31), "found": liste}

    def regler(self, canal, corps):
        canaux = self.canaux()
        if canal not in canaux:
            raise Refus(404, "channel_not_found", f"this machine has no channel « {canal} »")
        titre = canaux[canal]["name"]
        if "model" in corps:
            if self.etat(canal)["locked"]:
                raise Refus(409, "channel_locked", f"{titre} is locked: unlock it before changing its model.")
            if corps["model"] is None:
                self.actifs.pop(canal, None)
            elif corps["model"] in self.relies(canal):
                self.actifs[canal] = corps["model"]
            else:
                raise Refus(404, "model_not_found", f"no connected model « {corps['model']} » serves {titre}")
        for champ in ("locked", "warm"):
            if isinstance(corps.get(champ), bool):
                if corps[champ] and self.actifs.get(canal):
                    raise Refus(409, "connected_model", f"{titre} is served by another program: MoaWee does not "
                                                        "hold its model, so it can neither lock it nor keep it warm.")
                self.etat(canal)[champ] = corps[champ]
        return dict(self.canaux()[canal], warnings=[])


def handler(monde):
    class Passerelle(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def envoyer(self, code, corps):
            corps = json.dumps(corps).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)

        def refuser(self, refus):
            genre = "invalid_request_error" if refus.http < 500 else "server_error"
            self.envoyer(refus.http, {"error": {"message": refus.message, "type": genre, "code": refus.code}})

        def corps(self):
            longueur = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(longueur)) if longueur else {}

        def traiter(self, methode):
            chemin, _, valeur = self.path.partition("?")
            morceaux = [unquote(m) for m in chemin.strip("/").split("/")]
            try:
                if methode == "GET" and chemin == "/__mode":
                    monde.mode = valeur
                    return self.envoyer(200, {"mode": valeur})
                if methode == "GET" and chemin == "/__recues":
                    return self.envoyer(200, {"recues": monde.recues, "actifs": monde.actifs,
                                              "connexions": list(monde.connexions.values())})
                if methode == "GET" and chemin == "/__remise":
                    monde.remise()
                    return self.envoyer(200, {})
                if methode == "GET" and chemin == "/health":
                    return self.envoyer(200, {"status": "ok", "version": "0.3.0"})
                if morceaux[:2] != ["moawee", "v1"]:
                    raise Refus(404, "not_found", "chemin inconnu")
                reste = morceaux[2:]
                donnees = self.corps() if methode in ("POST", "PUT") else None
                if methode != "GET":
                    monde.recues.append([methode, chemin, donnees])
                with monde.verrou:
                    if methode == "GET" and reste == ["capabilities"]:
                        return self.envoyer(200, {"server": "moawee", "version": "0.3.0", "spec": 2,
                                                  "machine": {"os": "windows", "arch": "amd64", "cores": 24,
                                                              "memory_mb": 65443, "tier": "large"},
                                                  "channels": monde.canaux()})
                    if methode == "PUT" and len(reste) == 2 and reste[0] == "channels":
                        if monde.mode == "ancienne" and "model" in donnees:
                            raise Refus(400, "invalid_body", "expected: « locked » and/or « warm », true or false")
                        return self.envoyer(200, monde.regler(reste[1], donnees))
                    if reste[:1] != ["connections"] or monde.mode == "ancienne":
                        raise Refus(404, "not_found", "chemin inconnu")
                    if monde.mode == "ailleurs":
                        raise Refus(403, "local_only", "connections are set from the machine itself only: "
                                                       "use its administration page")
                    if methode == "GET" and len(reste) == 1:
                        return self.envoyer(200, {"connections": [monde.fiche(k) for k in monde.connexions.values()]})
                    if methode == "POST" and len(reste) == 1:
                        return self.envoyer(201, monde.ajouter(donnees))
                    if methode == "PUT" and len(reste) == 2:
                        return self.envoyer(200, monde.changer(reste[1], donnees))
                    if methode == "DELETE" and len(reste) == 2:
                        return self.envoyer(200, monde.retirer(reste[1]))
                    if methode == "POST" and len(reste) == 3 and reste[2] == "test":
                        return self.envoyer(200, monde.essayer(reste[1]))
                    raise Refus(404, "not_found", "chemin inconnu")
            except Refus as refus:
                self.refuser(refus)

        def do_GET(self):
            self.traiter("GET")

        def do_POST(self):
            self.traiter("POST")

        def do_PUT(self):
            self.traiter("PUT")

        def do_DELETE(self):
            self.traiter("DELETE")

        def log_message(self, *args):
            pass

    return Passerelle


if __name__ == "__main__":
    port = int(sys.argv[1])
    serveur = ThreadingHTTPServer(("127.0.0.1", port), handler(Monde()))
    serveur.daemon_threads = True
    print(f"fausse passerelle : http://127.0.0.1:{port}", flush=True)
    serveur.serve_forever()
