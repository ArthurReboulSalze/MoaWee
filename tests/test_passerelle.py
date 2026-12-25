"""Tests de la passerelle avec de faux services : python -m unittest discover tests"""
import ast
import base64
import contextlib
import copy
import http.client
import importlib.util
import io
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(RACINE / "pipeline"), str(RACINE)]
import connections  # noqa: E402
os.environ.pop("MOAWEE_MEASURES", None)  # each test has its own file, next to its state
import passerelle  # noqa: E402
from tests.test_live import noise as silence, voice  # noqa: E402

# What the tests expect is a machine that has its engines and the memory of the 4 GB board,
# whatever machine runs them: Windows has no engine, and gives its real memory.
passerelle.MOTEURS = True
passerelle.memoire_totale = lambda: 3847
passerelle.LOURDS = {nom for nom in passerelle.CATALOGUE if passerelle.est_lourd(nom)}

RECU = []        # (rôle, chemin, corps) de chaque demande arrivée aux faux services
PANNES = set()   # rôles qui doivent échouer
CHARGES = set()  # modèles de texte « en mémoire » quand la passerelle pilote la machine
# Gate of the streaming tests. While it is closed, a fake text model stops after its first
# word and the fake voice before its second sentence: what the client has by then came
# piece by piece. A gate nobody opens cuts the answer short, so the test fails.
SUITE = threading.Event()
SUITE.set()


def faux_service(role):
    class Faux(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def rendre(self, code, corps, mime="application/json"):
            corps = corps if isinstance(corps, bytes) else json.dumps(corps).encode()
            self.send_response(code)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(corps)))
            self.end_headers()
            self.wfile.write(corps)

        def do_GET(self):  # /health : prêt seulement si le modèle est chargé
            self.rendre(200 if role in CHARGES else 503, {"status": "ok"})

        def do_POST(self):
            corps = self.rfile.read(int(self.headers["Content-Length"]))
            RECU.append((role, self.path, corps if role == "transcription" else json.loads(corps)))
            if role in PANNES:
                return self.rendre(500, {"error": "panne voulue"})
            if role == "transcription":
                return self.rendre(200, {"text": "" if corps == b"silence" else "Bonjour. Il fait beau."})
            demande = json.loads(corps)
            if role == "voix":
                if sum(recu[0] == "voix" for recu in RECU) > 1 and not SUITE.wait(5):
                    return self.rendre(500, {"error": "gate left closed"})
                return self.rendre(200, b"AUDIO:" + demande["input"].encode(), "audio/ogg")
            mots = ["Hello. ", "Nice ", "weather."] if role == "traduction" else ["Salut. ", "Oui ", "!"]
            if not demande.get("stream"):
                return self.rendre(200, {"choices": [{"finish_reason": "stop",
                                                      "message": {"role": "assistant", "content": "".join(mots)}}]})
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            for mot in mots:
                self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": mot}}]}).encode() + b"\n\n")
                if mot == mots[0] and not SUITE.wait(5):
                    return
            if "coupure" in PANNES:
                return
            self.wfile.write(b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')
    return Faux


PROGRAMME = {}             # how the fake program behaves, set again by each test
LENT = threading.Event()   # closed, the fake program does not give its list of models
LENT.set()
MODELES_DU_PROGRAMME = ("gemma-4-e4b", "google/translategemma-4b", "text-embedding-nomic-embed-text-v1.5",
                        "whisper-large-v3", "kokoro")


class Programme(BaseHTTPRequestHandler):
    """A fake OpenAI-compatible program, as a connection reaches it: LM Studio with « lmstudio »,
    another MoaWee with « moawee », any other without."""

    def log_message(self, *args):
        pass

    def rendre(self, code, corps, mime="application/json"):
        corps = corps if isinstance(corps, bytes) else json.dumps(corps).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(corps)))
        self.end_headers()
        self.wfile.write(corps)

    def do_GET(self):
        PROGRAMME["vus"].append(self.path)
        if PROGRAMME.get("cle") and self.headers.get("Authorization") != "Bearer " + PROGRAMME["cle"]:
            return self.rendre(401, {"error": {"message": "Invalid API key", "code": "invalid_api_key"}})
        if self.path == "/v1/models":
            with contextlib.suppress(OSError):  # the gateway may have stopped waiting
                LENT.wait(5) and self.rendre(200, {"object": "list", "data": PROGRAMME["modeles"]})
            return
        if self.path == "/api/v0/models" and "lmstudio" in PROGRAMME:
            return self.rendre(200, {"object": "list", "data": PROGRAMME["lmstudio"]})
        if self.path == "/moawee/v1/capabilities" and PROGRAMME.get("moawee"):
            return self.rendre(200, {"server": "moawee", "version": "0.2.0", "spec": 2})
        self.rendre(404, {"error": "Unexpected endpoint or method."})

    def do_POST(self):
        corps = self.rfile.read(int(self.headers["Content-Length"]))
        PROGRAMME["entetes"] = dict(self.headers)
        if self.path == "/v1/audio/transcriptions":
            RECU.append(("programme", self.path, corps))
            return self.rendre(200, {"text": "Heard elsewhere."})
        demande = json.loads(corps)
        RECU.append(("programme", self.path, demande))
        if demande["model"] == "absent":
            return self.rendre(404, {"error": {"message": "No such model", "type": "invalid_request_error",
                                               "code": "model_not_found"}})
        if self.path == "/v1/audio/speech":
            return self.rendre(200, b"WAV:" + demande["input"].encode(), "audio/wav")
        mots = ["Bonjour ", "du ", "programme."]
        if not demande.get("stream"):
            return self.rendre(200, {"choices": [{"finish_reason": "stop",
                                                  "message": {"role": "assistant", "content": "".join(mots)}}]})
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.end_headers()
        for mot in mots:
            self.wfile.write(b"data: " + json.dumps({"choices": [{"delta": {"content": mot}}]}).encode() + b"\n\n")
            if mot == mots[0] and not SUITE.wait(5):
                return
        if "coupure" in PANNES:
            return
        self.wfile.write(b'data: {"choices": [{"delta": {}, "finish_reason": "stop"}]}\n\ndata: [DONE]\n\n')


def demarrer(handler):
    serveur = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    serveur.daemon_threads = True
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    return serveur


def formulaire(**champs):
    corps = b""
    for nom, valeur in champs.items():
        fichier = '; filename="a.wav"' if nom == "file" else ""
        corps += (f'--XX\r\nContent-Disposition: form-data; name="{nom}"{fichier}\r\n\r\n').encode()
        corps += (valeur if isinstance(valeur, bytes) else valeur.encode()) + b"\r\n"
    return corps + b"--XX--\r\n", "multipart/form-data; boundary=XX"


VRAI_SYSTEMCTL = passerelle.systemctl


class Passerelle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.serveurs = {role: demarrer(faux_service(role)) for role in list(passerelle.SERVICES)}
        cls.adresses = {r: f"http://127.0.0.1:{s.server_address[1]}" for r, s in cls.serveurs.items()}
        cls.passerelle = demarrer(passerelle.Handler)
        cls.etat = Path(tempfile.mkdtemp()) / "moawee" / "state.json"  # never this machine's own states
        cls.programme = demarrer(Programme)
        cls.adresse = f"http://127.0.0.1:{cls.programme.server_address[1]}/v1"  # where the fake program answers

    @classmethod
    def tearDownClass(cls):
        for serveur in [*cls.serveurs.values(), cls.passerelle, cls.programme]:
            serveur.shutdown()
            serveur.server_close()
        shutil.rmtree(cls.etat.parent.parent)

    def setUp(self):
        RECU.clear()
        PANNES.clear()
        passerelle.SERVICES.update(self.adresses)
        passerelle.CLE, passerelle.ORIGINES, passerelle.PILOTE = "", set(), False
        passerelle.SYSTEMD = True  # these tests play the Orange Pi, wherever they run
        passerelle.FICHIER_ETAT = self.etat
        passerelle.ECHECS.clear()
        passerelle.ARRETES.clear()
        passerelle.MESURES = None  # nothing measured
        self.etat.with_name("measures.json").unlink(missing_ok=True)
        self.etats()  # nothing locked, nothing warm
        self.etat.with_name("connections.json").unlink(missing_ok=True)
        self.redemarrer()  # no connection, and never this machine's own
        PROGRAMME.clear()
        PROGRAMME.update(vus=[], modeles=[{"id": nom, "object": "model", "owned_by": "organization_owner"}
                                          for nom in MODELES_DU_PROGRAMME])
        self.client = http.client.HTTPConnection("127.0.0.1", self.passerelle.server_address[1], timeout=10)
        self.addCleanup(self.client.close)

    def redemarrer(self):
        """The connections as a gateway that starts finds them in their file."""
        passerelle.CONNEXIONS = connections.Connections(self.etat.with_name("connections.json"),
                                                        passerelle.CANAUX_SERVIS, passerelle.studios.KINDS)
        return passerelle.CONNEXIONS

    def demander(self, methode, chemin, corps=None, entetes=None):
        self.client.request(methode, chemin, corps, entetes or {})
        reponse = self.client.getresponse()
        return reponse, reponse.read()

    def json(self, chemin, donnees, **entetes):
        return self.demander("POST", chemin, json.dumps(donnees).encode(),
                             {"Content-Type": "application/json", **entetes})

    def form(self, chemin, **champs):
        corps, mime = formulaire(**champs)
        return self.demander("POST", chemin, corps, {"Content-Type": mime})

    def evenements(self, donnees):
        lignes = [l[6:] for l in donnees.decode().split("\n") if l.startswith("data: ")]
        return [json.loads(l) for l in lignes if l != "[DONE]"]

    def erreur(self, resultat, http_attendu, code):
        reponse, corps = resultat
        self.assertEqual((reponse.status, json.loads(corps)["error"]["code"]), (http_attendu, code))

    # --- modèles et accès

    def test_modeles(self):
        _, corps = self.demander("GET", "/v1/models")
        noms = [m["id"] for m in json.loads(corps)["data"]]
        self.assertEqual(noms, ["transcription", "voix", "plamo-3-translate", "lfm3-1.7b", "qwen3.5-2b",
                                "ministral-3-3b", "gemma-4-e2b", "cohere-transcribe-2.0-nano", "piper", "kokoro"])
        donnees = json.loads(corps)["data"]
        lourds = [m["id"] for m in donnees if m.get("lourd")]
        self.assertEqual(lourds, ["ministral-3-3b", "gemma-4-e2b"])
        self.assertEqual({m["id"]: m.get("role") for m in donnees if "role" in m}["plamo-3-translate"], "traduction")
        self.assertTrue(all("memoire_mo" in m for m in donnees if m["id"] not in ("transcription", "voix")))

    def test_page_web_refusee_sauf_origine_permise(self):
        corps = {"messages": [{"role": "user", "content": "x"}]}
        self.erreur(self.json("/v1/chat/completions", corps, Origin="http://mal.test"), 403, "origin_refused")
        passerelle.ORIGINES = {"http://bon.test"}
        reponse, _ = self.json("/v1/chat/completions", corps, Origin="http://bon.test")
        self.assertEqual((reponse.status, reponse.getheader("Access-Control-Allow-Origin")), (200, "http://bon.test"))

    def test_cle(self):
        passerelle.CLE = "abc"
        self.erreur(self.demander("GET", "/v1/models"), 401, "invalid_api_key")
        reponse, _ = self.demander("GET", "/v1/models", entetes={"Authorization": "Bearer abc"})
        self.assertEqual(reponse.status, 200)

    def test_la_connexion_sert_encore_apres_une_erreur(self):
        self.erreur(self.json("/v1/rien", {"x": "y" * 1000}), 404, "not_found")
        self.assertEqual(self.demander("GET", "/health")[0].status, 200)

    # --- transcription

    def test_transcription(self):
        _, corps = self.form("/v1/audio/transcriptions", file=b"RI\r\n\x00\xff", model="whisper-1", language="fr")
        self.assertEqual(json.loads(corps), {"text": "Bonjour. Il fait beau."})
        self.assertEqual(RECU, [("transcription", "/v1/audio/transcriptions?language=fr", b"RI\r\n\x00\xff")])

    def test_transcription_en_flux(self):
        _, corps = self.form("/v1/audio/transcriptions", file=b"x", stream="true")
        self.assertEqual([e["type"] for e in self.evenements(corps)], ["transcript.text.delta", "transcript.text.done"])

    def test_transcription_refus(self):
        self.erreur(self.form("/v1/audio/transcriptions", language="fr"), 400, "missing_input")
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x", response_format="srt"), 400, "unsupported_format")
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x", model="gpt-9"), 404, "model_not_found")
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x", model="voix"), 400, "model_not_supported")

    # --- audio sent while the user speaks (live.py has its own tests)

    ECOUTE = "/moawee/v1/transcriptions"

    def ouvrir_ecoute(self, **donnees):
        reponse, corps = self.json(self.ECOUTE, donnees)
        self.assertEqual(reponse.status, 200, corps)
        return f"{self.ECOUTE}/{json.loads(corps)['id']}"

    def test_a_session_from_the_first_sound_to_the_whole_text(self):
        session, son = self.ouvrir_ecoute(language="fr", clean=True), silence(1) + voice(6) + silence(1) + voice(2)
        flux = http.client.HTTPConnection("127.0.0.1", self.passerelle.server_address[1], timeout=10)
        self.addCleanup(flux.close)
        flux.request("GET", session + "/events")
        evenements = flux.getresponse()
        self.assertEqual(evenements.getheader("Content-Type"), "text/event-stream")
        for debut in range(0, 256_000, 32_000):
            reponse, corps = self.demander("POST", f"{session}/audio?at={debut}", son[debut:debut + 32_000])
            self.assertEqual((reponse.status, json.loads(corps)), (200, {"received": debut + 32_000}))
        recu = b""
        while b"delta" not in recu:  # the user is still speaking
            recu += evenements.readline()
        self.demander("POST", session + "/audio", son[256_000:])
        reponse, corps = self.demander("POST", session + "/close")
        texte = "Bonjour. Il fait beau. Bonjour. Il fait beau."
        self.assertEqual((reponse.status, json.loads(corps)), (200, {"text": texte, "duration_s": 10.0}))
        self.assertEqual(self.evenements(recu + evenements.read())[-1], {"type": "transcript.text.done", "text": texte, "duration_s": 10.0})
        self.assertTrue(all(chemin == "/v1/audio/transcriptions?language=fr&clean=1" and corps[:4] == b"RIFF"
                            for _, chemin, corps in RECU))
        for reprise in ({"Last-Event-ID": "1"}, {}):  # a client that comes back is told what it missed
            reponse, corps = self.demander("GET", session + "/events", entetes=reprise)
            finaux = [e for e in self.evenements(corps) if not e["type"].endswith("partial")]
            self.assertEqual(finaux[-1]["text"], texte)

    def test_a_session_through_another_program(self):
        self.relier(channels=["stt"])
        session = self.ouvrir_ecoute(model="lm/whisper-large-v3", partials=False)
        self.demander("POST", session + "/audio", silence(1) + voice(2))
        self.assertEqual(json.loads(self.demander("POST", session + "/close")[1])["text"], "Heard elsewhere.")
        self.assertEqual([recu[0] for recu in RECU], ["programme"])

    def test_what_a_session_refuses(self):
        self.erreur(self.json(self.ECOUTE, {"rate": 1}), 400, "invalid_body")
        self.erreur(self.json(self.ECOUTE, {"model": "gpt-9"}), 404, "model_not_found")
        self.erreur(self.json(self.ECOUTE, {"model": "voix"}), 400, "model_not_supported")
        self.erreur(self.json(self.ECOUTE, {}, Origin="http://mal.test"), 403, "origin_refused")
        self.erreur(self.demander("POST", self.ECOUTE + "/nobody/audio", b"xx"), 404, "session_not_found")
        self.erreur(self.demander("POST", self.ECOUTE + "/nobody/other", b"xx"), 404, "not_found")
        session = self.ouvrir_ecoute()
        self.erreur(self.demander("POST", session + "/audio?at=10", b"xx"), 409, "audio_gap")
        self.erreur(self.demander("POST", session + "/audio?at=-1", b"xx"), 400, "invalid_body")
        self.assertEqual(self.demander("DELETE", session)[0].status, 200)
        self.erreur(self.demander("GET", session + "/events"), 404, "session_not_found")
        self.assertEqual(self.demander("POST", self.ECOUTE)[0].status, 200)  # no body: nothing is required

    def test_a_session_that_fails_gives_what_it_heard(self):
        session = self.ouvrir_ecoute(partials=False)
        self.demander("POST", session + "/audio", silence(1) + voice(6) + silence(1))
        with self.demander_flux(session + "/events") as flux:
            self.assertIn(b"delta", flux.readline() + flux.readline())
        PANNES.add("transcription")
        self.demander("POST", session + "/audio", voice(2))
        with mock.patch.object(passerelle.live, "TRIES", 1):
            reponse, corps = self.demander("POST", session + "/close")
        self.assertEqual((reponse.status, json.loads(corps)["text"], json.loads(corps)["error"]["code"]),
                         (502, "Bonjour. Il fait beau.", "service_error"))

    @contextlib.contextmanager
    def demander_flux(self, chemin):
        client = http.client.HTTPConnection("127.0.0.1", self.passerelle.server_address[1], timeout=10)
        try:
            client.request("GET", chemin)
            yield client.getresponse()
        finally:
            client.close()

    # --- discussion et traduction

    def test_discussion(self):
        _, corps = self.json("/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}], "top_p": 0.5})
        self.assertEqual(json.loads(corps)["choices"][0]["message"]["content"], "Salut. Oui !")
        self.assertEqual((RECU[0][0], RECU[0][2]["top_p"]), ("discussion", 0.5))

    def test_discussion_en_flux(self):
        _, corps = self.json("/v1/chat/completions",
                             {"model": "discussion", "stream": True, "messages": [{"role": "user", "content": "x"}]})
        self.assertTrue(corps.rstrip().endswith(b"data: [DONE]"))

    def test_traduction_par_nom_de_modele(self):
        self.json("/v1/chat/completions", {"model": "traduction:en", "temperature": 1, "messages": [
            {"role": "system", "content": "Traduis."},
            {"role": "user", "content": [{"type": "text", "text": "Bonjour"}]}]})
        role, _, demande = RECU[0]
        self.assertEqual(role, "traduction")
        self.assertEqual(demande["messages"], [{"role": "user", "content": "Bonjour"}])
        self.assertEqual((demande["chat_template_kwargs"], demande["temperature"]), ({"target_lang": "en"}, 0))

    def test_traduction_langue_inconnue_ou_absente(self):
        for modele, code in (("traduction:xx", "unsupported_language"), ("traduction", "missing_language")):
            self.erreur(self.json("/v1/chat/completions", {
                "model": modele, "messages": [{"role": "user", "content": "x"}]}), 400, code)
        self.assertEqual(RECU, [])

    def test_consigne_plamo_ecrite_a_la_main(self):
        consigne = ("<|plamo:tag|>dataset<|plamo:msg|>translation<|plamo:tag|>input<|plamo:msg|>Bonjour"
                    "<|plamo:tag|>output<|plamo:key|>lang<|plamo:val|>en<|plamo:msg|>")
        reponse, _ = self.json("/v1/chat/completions", {
            "model": "plamo-3-translate", "messages": [{"role": "user", "content": consigne}]})
        self.assertEqual(reponse.status, 200)
        self.assertEqual(RECU[0][2]["messages"], [{"role": "user", "content": consigne}])
        self.assertEqual(RECU[0][2]["chat_template_kwargs"], {})

    # --- un seul modèle de texte en mémoire

    def piloter(self, *charges, dictee=True):
        """Fait croire à la passerelle qu'elle tourne sur la machine, avec ces modèles chargés
        (et la transcription et la voix, sauf dictee=False)."""
        CHARGES.clear()
        CHARGES.update(charges)
        if dictee:
            CHARGES.update({"transcription", "voix"})
        commandes = []
        roles = {unite: role for role, unite in passerelle.UNITES.items()}

        def systemctl(action, unite):
            commandes.append(f"{action} {unite}")
            (CHARGES.discard if action == "stop" else CHARGES.add)(roles[unite])

        dossier = Path(tempfile.mkdtemp()) / "chat"  # its parent stands for the home folder
        self.addCleanup(shutil.rmtree, dossier.parent)
        (dossier / "models").mkdir(parents=True)
        for fichier in passerelle.MODELES_DISCUSSION.values():
            (dossier / "models" / fichier).touch()
        (dossier / "chat.env").write_text("MODELE=LFM3-1.7B-QAD-Q4_0.gguf\n", encoding="utf-8")
        avant = passerelle.systemctl, passerelle.CHAT, passerelle.memoire_libre
        self.addCleanup(lambda: setattr(passerelle, "systemctl", avant[0]) or setattr(passerelle, "CHAT", avant[1])
                        or setattr(passerelle, "memoire_libre", avant[2]))
        passerelle.PILOTE, passerelle.systemctl, passerelle.CHAT = True, systemctl, dossier
        # Libre sur l'Orange Pi avec PLaMo, la transcription et la voix chargés (20/12/2026).
        self.libre = 2200
        passerelle.memoire_libre = lambda: self.libre
        return commandes, dossier

    def demander_modele(self, modele):
        return self.json("/v1/chat/completions", {"model": modele, "messages": [{"role": "user", "content": "x"}]})

    def sans_systemd(self, *charges, memoire=3847, **options):
        """machine(), where the gateway holds the engines: a fake launcher whose engines take memory."""
        _, dossier = self.machine(*charges, memoire=memoire, **options)
        test, prend = self, {"plamo.service": 750, "chat.service": 1500, "transcription.service": 450, "voix.service": 350}

        class Lanceur:
            vus, morts = [], {}

            def run(self, action, unite):
                role = next(role for role, nom in passerelle.UNITES.items() if nom == unite)
                self.vus.append(f"{action} {role}")
                if action != "start" and role in CHARGES:
                    CHARGES.discard(role)
                    test.libre += prend[unite]
                if action != "stop" and unite not in self.morts and role not in CHARGES:
                    passerelle.commande(unite)
                    CHARGES.add(role)
                    test.libre -= prend[unite]

            def failed(self, unite):
                return self.morts.get(unite)

            def alive(self, unite):
                return True

            def memory(self, unite):
                return prend[unite]

        lanceur = Lanceur()
        lanceur.vus, lanceur.morts = [], {}
        for nom, valeur in {"SYSTEMD": False, "LANCEUR": lanceur, "MAISON": dossier.parent, "systemctl": VRAI_SYSTEMCTL}.items():
            self.addCleanup(setattr, passerelle, nom, getattr(passerelle, nom))
            setattr(passerelle, nom, valeur)
        serveur = dossier.parent / "llama-server"
        serveur.touch()
        (self.etat.parent / "machine.json").write_text(json.dumps({"llama_server": str(serveur)}), encoding="utf-8")
        self.addCleanup((self.etat.parent / "machine.json").unlink)
        return lanceur, dossier

    def test_without_systemd_the_gateway_starts_the_engines_itself(self):
        lanceur, dossier = self.sans_systemd("traduction")
        self.libre = 5000
        self.assertEqual(self.demander_modele("lfm3-1.7b")[0].status, 200)
        self.assertEqual(lanceur.vus, ["start discussion"])  # the memory takes both text models: both stay
        self.assertEqual(self.demander_modele("traduction:en")[0].status, 200)
        self.assertEqual(lanceur.vus, ["start discussion"])
        # An engine that dies while it loads: said at once, with its last words, not after the longest wait.
        CHARGES.discard("discussion")
        lanceur.morts["chat.service"] = "it stopped with code 1: out of memory"
        debut = time.monotonic()
        self.erreur(self.demander_modele("lfm3-1.7b"), 503, "service_unavailable")
        self.assertLess(time.monotonic() - debut, 5)
        # Its files are not there: the engine is not started, and the reason is given.
        shutil.rmtree(dossier.parent / "piper")
        with self.assertRaisesRegex(passerelle.launcher.EngineError, "the files of piper are not on this machine$"):
            passerelle.commande("voix.service")
        listed = lambda: [m["id"] for m in passerelle.liste_modeles()]
        self.assertIn("plamo-3-translate", listed())
        shutil.rmtree(passerelle.dossier("plamo-3-translate"))
        self.assertNotIn("plamo-3-translate", listed())

    def test_room_is_made_with_what_loads_again_the_fastest(self):
        lanceur, _ = self.sans_systemd("traduction")
        for nom, temps in (("plamo-3-translate", 7), ("piper", 2), ("cohere-transcribe-2.0-nano", 1.6)):
            passerelle.mesures().loaded(nom, temps)
        self.libre = 1100  # 700 MB short of the chat model and its margin
        self.assertEqual(self.demander_modele("lfm3-1.7b")[0].status, 200)
        self.assertEqual(lanceur.vus, ["stop transcription", "stop voix", "start discussion"])
        # What is kept warm leaves last, and what is locked never does.
        for etats, partis in (({"stt": {"warm": True}}, ["stop voix", "stop traduction"]),
                              ({"stt": {"locked": True}, "tts": {"locked": True}}, ["stop traduction"])):
            CHARGES.clear()
            CHARGES.update({"transcription", "voix", "traduction"})
            self.libre = 1100
            lanceur.vus.clear()
            self.etats(**etats)
            self.assertEqual(self.demander_modele("lfm3-1.7b")[0].status, 200)
            self.assertEqual(lanceur.vus, [*partis, "start discussion"])
        # A dictation that needs room takes it the same way, and a refusal keeps its figures.
        CHARGES.clear()
        CHARGES.add("discussion")
        self.libre = 200
        self.etats(llm={"locked": True})
        self.assertEqual(self.refus(self.regler("stt", loaded=True))[:2], (503, "model_locked"))
        self.etats()
        lanceur.vus.clear()
        self.assertEqual(self.regler("stt", loaded=True)[0], 200)
        self.assertEqual(lanceur.vus, ["stop discussion", "start transcription"])

    def test_the_time_each_model_takes_to_load_is_measured_and_said(self):
        self.machine("traduction")
        self.assertNotIn("load_s", self.canaux()["llm"])  # never loaded, and the speed of the disk is not known
        self.assertEqual(self.demander_modele("lfm3-1.7b")[0].status, 200)
        self.assertGreaterEqual(passerelle.mesures().load_s("lfm3-1.7b"), 0)
        for temps in (5.4, 15.2, 5.6):
            passerelle.mesures().loaded("lfm3-1.7b", temps)
        self.assertEqual(self.canaux()["llm"]["load_s"], 5.5)
        fiche = next(m for m in json.loads(self.demander("GET", "/v1/models")[1])["data"] if m["id"] == "lfm3-1.7b")
        self.assertEqual(fiche["measured"], {"load_s": 5.5})
        passerelle.MESURES = None  # the gateway starts again
        self.assertEqual(self.canaux()["llm"]["load_s"], 5.5)

    def test_a_benchmark_has_the_machine_to_itself_and_its_result_is_used(self):
        lanceur, _ = self.sans_systemd("traduction")
        vus = []

        def mesure(moteur, port, moteurs, unite, regler, son):
            regler({"write": 3, "read": 5})
            vus.append((moteur, sorted(CHARGES & set(passerelle.UNITES)), moteurs.what(unite)[0]))
            return {"threads": {"write": 3, "read": 5}, "write_tps": 9.1, "tried": [{"write": 3}]}, [5.4, 1.0]

        with mock.patch.object(passerelle.benchmark, "run", mesure):
            reponse, corps = self.json("/moawee/v1/benchmarks", {"model": "lfm3-1.7b"})
            self.assertEqual((reponse.status, json.loads(corps)["measured"]["write_tps"]), (200, 9.1))
            self.assertIs(json.loads(corps)["applied"], True)
            self.assertEqual(vus[0][:2], ("llama.cpp", []))  # every engine had left
            self.assertIn("traduction", CHARGES)             # and those that ran are back
            for corps, attendu in (({"model": "nothing"}, (400, "invalid_body")), ({}, (400, "invalid_body"))):
                self.assertEqual(self.refus(self.json("/moawee/v1/benchmarks", corps))[:2], attendu)
            self.etats(stt={"locked": True})
            self.assertEqual(self.refus(self.json("/moawee/v1/benchmarks", {"model": "lfm3-1.7b"}))[:2], (409, "channel_locked"))
            self.etats()
        commande = passerelle.depart_de("lfm3-1.7b", 9000)[0]
        self.assertEqual((commande[commande.index("-t") + 1], commande[commande.index("-tb") + 1]), ("3", "5"))
        fichier = self.etat.parent / "machine.json"  # what the machine's owner wrote goes first
        fichier.write_text(json.dumps(dict(json.loads(fichier.read_text()), threads={"lfm3-1.7b": {"write": 6, "read": 7}})))
        commande = passerelle.depart_de("lfm3-1.7b", 9000)[0]
        self.assertEqual(commande[commande.index("-t") + 1], "6")
        with mock.patch.object(passerelle.benchmark, "run", mesure):
            self.assertIs(json.loads(self.json("/moawee/v1/benchmarks", {"model": "lfm3-1.7b"})[1])["applied"], False)
        fiche = next(m for m in json.loads(self.demander("GET", "/v1/models")[1])["data"] if m["id"] == "lfm3-1.7b")
        self.assertEqual((fiche["measured"]["load_s"], "tried" in fiche["measured"]), (5.4, False))

    def test_a_refusal_is_read_even_when_the_body_was_not(self):
        """Closed on an unread body, the connection was reset and the refusal lost, now and then."""
        with socket.create_connection(self.passerelle.server_address[:2], timeout=5) as client:
            client.sendall(b"POST /nowhere HTTP/1.1\r\nHost: x\r\nContent-Length: 20000\r\n\r\n")
            time.sleep(0.1)
            client.sendall(b"x" * 10000)
            time.sleep(0.1)
            client.sendall(b"x" * 10000)
            time.sleep(0.1)
            self.assertIn(b"404", client.recv(100))

    def test_what_threads_share_is_made_once(self):
        """Seen on a phone: its gateway was linked to its host and said it had none, after a start where two
        threads had each made a network."""
        for nom, module, classe, donner in (
                ("RESEAU", passerelle.network, "Network", passerelle.reseau),
                ("CONNEXIONS", passerelle.connections, "Connections", passerelle.connexions),
                ("LANCEUR", passerelle.launcher, "Launcher", passerelle.lanceur),
                ("MESURES", passerelle.measures, "Measures", passerelle.mesures)):
            with self.subTest(nom), mock.patch.object(passerelle, nom, None), mock.patch.object(
                    module, classe, side_effect=lambda *_, **__: time.sleep(0.05) or object()) as fabrique:
                recus = []
                fils = [threading.Thread(target=lambda: recus.append(donner())) for _ in range(4)]
                for fil in fils:
                    fil.start()
                for fil in fils:
                    fil.join()
                self.assertEqual((fabrique.call_count, len(set(map(id, recus)))), (1, 1))

    def test_the_reserve_is_what_the_machine_really_keeps(self):
        self.machine(memoire=5529)
        for nom in ("RESERVE_MO", "LOURDS"):
            self.addCleanup(setattr, passerelle, nom, getattr(passerelle, nom))
        self.libre = 3500  # a phone at rest, no engine running
        passerelle.reserver()
        self.assertEqual((passerelle.RESERVE_MO, passerelle.LOURDS), (2029, {"ministral-3-3b", "gemma-4-e2b"}))
        self.libre = 5400
        passerelle.RESERVE_MO = 700
        passerelle.reserver()
        self.assertEqual((passerelle.RESERVE_MO, passerelle.LOURDS), (700, set()))

    def test_traduire_decharge_la_discussion(self):
        commandes, _ = self.piloter("discussion")
        self.assertEqual(self.demander_modele("traduction:en")[0].status, 200)
        self.assertEqual(commandes, ["stop chat.service", "start plamo.service"])

    def test_changer_de_modele_de_discussion(self):
        commandes, dossier = self.piloter("traduction")
        self.assertEqual(self.demander_modele("qwen3.5-2b")[0].status, 200)
        self.assertEqual(commandes, ["stop plamo.service", "restart chat.service"])
        self.assertEqual((dossier / "chat.env").read_text(encoding="utf-8"), "MODELE=Qwen3.5-2B-Q4_0.gguf\n")

    def test_modele_deja_charge(self):
        commandes, _ = self.piloter("discussion")
        self.assertEqual(self.demander_modele("lfm3-1.7b")[0].status, 200)
        self.assertEqual(self.demander_modele("discussion")[0].status, 200)
        self.assertEqual(commandes, [])

    def test_deux_modeles_allumes_a_la_main(self):
        commandes, _ = self.piloter("discussion", "traduction")
        self.assertEqual(self.demander_modele("plamo-3-translate")[0].status, 400)  # ni langue ni consigne PLaMo
        self.assertEqual(self.demander_modele("traduction:it")[0].status, 200)
        self.assertEqual(commandes, ["stop chat.service"])

    def test_modele_absent_de_la_machine(self):
        commandes, dossier = self.piloter("traduction")
        (dossier / "models" / "Qwen3.5-2B-Q4_0.gguf").unlink()
        self.erreur(self.demander_modele("qwen3.5-2b"), 404, "model_not_found")
        self.assertEqual(commandes, [])
        self.assertNotIn("qwen3.5-2b", self.demander("GET", "/v1/models")[1].decode())

    def test_pas_assez_de_memoire_meme_seul(self):
        commandes, _ = self.piloter("traduction")
        self.libre = 100  # quelque chose d'autre occupe la machine
        self.erreur(self.demander_modele("gemma-4-e2b"), 503, "insufficient_memory")
        self.assertEqual(commandes, [])
        self.assertEqual(self.demander_modele("traduction:en")[0].status, 200)  # le chargé sert encore

    def test_un_leger_charge_seul_si_la_memoire_manque(self):
        commandes, _ = self.piloter("traduction")
        self.libre = 600  # avec PLaMo rendu, 1 350 Mo : LFM3 ne tient pas avec la dictée
        self.assertEqual(self.demander_modele("lfm3-1.7b")[0].status, 200)  # déjà le modèle choisi
        self.assertEqual(commandes, ["stop plamo.service", "stop transcription.service", "stop voix.service",
                                     "start chat.service"])

    def test_gros_modele_charge_seul(self):
        commandes, dossier = self.piloter("traduction")
        self.assertEqual(self.demander_modele("gemma-4-e2b")[0].status, 200)
        self.assertEqual(commandes, ["stop plamo.service", "stop transcription.service", "stop voix.service",
                                     "restart chat.service"])
        self.assertEqual(CHARGES, {"discussion"})
        self.assertEqual((dossier / "chat.env").read_text(encoding="utf-8"), "MODELE=gemma-4-E2B_q4_0-it.gguf\n")

    def test_la_dictee_revient_a_la_place_du_gros_modele(self):
        commandes, dossier = self.piloter("discussion", dictee=False)
        (dossier / "chat.env").write_text("MODELE=gemma-4-E2B_q4_0-it.gguf\n", encoding="utf-8")
        _, corps = self.form("/v1/pipeline", file=b"x", language="fr")
        self.assertEqual(json.loads(corps)["text"], "Bonjour. Il fait beau.")
        self.assertEqual(commandes, ["stop chat.service", "start transcription.service"])
        self.assertEqual(CHARGES, {"transcription"})  # la voix attend qu'on la demande

    def test_discussion_sans_nom_ne_charge_pas_un_gros_modele(self):
        commandes, dossier = self.piloter("traduction", dictee=False)
        (dossier / "chat.env").write_text("MODELE=gemma-4-E2B_q4_0-it.gguf\n", encoding="utf-8")
        self.assertEqual(self.demander_modele("discussion")[0].status, 200)
        self.assertEqual(commandes, ["stop plamo.service", "start transcription.service", "restart chat.service"])
        self.assertEqual((dossier / "chat.env").read_text(encoding="utf-8"), "MODELE=LFM3-1.7B-QAD-Q4_0.gguf\n")

    def test_un_leger_apres_un_gros_ramene_la_dictee(self):
        commandes, dossier = self.piloter("discussion", dictee=False)
        (dossier / "chat.env").write_text("MODELE=gemma-4-E2B_q4_0-it.gguf\n", encoding="utf-8")
        self.assertEqual(self.demander_modele("traduction:en")[0].status, 200)
        self.assertEqual(commandes, ["stop chat.service", "start transcription.service", "start plamo.service"])

    def test_la_voix_se_charge_a_la_demande(self):
        commandes, _ = self.piloter("traduction", dictee=False)
        CHARGES.add("transcription")
        self.assertEqual(self.json("/v1/audio/speech", {"input": "Bonjour."})[0].status, 200)
        self.assertEqual(commandes, ["start voix.service"])

    def test_la_voix_decharge_le_texte_si_la_place_manque(self):
        commandes, _ = self.piloter("traduction", dictee=False)
        CHARGES.add("transcription")
        libre = iter([200, 1200, 1200])  # avant, puis après l'arrêt de PLaMo
        passerelle.memoire_libre = lambda: next(libre, 1200)
        self.assertEqual(self.json("/v1/audio/speech", {"input": "Bonjour."})[0].status, 200)
        self.assertEqual(commandes, ["stop plamo.service", "start voix.service"])

    def test_la_voix_refusee_si_rien_ne_libere_la_place(self):
        commandes, _ = self.piloter(dictee=False)
        CHARGES.add("transcription")
        self.libre = 100
        reponse, corps = self.json("/v1/audio/speech", {"input": "Bonjour."})
        self.assertEqual((reponse.status, json.loads(corps)["error"]["code"]), (503, "insufficient_memory"))
        self.assertEqual(commandes, [])

    def test_dictee_puis_consigne_charge_la_discussion(self):
        commandes, _ = self.piloter("traduction")
        self.form("/v1/pipeline", file=b"x", prompt="Corrige.")
        self.assertEqual(commandes, ["stop plamo.service", "start chat.service"])

    # --- voix

    def test_voix(self):
        reponse, corps = self.json("/v1/audio/speech", {"model": "tts-1", "voice": "alloy", "input": "Bonjour."})
        self.assertEqual((reponse.getheader("Content-Type"), corps), ("audio/mpeg", b"AUDIO:Bonjour."))
        self.assertNotIn("voice", RECU[0][2])  # nom propre à OpenAI : voix par défaut

    def test_voix_en_flux(self):
        _, corps = self.json("/v1/audio/speech", {"input": "Un. Deux !", "voice": "pierre", "stream_format": "sse"})
        recus = self.evenements(corps)
        self.assertEqual([e["type"] for e in recus], ["speech.audio.delta"] * 2 + ["speech.audio.done"])
        self.assertEqual(base64.b64decode(recus[1]["audio"]), b"AUDIO:Deux !")
        self.assertEqual(RECU[0][2]["voice"], "pierre")

    def test_voix_sans_repli_muet(self):
        self.erreur(self.json("/v1/audio/speech", {"input": "x", "lang": "el"}), 400, "unsupported_language")

    # --- plusieurs étapes

    def test_dictee_comme_handy(self):
        _, corps = self.form("/v1/pipeline", file=b"RIFF", language="fr", clean="true")
        corps = json.loads(corps)
        self.assertEqual((corps["text"], corps["result"]), ("Bonjour. Il fait beau.",) * 2)
        self.assertIn("total", corps["timing"])
        self.assertEqual(RECU[0][1], "/v1/audio/transcriptions?language=fr&clean=1")

    def test_consigne_puis_traduction_par_plamo(self):
        _, corps = self.form("/v1/pipeline", file=b"x", prompt="Corrige.", translate_to="en")
        self.assertEqual([r[0] for r in RECU], ["transcription", "discussion", "traduction"])
        self.assertEqual(RECU[2][2]["messages"][0]["content"], "Salut. Oui !")
        self.assertEqual(json.loads(corps)["result"], "Hello. Nice weather.")

    def test_tout_en_flux(self):
        _, corps = self.form("/v1/pipeline", file=b"x", translate_to="en", speak="true", stream="true")
        recus = self.evenements(corps)
        types = [e["type"] for e in recus]
        self.assertEqual((types[0], types[-1]), ("transcript.text.done", "pipeline.done"))
        self.assertEqual("".join(e["delta"] for e in recus if e["type"] == "result.delta"), "Hello. Nice weather.")
        voix = [base64.b64decode(e["audio"]) for e in recus if e["type"] == "speech.audio.delta"]
        self.assertEqual(voix, [b"AUDIO:Hello.", b"AUDIO:Nice weather."])
        self.assertTrue(all(r[2]["lang"] == "en" for r in RECU if r[0] == "voix"))

    def test_texte_lu_en_une_fois(self):
        _, corps = self.form("/v1/pipeline", text="Bonjour. Oui.", speak="true", language="fr")
        corps = json.loads(corps)
        self.assertEqual(base64.b64decode(corps["audio"]["data"]), b"AUDIO:Bonjour. Oui.")

    def test_un_silence_n_invente_rien(self):
        _, corps = self.form("/v1/pipeline", file=b"silence", prompt="Réponds.", speak="true")
        self.assertEqual(json.loads(corps)["result"], "")
        self.assertEqual([r[0] for r in RECU], ["transcription"])

    def test_demande_invalide_avant_tout_calcul(self):
        self.erreur(self.form("/v1/pipeline", prompt="x"), 400, "missing_input")
        self.erreur(self.form("/v1/pipeline", file=b"x", translate_to="xx"), 400, "unsupported_language")
        self.erreur(self.form("/v1/pipeline", file=b"x", translate_to="hi", speak="1"), 400, "unsupported_language")
        self.assertEqual(RECU, [])

    # --- pannes

    def test_une_etape_en_echec_garde_la_dictee(self):
        PANNES.add("traduction")
        reponse, corps = self.form("/v1/pipeline", file=b"x", translate_to="en")
        self.assertEqual(reponse.status, 502)
        self.assertEqual(json.loads(corps)["text"], "Bonjour. Il fait beau.")

    def test_panne_de_voix_en_flux(self):
        PANNES.add("voix")
        _, corps = self.form("/v1/pipeline", file=b"x", translate_to="en", speak="1", stream="1")
        types = [e["type"] for e in self.evenements(corps)]
        self.assertIn("result.done", types)
        self.assertEqual(types[-1], "error")

    def test_flux_coupe_n_est_pas_un_succes(self):
        PANNES.add("coupure")
        _, corps = self.form("/v1/pipeline", file=b"x", prompt="x", stream="1")
        self.assertEqual(self.evenements(corps)[-1]["type"], "error")

    def test_service_eteint(self):
        passerelle.SERVICES["transcription"] = "http://127.0.0.1:1"
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x"), 503, "service_unavailable")

    # --- version 2: channels and model ids in « model » (docs/spec-v2.md)

    def test_channel_names_are_accepted_like_the_roles(self):
        self.assertEqual(self.form("/v1/audio/transcriptions", file=b"x", model="stt")[0].status, 200)
        self.assertEqual(self.json("/v1/audio/speech", {"model": "tts", "input": "Bonjour."})[0].status, 200)
        self.assertEqual(self.demander_modele("llm")[0].status, 200)
        self.assertEqual(self.demander_modele("translation:en")[0].status, 200)
        self.assertEqual([recu[0] for recu in RECU], ["transcription", "voix", "discussion", "traduction"])
        self.assertNotIn("voice", RECU[1][2])
        self.assertEqual(RECU[3][2]["chat_template_kwargs"], {"target_lang": "en"})

    def test_channel_names_are_refused_like_the_roles(self):
        self.erreur(self.demander_modele("translation"), 400, "missing_language")
        self.erreur(self.demander_modele("translation:xx"), 400, "unsupported_language")
        self.erreur(self.demander_modele("llm:en"), 400, "model_not_supported")
        self.erreur(self.demander_modele("stt"), 400, "model_not_supported")
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x", model="tts"), 400, "model_not_supported")
        self.erreur(self.json("/v1/audio/speech", {"model": "llm", "input": "x"}), 400, "model_not_supported")
        self.assertEqual(RECU, [])

    def test_models_of_the_stt_and_tts_channels_on_their_routes(self):
        reponse, _ = self.form("/v1/audio/transcriptions", file=b"x", model="cohere-transcribe-2.0-nano")
        self.assertEqual(reponse.status, 200)
        self.assertEqual(self.json("/v1/audio/speech", {"model": "piper", "input": "Bonjour."})[0].status, 200)
        self.assertNotIn("voice", RECU[1][2])  # Piper is the machine's choice: its voice stays the machine's
        self.erreur(self.demander_modele("piper"), 400, "model_not_supported")
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x", model="kokoro"), 400, "model_not_supported")
        self.erreur(self.json("/v1/audio/speech", {"model": "cohere-transcribe-2.0-nano", "input": "x"}),
                    400, "model_not_supported")

    def test_kokoro_as_a_model_speaks_with_kokoro(self):
        for reste in ({}, {"voice": "kokoro"}, {"voice": "alloy"}, {"lang": "fr"}):
            RECU.clear()
            reponse, _ = self.json("/v1/audio/speech", {"model": "kokoro", "input": "Bonjour.", **reste})
            self.assertEqual((reponse.status, RECU[0][2]["voice"]), (200, "kokoro"), reste)
            self.assertNotIn("lang", RECU[0][2])
        RECU.clear()
        self.json("/v1/audio/speech", {"model": "Kokoro", "input": "Un. Deux !", "stream_format": "sse"})
        self.assertEqual([recu[2]["voice"] for recu in RECU], ["kokoro", "kokoro"])

    def test_a_named_voice_model_speaks_with_its_own_voices_only(self):
        self.erreur(self.json("/v1/audio/speech", {"model": "kokoro", "voice": "pierre", "input": "x"}),
                    400, "voice_not_found")
        self.erreur(self.json("/v1/audio/speech", {"model": "piper", "voice": "kokoro", "input": "x"}),
                    400, "voice_not_found")
        self.erreur(self.json("/v1/audio/speech", {"model": "kokoro", "lang": "en", "input": "x"}),
                    400, "unsupported_language")
        self.assertEqual(RECU, [])
        self.json("/v1/audio/speech", {"model": "piper", "voice": "pierre", "input": "x"})
        self.json("/v1/audio/speech", {"model": "piper", "lang": "en", "input": "x"})
        self.assertEqual([recu[2]["voice"] for recu in RECU], ["pierre", "en-us"])

    def test_piper_as_a_model_when_the_machine_speaks_with_kokoro(self):
        commandes, chat = self.piloter()
        self.installer(chat.parent / "voix" / "voix.env", "VOIX=kokoro\n")
        for modele in ("tts", "kokoro", "piper"):
            self.assertEqual(self.json("/v1/audio/speech", {"model": modele, "input": "Bonjour."})[0].status, 200)
        self.assertEqual([recu[2].get("voice") for recu in RECU], [None, None, "jessica"])
        self.assertEqual(commandes, [])

    def test_a_machine_gives_only_the_voices_it_has(self):
        commandes, chat = self.piloter()
        self.installer(chat.parent / "piper" / "voix" / "fr_FR-upmc-medium.onnx")
        self.assertEqual(self.liste()["piper"]["voices"], {"jessica": {"language": "fr"}, "pierre": {"language": "fr"}})
        for asked in ({"lang": "fr"}, {"voice": "pierre"}, {}):
            self.assertEqual(self.json("/v1/audio/speech", {"model": "tts", "input": "x", **asked})[0].status, 200)
        RECU.clear()
        # Work this machine cannot do, which another may: the code a host does it again after.
        for asked in ({"model": "tts", "lang": "en"}, {"model": "piper", "lang": "en"}, {"model": "tts", "voice": "tom"}):
            self.erreur(self.json("/v1/audio/speech", dict(asked, input="x")), 503, "service_unavailable")
        reponse, corps = self.form("/v1/pipeline", text="Salut.", language="es", speak="1")
        self.assertEqual((reponse.status, json.loads(corps)["text"]), (503, "Salut."))
        self.assertEqual((RECU, commandes), ([], []))  # the engine was not even asked

    def test_another_voice_of_the_language_reads_when_the_default_one_is_missing(self):
        _, chat = self.piloter()
        self.installer(chat.parent / "piper" / "voix" / "fr_FR-siwis-medium.onnx")
        for asked in ({"model": "tts", "lang": "fr"}, {"model": "tts", "lang": "fr-FR", "voice": "alloy"},
                      {"model": "piper", "lang": "fr"}):
            RECU.clear()
            self.assertEqual(self.json("/v1/audio/speech", dict(asked, input="x"))[0].status, 200)
            self.assertEqual([one[2].get("voice") for one in RECU if one[0] == "voix"], ["siwis"], asked)
        self.assertEqual(self.form("/v1/pipeline", text="Salut.", language="fr", speak="1")[0].status, 200)
        # A voice asked for by its name is never replaced by another one.
        self.erreur(self.json("/v1/audio/speech", {"model": "tts", "input": "x", "voice": "jessica"}), 503,
                    "service_unavailable")

    def test_a_step_is_done_again_once_and_never_after_the_client_got_a_part_of_it(self):
        def step():
            tries.append(1)
            raise passerelle.connections.Error(502, "node_lost", "Phone stopped answering")

        for replaced, still, times in ((True, True, 2), (True, False, 1), (False, True, 1)):
            tries = []
            with mock.patch.object(passerelle.reseau(), "replaced", return_value=replaced), \
                    self.assertRaises(passerelle.connections.Error):
                passerelle.refaire(step, lambda: still)
            self.assertEqual(len(tries), times)

    def test_every_machine_is_tried_once(self):
        def step():
            tries.append(1)
            if len(tries) > len(names):
                return "done"
            error = passerelle.connections.Error(502, "node_lost", "stopped answering")
            error.node = names[len(tries) - 1]
            raise error

        for names, times in ((("phone", "desk", "pi"), 4), (("phone", "desk", "phone", "pi"), 3)):
            tries = []
            with mock.patch.object(passerelle.reseau(), "replaced", return_value=True):
                if times > len(names):
                    self.assertEqual(passerelle.refaire(step), "done")
                else:  # it came back meanwhile, and failed again: this could last for ever
                    self.assertRaises(passerelle.connections.Error, passerelle.refaire, step)
            self.assertEqual(len(tries), times)

    def test_translation_channel_unloads_the_chat_model(self):
        commandes, _ = self.piloter("discussion")
        self.assertEqual(self.demander_modele("translation:en")[0].status, 200)
        self.assertEqual(commandes, ["stop chat.service", "start plamo.service"])

    def test_llm_channel_never_loads_a_model_that_only_fits_alone(self):
        commandes, chat = self.piloter("traduction", dictee=False)
        (chat / "chat.env").write_text("MODELE=gemma-4-E2B_q4_0-it.gguf\n", encoding="utf-8")
        self.assertEqual(self.demander_modele("llm")[0].status, 200)
        self.assertEqual(commandes, ["stop plamo.service", "start transcription.service", "restart chat.service"])
        self.assertEqual((chat / "chat.env").read_text(encoding="utf-8"), "MODELE=LFM3-1.7B-QAD-Q4_0.gguf\n")

    # --- version 2: /v1/models, /v1/capabilities, /health

    def installer(self, chemin, contenu=""):
        chemin.parent.mkdir(parents=True, exist_ok=True)
        chemin.write_text(contenu, encoding="utf-8")

    def liste(self):
        return {m["id"]: m for m in json.loads(self.demander("GET", "/v1/models")[1])["data"]}

    def test_models_keep_what_version_1_gave(self):
        donnees = json.loads(self.demander("GET", "/v1/models")[1])["data"]
        champs = ("id", "object", "created", "owned_by", "role", "memoire_mo", "lourd")
        base = {"object": "model", "created": 0, "owned_by": "moawee"}
        self.assertEqual([{champ: m[champ] for champ in champs if champ in m} for m in donnees[:7]], [
            dict(base, id="transcription"),
            dict(base, id="voix"),
            dict(base, id="plamo-3-translate", role="traduction", memoire_mo=750),
            dict(base, id="lfm3-1.7b", role="discussion", memoire_mo=1500),
            dict(base, id="qwen3.5-2b", role="discussion", memoire_mo=1750),
            dict(base, id="ministral-3-3b", role="discussion", memoire_mo=2950, lourd=True),
            dict(base, id="gemma-4-e2b", role="discussion", memoire_mo=3200, lourd=True)])
        self.assertEqual(donnees[:2], [dict(base, id="transcription"), dict(base, id="voix")])  # nothing added

    def test_models_fields_of_version_2(self):
        liste = self.liste()
        base = {"object": "model", "created": 0, "owned_by": "moawee", "installed": True, "loaded": False}
        self.assertEqual(liste["lfm3-1.7b"], dict(
            base, id="lfm3-1.7b", role="discussion", memoire_mo=1500, channels=["llm"], memory_mb=1500,
            active=["llm"], exclusive=False, locked=False, warm=False))
        self.assertEqual(liste["gemma-4-e2b"], dict(
            base, id="gemma-4-e2b", role="discussion", memoire_mo=3200, lourd=True, channels=["llm"],
            memory_mb=3200, active=[], exclusive=True))
        plamo = liste["plamo-3-translate"]
        self.assertEqual((plamo["channels"], plamo["active"], plamo["memory_mb"], plamo["exclusive"]),
                         (["translation"], ["translation"], 750, False))
        self.assertEqual(set(plamo["languages"]), passerelle.LANGUES_TRADUCTION)
        self.assertEqual(liste["cohere-transcribe-2.0-nano"], dict(
            base, id="cohere-transcribe-2.0-nano", role="transcription", memoire_mo=450, channels=["stt"],
            memory_mb=450, active=["stt"], locked=False, warm=False,
            exclusive=False, languages="ar de el en es fr it ja ko nl pl pt vi zh".split()))
        piper = liste["piper"]
        self.assertEqual((piper["channels"], piper["active"], piper["memory_mb"]), (["tts"], ["tts"], 350))
        self.assertEqual((len(piper["voices"]), piper["voices"]["pierre"], piper["voices"]["en-us"]),
                         (15, {"language": "fr"}, {"language": "en"}))
        self.assertEqual(liste["kokoro"], dict(
            base, id="kokoro", role="voix", memoire_mo=350, channels=["tts"], memory_mb=350, active=[], exclusive=False,
            voices={"kokoro": {"language": "fr"}}))
        # « exclusive » says for every model what « lourd » says for the text models.
        self.assertEqual({nom for nom, m in liste.items() if m.get("exclusive")},
                         {nom for nom, m in liste.items() if m.get("lourd")})

    def test_models_on_the_machine(self):
        commandes, chat = self.piloter("discussion")  # with the transcription and the voice in memory
        maison = chat.parent
        (chat / "chat.env").write_text("MODELE=Qwen3.5-2B-Q4_0.gguf\n", encoding="utf-8")
        self.installer(maison / "transcription" / "models" / "cohere-transcribe-2.0-nano-Q4_K_M.gguf")
        self.installer(maison / "piper" / "voix" / "fr_FR-upmc-medium.onnx")
        liste = self.liste()
        self.assertEqual(list(liste), ["transcription", "voix", "lfm3-1.7b", "qwen3.5-2b",  # PLaMo is not there
                                       "ministral-3-3b", "gemma-4-e2b", "cohere-transcribe-2.0-nano", "piper"])
        etat = {nom: (m["installed"], m["active"], m["loaded"]) for nom, m in liste.items() if "channels" in m}
        self.assertEqual(etat, {
            "lfm3-1.7b": (True, [], False),
            "qwen3.5-2b": (True, ["llm"], True),
            "ministral-3-3b": (True, [], False),
            "gemma-4-e2b": (True, [], False),
            "cohere-transcribe-2.0-nano": (True, ["stt"], True),
            "piper": (True, ["tts"], True)})

        # Kokoro installed and chosen for the voice; a model that only fits alone chosen for the chat.
        self.installer(maison / "plamo" / "models" / "plamo-3-translate-0.8b-Q4_K_M.gguf")
        self.installer(maison / "kokoro" / "models" / "kokoro-v1.0.int8.onnx")
        self.installer(maison / "kokoro" / "models" / "voices-v1.0.bin")
        self.installer(maison / "voix" / "voix.env", "VOIX=kokoro\n")
        (chat / "chat.env").write_text("MODELE=gemma-4-E2B_q4_0-it.gguf\n", encoding="utf-8")
        liste = self.liste()
        self.assertTrue(liste["plamo-3-translate"]["installed"])
        self.assertEqual((liste["kokoro"]["active"], liste["kokoro"]["loaded"]), (["tts"], True))
        self.assertEqual((liste["piper"]["active"], liste["piper"]["loaded"]), ([], False))
        # In memory, but « llm » alone goes back to the default model.
        self.assertEqual((liste["gemma-4-e2b"]["active"], liste["gemma-4-e2b"]["loaded"]), ([], True))
        self.assertEqual((liste["lfm3-1.7b"]["active"], liste["lfm3-1.7b"]["loaded"]), (["llm"], False))
        self.assertEqual(commandes, [])  # looking changes nothing on the machine

    def test_capabilities(self):
        reponse, corps = self.demander("GET", "/v1/capabilities")
        corps = json.loads(corps)
        machine = corps.pop("machine")
        etat = {"loaded": False, "locked": False, "warm": False}
        self.assertEqual((reponse.status, corps), (200, {"server": "moawee", "version": "0.2.0", "spec": 2, "channels": {
            "stt": dict(etat, name="Speech to text", model="cohere-transcribe-2.0-nano",
                        models=["cohere-transcribe-2.0-nano"], streaming="whole", sessions=True),
            "tts": dict(etat, name="Text to speech", model="piper", models=["piper", "kokoro"], streaming="sentences"),
            "translation": dict(etat, name="Translation", model="plamo-3-translate", models=["plamo-3-translate"],
                                streaming="tokens"),
            "llm": dict(etat, name="Chat", model="lfm3-1.7b", streaming="tokens",
                        models=["lfm3-1.7b", "qwen3.5-2b", "ministral-3-3b", "gemma-4-e2b"])}}))
        self.assertEqual(list(corps["channels"]["stt"]),
                         ["name", "model", "models", "streaming", "loaded", "sessions", "locked", "warm"])
        self.assertEqual(list(corps["channels"]), ["stt", "tts", "translation", "llm"])
        self.assertEqual("load" in machine, hasattr(os, "getloadavg"))  # Windows does not say it
        machine.pop("load", None)
        self.assertEqual(list(machine), ["os", "arch", "cores", "memory_mb", "memory_free_mb", "tier"])
        self.assertEqual((machine["os"], machine["memory_mb"]), (platform.system().lower(), passerelle.memoire_totale()))
        if machine["os"] in ("linux", "windows"):  # MemAvailable, or what Windows gives for it
            self.assertGreater(machine["memory_free_mb"], 0)
        else:
            self.assertIsNone(machine["memory_free_mb"])
        self.assertEqual(machine["arch"], machine["arch"].lower())
        self.assertNotIn(machine["arch"], ("amd64", "arm64", ""))
        self.assertGreaterEqual(machine["cores"], 1)

    def test_capabilities_leave_out_a_channel_without_an_installed_model(self):
        _, chat = self.piloter()  # only the chat models are in this home folder
        (chat / "models" / "Qwen3.5-2B-Q4_0.gguf").unlink()
        (chat / "chat.env").write_text("MODELE=Ministral-3-3B-Instruct-2512-Q4_0.gguf\n", encoding="utf-8")
        canaux = json.loads(self.demander("GET", "/v1/capabilities")[1])["channels"]
        self.assertEqual(canaux, {"llm": {"name": "Chat", "model": "lfm3-1.7b", "streaming": "tokens",
                                          "models": ["lfm3-1.7b", "ministral-3-3b", "gemma-4-e2b"],
                                          "loaded": False, "locked": False, "warm": False,
                                          "managed": True, "running": False}})
        (chat / "chat.env").write_text("MODELE=LFM3-1.7B-QAD-Q4_0.gguf\n", encoding="utf-8")
        self.installer(chat.parent / "piper" / "voix" / "en_US-lessac-medium.onnx")
        canaux = json.loads(self.demander("GET", "/v1/capabilities")[1])["channels"]
        self.assertEqual((list(canaux), canaux["tts"]["models"]), (["tts", "llm"], ["piper"]))

    def test_tiers(self):
        self.addCleanup(setattr, passerelle, "memoire_totale", passerelle.memoire_totale)
        for memoire, palier in ((1900, "tiny"), (3847, "tiny"), (4096, "tiny"), (4097, "small"), (7900, "small"),
                                (15900, "medium"), (16385, "large"), (64000, "large")):
            passerelle.memoire_totale = lambda: memoire
            machine = json.loads(self.demander("GET", "/v1/capabilities")[1])["machine"]
            self.assertEqual((machine["memory_mb"], machine["tier"]), (memoire, palier))

    def test_health_gives_the_version(self):
        reponse, corps = self.demander("GET", "/health")
        self.assertEqual((reponse.status, json.loads(corps)), (200, {"status": "ok", "version": "0.2.0"}))

    # --- version 2: MoaWee's own routes under /moawee/v1/

    def test_own_routes_answer_the_same_under_moawee_v1_and_v1(self):
        def sans_temps(resultat):  # all of an answer but its timing, the free memory and the load, read at each call
            reponse, corps = resultat
            corps = json.loads(corps)
            corps.pop("timing", None)
            for lu in ("memory_free_mb", "load"):
                corps.get("machine", {}).pop(lu, None)
            return reponse.status, reponse.getheader("Content-Type"), corps
        reponses = []
        for prefixe in ("/moawee", ""):
            self.etats(tts={"warm": True})
            reponses.append((self.regler("stt", prefixe, locked=True),
                             sans_temps(self.demander("GET", prefixe + "/v1/capabilities")),
                             sans_temps(self.form(prefixe + "/v1/pipeline", text="Bonjour.", translate_to="en"))))
        self.assertEqual(reponses[0], reponses[1])
        regle, capacites, pipeline = reponses[0]
        self.assertEqual((regle[0], regle[1]["locked"], capacites[0], pipeline[0]), (200, True, 200, 200))
        self.assertEqual((capacites[2]["channels"]["stt"]["locked"], capacites[2]["channels"]["tts"]["warm"],
                          pipeline[2]["result"]), (True, True, "Hello. Nice weather."))
        # The routes of OpenAI are under /v1/ only.
        self.erreur(self.demander("GET", "/moawee/v1/models"), 404, "not_found")
        self.erreur(self.json("/moawee/v1/chat/completions", {"messages": [{"role": "user", "content": "x"}]}),
                    404, "not_found")
        self.erreur(self.json("/moawee/v1/audio/speech", {"input": "x"}), 404, "not_found")
        self.erreur(self.demander("GET", "/moawee/health"), 404, "not_found")

    # --- version 2: locked and warm channels (docs/spec-v2.md, « Keeping a model in memory »)

    def etats(self, **canaux):
        """The state file as a gateway that starts finds it: etats(stt={"locked": True})."""
        self.etat.parent.mkdir(exist_ok=True)
        self.etat.write_text(json.dumps({"channels": canaux}), encoding="utf-8")
        passerelle.ETATS = None

    def machine(self, *charges, dictee=True, memoire=3847):
        """piloter(), on a machine of that memory which has the default model of every channel."""
        commandes, chat = self.piloter(*charges, dictee=dictee)
        for dossier, fichier in (("transcription/models", "cohere-transcribe-2.0-nano-Q4_K_M.gguf"),
                                 ("piper/voix", "fr_FR-upmc-medium.onnx"),
                                 ("piper/voix", "en_US-lessac-medium.onnx"),
                                 ("plamo/models", "plamo-3-translate-0.8b-Q4_K_M.gguf")):
            self.installer(chat.parent / dossier / fichier)
        self.addCleanup(setattr, passerelle, "memoire_totale", passerelle.memoire_totale)
        passerelle.memoire_totale = lambda: memoire
        return commandes, chat

    def regler(self, canal, prefixe="/moawee", **etat):
        reponse, corps = self.demander("PUT", f"{prefixe}/v1/channels/{canal}", json.dumps(etat).encode(),
                                       {"Content-Type": "application/json"})
        return reponse.status, json.loads(corps)

    def canaux(self):
        return json.loads(self.demander("GET", "/moawee/v1/capabilities")[1])["channels"]

    def refus(self, resultat):
        """(HTTP status, code, message) of a refusal, from demander() or from regler()."""
        statut, corps = resultat
        erreur = (corps if isinstance(corps, dict) else json.loads(corps))["error"]
        return getattr(statut, "status", statut), erreur["code"], erreur["message"]

    def test_a_closed_channel_serves_nothing_and_holds_no_memory(self):
        commandes, _ = self.machine("traduction")
        self.assertEqual(self.regler("stt", warm=True)[0], 200)
        commandes.clear()
        statut, canal = self.regler("stt", off=True)
        self.assertEqual((statut, canal["off"], canal["loaded"], canal["warm"]), (200, True, False, True))
        self.assertEqual(commandes, ["stop transcription.service"])
        self.assertTrue(json.loads(self.etat.read_text(encoding="utf-8"))["channels"]["stt"]["off"])
        # By any name, alone or in the chain, and a session does not open.
        for modele in ("stt", "transcription", "cohere-transcribe-2.0-nano"):
            corps, mime = formulaire(file=b"son", model=modele)
            self.erreur(self.demander("POST", "/v1/audio/transcriptions", corps, {"Content-Type": mime}), 503, "channel_off")
        self.erreur(self.json("/moawee/v1/transcriptions", {"language": "fr"}), 503, "channel_off")
        corps, mime = formulaire(file=b"son", translate="en")
        self.erreur(self.demander("POST", "/v1/pipeline", corps, {"Content-Type": mime}), 503, "channel_off")
        modeles = {m["id"]: m for m in json.loads(self.demander("GET", "/v1/models")[1])["data"]}
        self.assertEqual(modeles["cohere-transcribe-2.0-nano"]["channels"], [])
        self.assertNotIn("transcription", modeles)
        # Kept warm, it stays unloaded all the same; the other channels go on.
        passerelle.rechauffer()
        self.assertEqual(commandes, ["stop transcription.service"])
        self.assertEqual(self.demander_modele("translation:en")[0].status, 200)
        for etat in ({"loaded": True}, {"restart": True}, {"locked": True}, {"warm": True}):
            self.assertEqual(self.refus(self.regler("stt", **etat))[:2], (409, "channel_off"))
        # It survives a restart, and opens again as it was.
        passerelle.ETATS = None
        self.assertTrue(self.canaux()["stt"]["off"])
        self.assertNotIn("off", self.regler("stt", off=False)[1])
        passerelle.rechauffer()
        self.assertIn("start transcription.service", commandes)
        corps, mime = formulaire(file=b"son", model="stt")
        self.assertEqual(self.demander("POST", "/v1/audio/transcriptions", corps, {"Content-Type": mime})[0].status, 200)

    def test_a_locked_channel_is_unlocked_before_it_is_closed(self):
        self.machine("traduction")
        self.assertEqual(self.regler("stt", locked=True)[0], 200)
        self.assertEqual(self.refus(self.regler("stt", off=True))[:2], (409, "channel_locked"))
        self.assertEqual(self.regler("stt", off=True, locked=False)[0], 200)
        self.assertEqual((self.canaux()["stt"]["off"], self.canaux()["stt"]["locked"]), (True, False))

    def test_the_page_loads_stops_and_restarts_an_engine(self):
        commandes, dossier = self.machine("traduction")
        statut, canal = self.regler("stt", loaded=False)
        self.assertEqual((statut, canal["loaded"], canal["running"], canal["managed"]), (200, False, False, True))
        self.assertEqual(self.regler("stt", loaded=True)[1]["running"], True)
        self.assertEqual(self.regler("stt", restart=True)[1]["running"], True)
        self.assertEqual(commandes, ["stop transcription.service", "start transcription.service",
                                     "stop transcription.service", "start transcription.service"])
        # Loading a text model takes the place of the other, as a request does; a locked one keeps it.
        commandes.clear()
        self.assertEqual(self.regler("llm", loaded=True)[0], 200)
        self.assertEqual(commandes, ["stop plamo.service", "start chat.service"])
        self.assertEqual(self.regler("llm", locked=True)[0], 200)
        self.assertEqual(self.refus(self.regler("translation", loaded=True))[:2], (503, "model_locked"))
        self.assertEqual(self.refus(self.regler("llm", loaded=False))[:2], (409, "channel_locked"))
        self.assertEqual(self.refus(self.regler("llm", model="qwen3.5-2b"))[:2], (409, "channel_locked"))
        # Memory decides here too.
        self.regler("tts", loaded=False)
        self.libre = 100
        self.assertEqual(self.refus(self.regler("tts", loaded=True))[0], 503)

    def test_the_page_changes_the_machines_own_model(self):
        commandes, dossier = self.machine("discussion")
        self.assertEqual(self.regler("llm", model="qwen3.5-2b")[1]["model"], "qwen3.5-2b")  # running: loaded at once
        self.assertEqual(commandes[-1], "restart chat.service")
        commandes.clear()
        self.regler("llm", loaded=False)
        self.assertEqual(self.regler("llm", model="lfm3-1.7b")[1]["model"], "lfm3-1.7b")
        self.assertEqual(commandes, ["stop chat.service"])  # not running: only noted
        self.assertEqual((dossier / "chat.env").read_text(encoding="utf-8"), "MODELE=LFM3-1.7B-QAD-Q4_0.gguf\n")
        voix = dossier.parent / "piper" / "voix"
        voix.mkdir(parents=True, exist_ok=True)
        (voix / "fr_FR-tom-medium.onnx").touch()
        canal = self.regler("tts", model="piper", voice="tom")[1]
        self.assertEqual((canal["model"], canal["voice"], commandes[-1]), ("piper", "tom", "restart voix.service"))
        for corps, attendu in (({"model": "piper", "voice": "nobody"}, (400, "voice_not_found")),
                               ({"model": "piper", "voice": "siwis"}, (404, "voice_not_found")),
                               ({"model": "piper", "voice": 3}, (400, "invalid_body"))):
            self.assertEqual(self.refus(self.regler("tts", **corps))[:2], attendu)

    def test_a_warm_channel_stopped_by_hand_stays_stopped(self):
        self.etats(stt={"warm": True})
        commandes, _ = self.machine()
        self.regler("stt", loaded=False)
        commandes.clear()
        passerelle.rechauffer()
        self.assertEqual(commandes, [])
        self.assertEqual(self.regler("stt", loaded=True)[0], 200)
        passerelle.rechauffer()  # seen loaded: the watch keeps it again
        CHARGES.discard("transcription")
        commandes.clear()
        passerelle.rechauffer()
        self.assertEqual(commandes, ["start transcription.service"])

    def test_the_plain_port_answers_the_home_only(self):
        with mock.patch.object(connections, "is_local", return_value=False):
            for chemin in ("/health", "/v1/models", "/moawee/v1/capabilities"):
                self.assertEqual(self.refus(self.demander("GET", chemin))[:2], (403, "not_local"))
        self.assertEqual(self.demander("GET", "/health")[0].status, 200)
        for adresse, maison in (("127.0.0.1", True), ("192.168.1.58", True), ("::ffff:10.0.0.2", True), ("8.8.8.8", False),
                                ("::ffff:8.8.8.8", False), ("100.64.0.1", False)):
            self.assertEqual((adresse, connections.is_local(adresse)), (adresse, maison))

    def test_a_host_drives_the_engines_of_its_node_not_its_connections(self):
        commandes, _ = self.machine("traduction")
        self.relier()
        with mock.patch.object(passerelle.network, "from_host", return_value=True):
            self.assertEqual(self.regler("stt", loaded=False)[0], 200)
            self.assertEqual(self.regler("translation", locked=True)[0], 200)
            self.assertEqual(self.refus(self.regler("llm", model="lm/gemma-4-e4b"))[:2], (403, "local_only"))
            self.assertEqual(self.refus(self.regler("llm", model=None))[:2], (403, "local_only"))
        self.assertEqual(self.regler("llm", model="lm/gemma-4-e4b")[0], 200)

    def test_a_missing_or_broken_state_file_means_nothing_locked_or_warm(self):
        for contenu in (None, "{", "[]", '{"channels": []}', '{"channels": {"stt": "locked"}}'):
            self.etat.unlink(missing_ok=True)
            if contenu is not None:
                self.etat.write_text(contenu, encoding="utf-8")
            passerelle.ETATS = None
            with contextlib.redirect_stdout(io.StringIO()) as journal:
                etats = passerelle.etats()
                self.assertEqual(self.demander("GET", "/v1/capabilities")[0].status, 200)
                self.assertEqual(self.demander("GET", "/v1/models")[0].status, 200)
            self.assertEqual(etats, {canal: {"locked": False, "warm": False} for canal in passerelle.CANAUX})
            lignes = journal.getvalue().splitlines()
            # A new machine has no such file: nothing to say. A broken one: one line, not one for each request.
            self.assertEqual(len(lignes), 0 if contenu is None else 1, contenu)
            self.assertTrue(all("nothing is locked or warm" in ligne for ligne in lignes))

    def test_the_state_file_is_read_and_given(self):
        self.etats(stt={"locked": True, "warm": True}, llm={"warm": True, "locked": "yes"}, video={"locked": True})
        self.assertEqual({canal: (c["locked"], c["warm"]) for canal, c in self.canaux().items()}, {
            "stt": (True, True), "tts": (False, False), "translation": (False, False), "llm": (False, True)})
        # In /v1/models, on the active model of each channel and on no other.
        self.assertEqual({nom: (m["locked"], m["warm"]) for nom, m in self.liste().items() if "locked" in m}, {
            "cohere-transcribe-2.0-nano": (True, True), "piper": (False, False),
            "plamo-3-translate": (False, False), "lfm3-1.7b": (False, True)})

    def test_states_are_kept_off_the_machine_and_nothing_is_started(self):
        appels = []
        self.addCleanup(setattr, passerelle, "systemctl", passerelle.systemctl)
        passerelle.systemctl = lambda *appel: appels.append(appel)
        shutil.rmtree(self.etat.parent)  # a machine that never kept a state: the folder is made
        passerelle.ETATS = {canal: {"locked": False, "warm": False} for canal in passerelle.CANAUX}
        self.assertEqual(self.regler("tts", locked=True), (200, {
            "name": "Text to speech", "model": "piper", "models": ["piper", "kokoro"], "streaming": "sentences",
            "loaded": False, "locked": True, "warm": False, "warnings": []}))
        self.assertEqual(self.regler("tts", warm=True)[1]["warm"], True)
        self.assertEqual(self.regler("llm", warm=True, locked=False)[0], 200)
        rien = {"locked": False, "warm": False}
        self.assertEqual(json.loads(self.etat.read_text(encoding="utf-8")), {"channels": {
            "stt": rien, "tts": {"locked": True, "warm": True}, "translation": rien,
            "llm": {"locked": False, "warm": True}}})
        self.assertEqual([fichier.name for fichier in self.etat.parent.iterdir()], ["state.json"])  # moved in place
        passerelle.ETATS = None  # the gateway starts again
        self.assertEqual((self.canaux()["tts"]["locked"], self.canaux()["llm"]["warm"]), (True, True))
        passerelle.rechauffer()
        self.assertEqual((appels, RECU), ([], []))
        self.assertEqual(self.regler("tts", locked=False)[1]["locked"], False)
        self.assertEqual(self.canaux()["tts"]["warm"], True)  # the other state stays as it was

    def test_a_state_that_cannot_be_written_changes_nothing(self):
        self.etat.unlink()
        self.etat.mkdir()  # a folder where the file should be
        self.addCleanup(self.etat.rmdir)
        passerelle.ETATS = {canal: {"locked": False, "warm": False} for canal in passerelle.CANAUX}
        self.assertEqual(self.refus(self.regler("stt", locked=True))[:2], (500, "state_not_saved"))
        self.assertFalse(self.canaux()["stt"]["locked"])

    def test_states_are_set_from_the_machine_itself_only(self):
        for adresse, attendu in (("127.0.0.1", True), ("127.8.9.1", True), ("::1", True), ("::ffff:127.0.0.1", True),
                                 ("192.168.1.20", False), ("10.0.0.1", False), ("::ffff:192.168.1.20", False),
                                 ("fe80::1", False), ("", False)):
            self.assertEqual(passerelle.local(adresse), attendu, adresse)
        self.addCleanup(setattr, passerelle, "local", passerelle.local)
        passerelle.local = lambda adresse: False  # the request comes from another machine
        statut, code, message = self.refus(self.regler("stt", locked=True))
        self.assertEqual((statut, code), (403, "local_only"))
        self.assertIn("from the machine itself only", message)
        self.assertEqual(self.refus(self.regler("nowhere", "", locked=True))[:2], (403, "local_only"))
        self.assertFalse(self.canaux()["stt"]["locked"])  # reading stays open to the network

    def test_setting_states_follows_the_key_and_origin_rules(self):
        corps = json.dumps({"locked": True}).encode()
        self.erreur(self.demander("PUT", "/v1/channels/stt", corps, {"Origin": "http://mal.test"}),
                    403, "origin_refused")
        passerelle.CLE = "abc"
        self.erreur(self.demander("PUT", "/v1/channels/stt", corps), 401, "invalid_api_key")
        reponse, _ = self.demander("PUT", "/v1/channels/stt", corps, {"Authorization": "Bearer abc"})
        self.assertEqual(reponse.status, 200)

    def test_setting_states_of_an_unknown_channel_or_with_a_wrong_body(self):
        self.assertEqual(self.refus(self.regler("image", locked=True))[:2], (404, "channel_not_found"))
        self.assertEqual(self.refus(self.regler("transcription", locked=True))[:2], (404, "channel_not_found"))
        for chemin in ("/v1/channels", "/moawee/v1/channels", "/v1/models", "/moawee/v2/channels/stt"):
            self.erreur(self.demander("PUT", chemin, b"{}"), 404, "not_found")
        self.erreur(self.json("/v1/channels/stt", {"locked": True}), 404, "not_found")  # PUT only
        self.assertEqual(self.refus(self.regler("stt", model="piper"))[:2], (400, "model_not_supported"))
        for corps in ({}, {"model": 3}, {"locked": "yes"}, {"locked": True, "warm": 1}, {"loaded": "yes"}, {"restart": 1}):
            self.assertEqual(self.refus(self.regler("stt", **corps))[:2], (400, "invalid_body"), corps)
        self.assertEqual(passerelle.etats()["stt"], {"locked": False, "warm": False})
        self.piloter()  # a machine that only has the chat models: no such channel on it
        self.assertEqual(self.refus(self.regler("stt", locked=True))[:2], (404, "channel_not_found"))

    def test_locking_a_channel_loads_its_model(self):
        commandes, _ = self.machine("traduction", dictee=False)
        statut, corps = self.regler("stt", locked=True)
        self.assertEqual((statut, corps["loaded"], corps["locked"], corps["warnings"]), (200, True, True, []))
        self.assertEqual(commandes, ["start transcription.service"])  # and nothing else: nobody asked for the voice
        self.assertEqual(self.regler("translation", locked=True)[0], 200)  # in memory already
        self.assertEqual(commandes, ["start transcription.service"])
        self.assertEqual(self.regler("stt", locked=False)[1], dict(corps, locked=False))  # unlocked, not unloaded
        self.assertEqual(commandes, ["start transcription.service"])

    def test_locking_the_chat_channel_loads_its_active_model(self):
        commandes, chat = self.machine(dictee=False)
        (chat / "chat.env").write_text("MODELE=gemma-4-E2B_q4_0-it.gguf\n", encoding="utf-8")
        statut, corps = self.regler("llm", locked=True)
        self.assertEqual((statut, corps["model"], corps["loaded"]), (200, "lfm3-1.7b", True))
        self.assertEqual(commandes, ["start chat.service"])
        self.assertEqual((chat / "chat.env").read_text(encoding="utf-8"), "MODELE=LFM3-1.7B-QAD-Q4_0.gguf\n")
        self.assertEqual(corps["warnings"], ["Translation (750 MB) cannot be served while Chat is locked: "
                                             "this machine holds one text model at a time."])

    def test_a_lock_whose_model_does_not_fit_in_the_free_memory_is_refused(self):
        commandes, _ = self.machine("traduction", dictee=False)
        self.libre = 500
        self.assertEqual(self.refus(self.regler("stt", locked=True)), (
            503, "insufficient_memory",
            "cohere-transcribe-2.0-nano needs 750 MB: 500 MB are free. Unload a model or choose a smaller one."))
        self.libre = 2200  # room enough, but starting the chat model would stop the translation
        self.assertEqual(self.refus(self.regler("llm", locked=True)), (
            503, "insufficient_memory",
            "lfm3-1.7b needs 1800 MB: 2200 MB are free. Translation is loaded, and this machine holds one text "
            "model at a time: it has to be unloaded first."))
        self.etats(translation={"locked": True})
        self.libre = 500
        self.assertEqual(self.refus(self.regler("tts", locked=True, warm=True)), (
            503, "insufficient_memory",
            "piper needs 650 MB: 500 MB are free and Translation (750 MB) is locked. "
            "Unload a model or choose a smaller one."))
        self.assertEqual((commandes, CHARGES), ([], {"traduction"}))
        self.assertEqual(json.loads(self.etat.read_text(encoding="utf-8")), {"channels": {"translation": {"locked": True}}})
        self.assertEqual([(c["locked"], c["warm"]) for c in self.canaux().values()],
                         [(False, False), (False, False), (True, False), (False, False)])

    def test_locks_that_do_not_fit_in_the_machine_together_are_refused(self):
        self.addCleanup(setattr, passerelle, "memoire_totale", passerelle.memoire_totale)
        passerelle.memoire_totale = lambda: 2500
        self.assertEqual(self.regler("stt", locked=True)[0], 200)
        self.assertEqual(self.regler("tts", locked=True)[0], 200)
        self.assertEqual(self.refus(self.regler("llm", locked=True, warm=True)), (
            409, "lock_too_large",
            "lfm3-1.7b needs 1500 MB: with Speech to text (450 MB) locked, Text to speech (350 MB) locked and "
            "700 MB kept for the system, that is 3000 MB and this machine has 2500 MB. "
            "Unlock a channel or choose a smaller model."))
        self.assertEqual(passerelle.etats()["llm"], {"locked": False, "warm": False})  # « warm » neither
        self.assertEqual(self.regler("translation", locked=True)[0], 200)  # 2250 MB: this one fits
        self.assertEqual(self.regler("llm", warm=True)[0], 200)  # and keeping warm is never too large
        self.etats()
        passerelle.memoire_totale = lambda: 2000
        self.assertEqual(self.refus(self.regler("llm", locked=True))[2], (
            "lfm3-1.7b needs 1500 MB: with 700 MB kept for the system, that is 2200 MB and this machine has "
            "2000 MB. Unlock a channel or choose a smaller model."))

    def test_a_lock_says_which_channels_will_take_turns_in_what_it_leaves(self):
        commandes, _ = self.machine("traduction", memoire=3200)
        statut, corps = self.regler("stt", locked=True)
        self.assertEqual((statut, corps["locked"]), (200, True))  # explained, not refused
        self.assertEqual(corps["warnings"], [
            "Text to speech (350 MB), Translation (750 MB) and Chat (1500 MB) no longer fit together in the 2050 MB "
            "left next to the locked models: each will be loaded when asked and unloaded for the others, which adds "
            "a loading time to the request."])
        self.assertEqual(commandes, [])
        # And so it goes: the chat model takes the place of the voice, then the voice the place of the chat model.
        self.libre = 950
        self.assertEqual(self.demander_modele("llm")[0].status, 200)
        self.assertEqual(commandes, ["stop plamo.service", "stop voix.service", "start chat.service"])
        libre = iter([550])
        passerelle.memoire_libre = lambda: next(libre, 2050)
        self.assertEqual(self.json("/v1/audio/speech", {"input": "Bonjour."})[0].status, 200)
        self.assertEqual(commandes[3:], ["stop chat.service", "start voix.service"])
        self.assertIn("transcription", CHARGES)
        # With 100 MB more the voice stays next to either text model: nothing to say.
        passerelle.memoire_totale = lambda: 3300
        self.assertEqual(self.regler("stt", locked=True)[1]["warnings"], [])

    def test_a_lock_says_which_channel_it_leaves_no_room_for(self):
        commandes, _ = self.machine("traduction", memoire=2600)
        statut, corps = self.regler("stt", locked=True)
        self.assertEqual((statut, corps["locked"]), (200, True))  # explained, not refused
        self.assertEqual(corps["warnings"], [
            "Chat (1500 MB) cannot be served while Speech to text (450 MB) is locked: lfm3-1.7b needs 1800 MB "
            "to load and 1450 MB are left of this machine's 2600 MB."])
        self.libre = 350
        self.assertEqual(self.refus(self.demander_modele("llm")), (
            503, "model_locked", "lfm3-1.7b needs 1800 MB: 1450 MB can be freed and Speech to text (450 MB) is "
                                 "locked. Unlock it or choose a smaller model."))
        self.assertEqual(commandes, [])
        # Both at once, with two locks to name.
        statut, corps = self.regler("tts", locked=True)
        self.assertEqual(corps["warnings"], [
            "Chat (1500 MB) cannot be served while Speech to text (450 MB) and Text to speech (350 MB) are locked: "
            "lfm3-1.7b needs 1800 MB to load and 1100 MB are left of this machine's 2600 MB."])

    def test_a_request_is_refused_rather_than_unload_a_locked_channel(self):
        commandes, _ = self.machine("traduction")
        self.etats(stt={"locked": True})
        self.assertEqual(self.refus(self.demander_modele("gemma-4-e2b")), (
            503, "model_locked", "gemma-4-e2b needs 3500 MB: 3300 MB can be freed and Speech to text (450 MB) is "
                                 "locked. Unlock it or choose a smaller model."))
        self.libre = 100  # no room even without the lock: the older refusal, which now says what is locked
        self.assertEqual(self.refus(self.demander_modele("gemma-4-e2b")), (
            503, "insufficient_memory", "gemma-4-e2b needs 3500 MB: 1200 MB can be freed and Speech to text "
                                        "(450 MB) is locked. Choose a smaller model."))
        self.assertEqual((commandes, CHARGES), ([], {"traduction", "transcription", "voix"}))

    def test_a_locked_text_model_keeps_the_other_one_out(self):
        commandes, _ = self.machine("discussion")
        self.etats(llm={"locked": True})
        suite = (": 2200 MB are free and Chat (1500 MB) is locked. Chat is locked on lfm3-1.7b, and this machine "
                 "holds one text model at a time: unlock it first.")
        self.assertEqual(self.refus(self.demander_modele("translation:en")),
                         (503, "model_locked", "plamo-3-translate needs 1050 MB" + suite))
        self.assertEqual(self.refus(self.demander_modele("qwen3.5-2b")),
                         (503, "model_locked", "qwen3.5-2b needs 2050 MB" + suite))
        self.erreur(self.form("/v1/pipeline", text="Bonjour.", translate_to="en"), 503, "model_locked")
        for modele in ("llm", "lfm3-1.7b"):
            self.assertEqual(self.demander_modele(modele)[0].status, 200)
        self.assertEqual((commandes, [recu[0] for recu in RECU]), ([], ["discussion", "discussion"]))

    def test_speech_is_refused_rather_than_unload_a_locked_text_model(self):
        commandes, _ = self.machine("discussion", dictee=False)
        CHARGES.add("transcription")
        self.etats(llm={"locked": True})
        self.libre = 200
        self.assertEqual(self.refus(self.json("/v1/audio/speech", {"input": "Bonjour."})), (
            503, "model_locked", "piper needs 650 MB: 200 MB are free and Chat (1500 MB) is locked. "
                                 "Unlock it or choose a smaller model."))
        self.assertEqual(commandes, [])
        self.libre = 700  # room next to the locked model
        self.assertEqual(self.json("/v1/audio/speech", {"input": "Bonjour."})[0].status, 200)
        self.assertEqual(commandes, ["start voix.service"])

    def test_a_request_still_unloads_what_is_not_locked(self):
        commandes, _ = self.machine("traduction")
        self.etats(tts={"locked": True})
        self.libre = 600  # LFM3 does not fit with the transcription: it goes, the locked voice stays
        self.assertEqual(self.demander_modele("lfm3-1.7b")[0].status, 200)
        self.assertEqual(commandes, ["stop plamo.service", "stop transcription.service", "start chat.service"])
        self.assertEqual(CHARGES, {"discussion", "voix"})
        self.etats(stt={"locked": True})  # locked, but not in memory: there is nothing to keep
        del commandes[:]
        self.libre = 2200
        self.assertEqual(self.demander_modele("translation:en")[0].status, 200)
        self.assertEqual(commandes, ["stop chat.service", "start transcription.service", "start plamo.service"])

    def eveillable(self, *charges, limite=4000, tenus=lambda unite: 5000, **options):
        """sans_systemd(), on a machine that lets a program pin `limite` MB, where `tenus` really are."""
        lanceur, dossier = self.sans_systemd(*charges, **options)
        lanceur.pinned = tenus
        for objet, nom, valeur in ((passerelle.launcher, "pin_limit_mb", lambda: limite), (passerelle, "SERVIS", {})):
            self.addCleanup(setattr, objet, nom, getattr(objet, nom))
            setattr(objet, nom, valeur)
        return lanceur, dossier

    def test_an_awake_channel_has_its_memory_pinned(self):
        modes, depart = [], passerelle.launcher.command
        self.addCleanup(setattr, passerelle.launcher, "command", depart)
        passerelle.launcher.command = lambda *a, **k: modes.append(a[-1]) or depart(*a, **k)
        lanceur, _ = self.eveillable("traduction", dictee=False)
        statut, corps = self.regler("translation", locked=True, awake=True)
        self.assertEqual((statut, corps["locked"], corps["awake"], corps["memory_pinned_mb"]), (200, True, True, 5000))
        self.assertEqual((lanceur.vus, modes), (["restart traduction"], [True]))  # pinned as it loads
        self.assertEqual(json.loads(self.etat.read_text(encoding="utf-8"))["channels"]["translation"],
                         {"locked": True, "warm": False, "awake": True})
        self.regler("translation", awake=True)  # nothing new
        self.assertEqual(len(lanceur.vus), 1)
        CHARGES.discard("traduction")  # fallen: loaded again without being asked, pinned
        passerelle.rechauffer()
        self.assertEqual((lanceur.vus[1:], modes), (["start traduction"], [True, True]))
        # Not loaded yet: loaded once, not twice.
        self.assertEqual(self.regler("stt", locked=True, awake=True)[0], 200)
        self.assertEqual((lanceur.vus[2:], modes[2:]), (["start transcription"], [True]))
        # Without its lock it is not awake, and starts as before.
        corps = self.regler("stt", locked=False)[1]
        self.assertNotIn("awake", corps)
        self.regler("stt", restart=True)
        self.assertEqual(modes[3:], [False])
        self.assertNotIn("awake", self.canaux()["llm"])

    def test_what_cannot_be_pinned_is_refused_with_its_figures(self):
        lanceur, _ = self.eveillable("traduction", dictee=False, limite=64)
        avant = self.canaux()
        self.assertEqual(self.refus(self.regler("translation", awake=True)), (
            409, "not_locked", "only a locked channel can be awake: lock Translation too"))
        self.assertEqual(self.refus(self.regler("translation", locked=True, awake=True)), (
            409, "cannot_pin", "plamo-3-translate needs 750 MB of pinned memory: this machine lets a program pin 64 MB "
            "(its « memlock » limit). Raise that limit, or keep Translation locked and warm."))
        passerelle.launcher.pin_limit_mb = lambda: None  # Windows
        self.assertEqual(self.refus(self.regler("translation", locked=True, awake=True))[:2], (409, "cannot_pin"))
        self.assertEqual((lanceur.vus, self.canaux()), ([], avant))

        # The limit allowed it, the system did not do it: the engine goes back to what it was.
        passerelle.launcher.pin_limit_mb = lambda: 4000
        lanceur.pinned = lambda unite: 0
        self.assertEqual(self.refus(self.regler("translation", locked=True, awake=True))[:2], (409, "cannot_pin"))
        self.assertEqual((lanceur.vus, self.canaux()["translation"]["locked"]), (["restart traduction"] * 2, False))
        self.assertEqual(self.refus(self.regler("stt", locked=True, awake=True))[:2], (409, "cannot_pin"))
        self.assertEqual((lanceur.vus[2:], CHARGES), (["start transcription", "stop transcription"], {"traduction"}))
        self.assertEqual((passerelle.A_EPINGLER, passerelle.etats()["translation"]), (set(), {"locked": False, "warm": False}))
        self.libre = 100  # no room to load it: refused as any lock, nothing is started again
        self.assertEqual(self.refus(self.regler("stt", locked=True, awake=True))[:2], (503, "insufficient_memory"))
        self.assertEqual(len(lanceur.vus), 4)

    def test_systemd_services_are_not_pinned(self):
        self.machine("traduction")
        self.assertEqual(self.refus(self.regler("translation", locked=True, awake=True))[:2], (409, "not_managed"))

    def test_an_awake_channel_is_woken_after_a_silence(self):
        self.eveillable("traduction", "discussion")
        self.etats(**{canal: {"locked": True, "awake": True} for canal in ("stt", "tts", "translation", "llm")})
        RECU.clear()
        passerelle.reveiller()
        self.assertEqual({recu[0] for recu in RECU}, {"transcription", "voix", "traduction", "discussion"})
        passerelle.reveiller()  # just used
        self.assertEqual(len(RECU), 4)
        passerelle.SERVIS["voix"] -= passerelle.REVEIL + 1
        with passerelle.VERROU_TEXTE:  # someone is served: from another thread, nothing waits and nothing is asked
            veille = threading.Thread(target=passerelle.reveiller)
            veille.start()
            veille.join(5)
        self.assertEqual(len(RECU), 4)
        passerelle.reveiller()
        self.assertEqual([recu[0] for recu in RECU[4:]], ["voix"])
        self.etats(stt={"locked": True}, tts={"awake": True})  # a lock alone, and a state nobody can have
        passerelle.SERVIS.clear()
        passerelle.reveiller()
        self.assertEqual(len(RECU), 5)

    def test_warm_channels_are_loaded_again_on_the_timer(self):
        commandes, _ = self.machine(dictee=False)
        self.etats(stt={"warm": True}, translation={"warm": True})
        passerelle.rechauffer()  # the first look, when the gateway starts
        self.assertEqual(commandes, ["start transcription.service", "start plamo.service"])
        passerelle.rechauffer()
        self.assertEqual(len(commandes), 2)  # in memory: nothing to do, and nothing else is started
        CHARGES.discard("transcription")  # stopped by hand, or fallen
        passerelle.rechauffer()
        self.assertEqual(commandes[2:], ["start transcription.service"])

    def test_a_warm_channel_waits_until_nothing_has_to_be_unloaded_for_it(self):
        commandes, chat = self.machine("discussion", dictee=False)
        self.etats(stt={"warm": True}, translation={"warm": True}, llm={"warm": True})
        self.libre = 500  # no room for the transcription, and the chat model holds the place of the translation
        passerelle.rechauffer()
        self.assertEqual(commandes, [])
        self.libre = 2200  # room, but next to a model that only fits alone, asked for by name
        (chat / "chat.env").write_text("MODELE=gemma-4-E2B_q4_0-it.gguf\n", encoding="utf-8")
        passerelle.rechauffer()
        self.assertEqual((commandes, CHARGES), ([], {"discussion"}))
        CHARGES.clear()  # the big model is gone: the first text model of the catalogue, not both
        passerelle.rechauffer()
        self.assertEqual(commandes, ["start transcription.service", "start plamo.service"])

    def test_a_warm_channel_is_unloaded_for_a_request_and_comes_back(self):
        commandes, _ = self.machine("traduction")
        self.etats(stt={"warm": True})
        self.assertEqual(self.demander_modele("gemma-4-e2b")[0].status, 200)
        self.assertEqual(commandes, ["stop plamo.service", "stop transcription.service", "stop voix.service",
                                     "restart chat.service"])
        passerelle.rechauffer()
        self.assertEqual(len(commandes), 4)  # not while the big model is there
        CHARGES.clear()
        passerelle.rechauffer()
        self.assertEqual(commandes[4:], ["start transcription.service"])  # the voice was not warm: it waits

    def test_keeping_a_channel_warm_loads_it_at_once_when_it_can(self):
        commandes, _ = self.machine("discussion", dictee=False)
        statut, corps = self.regler("tts", warm=True)
        self.assertEqual((statut, corps["loaded"], corps["warm"], corps["warnings"]), (200, True, True, []))
        self.assertEqual(commandes, ["start voix.service"])
        statut, corps = self.regler("translation", warm=True)
        self.assertEqual((statut, corps["loaded"], corps["warm"]), (200, False, True))
        self.assertEqual(corps["warnings"], [
            "Translation is kept warm but is not loaded now: plamo-3-translate needs 1050 MB: 2200 MB are free. "
            "Chat is loaded, and this machine holds one text model at a time: it has to be unloaded first."])
        self.assertEqual(self.regler("tts", warm=False)[1]["loaded"], True)  # no longer warm, not unloaded for that
        self.assertEqual(commandes, ["start voix.service"])

    def test_a_warm_reload_that_fails_is_not_tried_again_at_once(self):
        commandes, _ = self.machine(dictee=False)
        self.etats(tts={"warm": True})
        self.addCleanup(setattr, passerelle, "DELAI_CHARGEMENT", passerelle.DELAI_CHARGEMENT)
        passerelle.DELAI_CHARGEMENT = -1
        passerelle.systemctl = lambda action, unite: commandes.append(f"{action} {unite}")  # it never comes up
        with contextlib.redirect_stdout(io.StringIO()) as journal:
            passerelle.rechauffer()
            passerelle.rechauffer()
        self.assertEqual(commandes, ["start voix.service"])
        self.assertIn("warm reload of tts", journal.getvalue())

    def test_nothing_changes_when_no_state_is_set(self):
        self.etat.unlink()  # a machine that never heard of states
        passerelle.ETATS = None
        commandes, _ = self.machine("traduction")
        with contextlib.redirect_stdout(io.StringIO()):
            passerelle.rechauffer()
            self.assertEqual(commandes, [])
            # The two refusals of version 1, with their code.
            self.libre = 100
            self.assertEqual(self.refus(self.demander_modele("gemma-4-e2b")), (
                503, "insufficient_memory", "gemma-4-e2b needs 3500 MB: 1650 MB can be freed. Choose a smaller model."))
            CHARGES.discard("voix")
            self.assertEqual(self.refus(self.json("/v1/audio/speech", {"input": "Bonjour."})), (
                503, "insufficient_memory", "Text to speech needs 650 MB to load: 100 MB are free."))
        self.assertEqual(commandes, ["stop plamo.service"])
        self.assertFalse(self.etat.exists())

    # --- version 2: the channels are those of the catalogue

    def autre_passerelle(self, catalogue):
        """A second gateway in this process, started on another catalogue; the requests go to it."""
        with unittest.mock.patch.dict(os.environ, MOAWEE_CATALOGUE=str(catalogue)):
            fiche = importlib.util.spec_from_file_location("passerelle_autre", RACINE / "pipeline" / "passerelle.py")
            autre = importlib.util.module_from_spec(fiche)
            fiche.loader.exec_module(autre)
        autre.PILOTE, autre.FICHIER_ETAT, autre.memoire_totale = False, self.etat, lambda: 3847
        autre.MOTEURS, autre.CONNEXIONS = True, passerelle.CONNEXIONS
        autre.SERVICES.update(self.adresses)
        serveur = demarrer(autre.Handler)
        self.addCleanup(serveur.server_close)
        self.addCleanup(serveur.shutdown)
        self.client = http.client.HTTPConnection("127.0.0.1", serveur.server_address[1], timeout=10)
        self.addCleanup(self.client.close)
        return autre

    def test_a_channel_of_the_catalogue_that_no_route_serves(self):
        maison = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, maison)
        catalogue = json.loads((RACINE / "catalogue" / "models.json").read_text(encoding="utf-8"))
        catalogue["channels"]["image"] = {"name": "Image", "streaming": "whole", "default": "pixel-1b"}
        catalogue["models"]["pixel-1b"] = {"name": "Pixel 1B", "channels": ["image"], "engine": "pixel.cpp",
                                           "files": ["pixel-1b.gguf"], "memory_mb": 2000}
        self.installer(maison / "models.json", json.dumps(catalogue))
        autre = self.autre_passerelle(maison / "models.json")
        liste, canaux = self.liste(), self.canaux()
        self.assertEqual(list(liste), ["transcription", "voix", "plamo-3-translate", "lfm3-1.7b", "qwen3.5-2b",
                                       "ministral-3-3b", "gemma-4-e2b", "cohere-transcribe-2.0-nano", "piper",
                                       "kokoro", "pixel-1b"])
        self.assertEqual(liste["pixel-1b"], {
            "id": "pixel-1b", "object": "model", "created": 0, "owned_by": "moawee", "role": "image",
            "memoire_mo": 2000, "channels": ["image"], "memory_mb": 2000, "installed": True, "active": ["image"],
            "loaded": False, "exclusive": False, "locked": False, "warm": False})
        self.assertEqual(list(canaux), ["stt", "tts", "translation", "llm", "image"])
        self.assertEqual(canaux["image"], {"name": "Image", "model": "pixel-1b", "models": ["pixel-1b"],
                                           "streaming": "whole", "loaded": False, "locked": False, "warm": False})
        # No route serves it yet: on the others it is a model of another kind, not an unknown one.
        for modele in ("pixel-1b", "image"):
            self.erreur(self.demander_modele(modele), 400, "model_not_supported")
            self.erreur(self.json("/v1/audio/speech", {"model": modele, "input": "x"}), 400, "model_not_supported")
            self.erreur(self.form("/v1/audio/transcriptions", file=b"x", model=modele), 400, "model_not_supported")
        self.erreur(self.demander_modele("pixel-2b"), 404, "model_not_found")
        self.assertEqual(RECU, [])
        self.assertEqual(self.demander_modele("llm")[0].status, 200)  # the four known channels keep their routes
        # On the machine: there when its file is, and never started, the gateway has no service for it.
        commandes = []
        autre.PILOTE, autre.CHAT, autre.systemctl = True, maison / "chat", lambda *appel: commandes.append(appel)
        self.assertNotIn("image", self.canaux())
        self.assertNotIn("pixel-1b", self.liste())
        self.assertEqual(self.refus(self.regler("image", locked=True))[:2], (404, "channel_not_found"))
        self.installer(maison / "pixel.cpp" / "models" / "pixel-1b.gguf")
        self.assertEqual(self.regler("image", locked=True, warm=True), (200, dict(
            canaux["image"], locked=True, warm=True, warnings=[])))
        autre.rechauffer()
        self.assertEqual(commandes, [])
        self.assertEqual((self.liste()["pixel-1b"]["locked"], self.liste()["pixel-1b"]["loaded"]), (True, False))

    # --- streams arrive piece by piece (the transcription comes whole: test_transcription_en_flux)

    def ouvrir(self, chemin, corps, mime="application/json"):
        """Closes the gate of the fake services and leaves the answer open, to read it as it comes."""
        SUITE.clear()
        self.addCleanup(SUITE.set)
        self.client.request("POST", chemin, corps, {"Content-Type": mime})
        return self.client.getresponse()

    def suivant(self, reponse):
        """The next event of an open stream."""
        ligne = reponse.readline()
        self.assertTrue(ligne.startswith(b"data: "), ligne)
        self.assertEqual(reponse.readline(), b"\n")  # the empty line that ends an event
        return json.loads(ligne[6:])

    def test_chat_stream_comes_word_by_word(self):
        reponse = self.ouvrir("/v1/chat/completions", json.dumps(
            {"model": "llm", "stream": True, "messages": [{"role": "user", "content": "x"}]}).encode())
        self.assertEqual(reponse.getheader("Content-Type"), "text/event-stream")
        # The model is still writing: its first word is already here.
        self.assertEqual(self.suivant(reponse)["choices"][0]["delta"], {"content": "Salut. "})
        SUITE.set()
        reste = reponse.read()
        self.assertEqual([e["choices"][0]["delta"].get("content") for e in self.evenements(reste)],
                         ["Oui ", "!", None])
        self.assertTrue(reste.rstrip().endswith(b"data: [DONE]"))

    def test_speech_stream_comes_sentence_by_sentence(self):
        reponse = self.ouvrir("/v1/audio/speech", json.dumps(
            {"model": "tts", "input": "Un. Deux ! Trois.", "stream_format": "sse"}).encode())
        # The second sentence is not spoken yet: the first one can already be played.
        premier = self.suivant(reponse)
        self.assertEqual((premier["type"], base64.b64decode(premier["audio"])), ("speech.audio.delta", b"AUDIO:Un."))
        SUITE.set()
        recus = self.evenements(reponse.read())
        self.assertEqual([e["type"] for e in recus], ["speech.audio.delta"] * 2 + ["speech.audio.done"])
        self.assertEqual([base64.b64decode(e["audio"]) for e in recus[:2]], [b"AUDIO:Deux !", b"AUDIO:Trois."])

    def test_pipeline_stream_passes_each_piece_on_as_it_comes(self):
        reponse = self.ouvrir("/v1/pipeline", *formulaire(file=b"x", translate_to="en", speak="true", stream="true"))
        # The translation has only given its first sentence, and that sentence is already spoken.
        debut = [self.suivant(reponse) for _ in range(3)]
        self.assertEqual([e["type"] for e in debut], ["transcript.text.done", "result.delta", "speech.audio.delta"])
        self.assertEqual((debut[0]["text"], debut[1]["delta"], base64.b64decode(debut[2]["audio"])),
                         ("Bonjour. Il fait beau.", "Hello. ", b"AUDIO:Hello."))
        SUITE.set()
        suite = self.evenements(reponse.read())
        self.assertEqual([e["type"] for e in suite],
                         ["result.delta", "result.delta", "result.done", "speech.audio.delta", "pipeline.done"])
        self.assertEqual((suite[0]["delta"], suite[1]["delta"], suite[2]["text"], base64.b64decode(suite[3]["audio"])),
                         ("Nice ", "weather.", "Hello. Nice weather.", b"AUDIO:Nice weather."))
        self.assertIn("total", suite[4]["timing"])

    # --- version 2: connections (docs/spec-v2.md, « Connections »)

    def connexion(self, methode="GET", chemin="", corps=None):
        """A call to the administration routes of the connections: (HTTP status, answer)."""
        reponse, recu = self.demander(methode, "/moawee/v1/connections" + chemin,
                                      None if corps is None else json.dumps(corps).encode(),
                                      {"Content-Type": "application/json"})
        return reponse.status, json.loads(recu)

    def relier(self, nom="lm", **champs):
        """Adds a connection to the fake program, as the administration page does."""
        return self.connexion("POST", corps=dict({"id": nom, "name": "LM Studio", "kind": "openai",
                                                  "address": self.adresse, "channels": ["llm", "translation"]},
                                                 **champs))

    def lmstudio(self):
        """The fake program becomes LM Studio: its own list says what each model is, and which are loaded."""
        PROGRAMME["modeles"].append({"id": "nomic-v2", "object": "model"})
        PROGRAMME["lmstudio"] = [{"id": nom, "type": genre, "state": etat} for nom, genre, etat in (
            ("gemma-4-e4b", "vlm", "not-loaded"), ("google/translategemma-4b", "llm", "loaded"),
            ("text-embedding-nomic-embed-text-v1.5", "embeddings", "not-loaded"),
            ("whisper-large-v3", "llm", "not-loaded"), ("kokoro", "llm", "not-loaded"),
            ("nomic-v2", "embeddings", "not-loaded"))]

    def eteint(self):
        """An address of this machine where nothing listens, and a short patience: Windows takes two
        seconds to say that a port is closed."""
        self.addCleanup(setattr, connections, "SHORT", connections.SHORT)
        self.addCleanup(setattr, passerelle, "DELAI", passerelle.DELAI)
        connections.SHORT = passerelle.DELAI = 0.5
        serveur = ThreadingHTTPServer(("127.0.0.1", 0), Programme)
        serveur.server_close()
        return f"http://127.0.0.1:{serveur.server_address[1]}/v1"

    def attendre_les_programmes(self):
        """Until the programs asked in the background have answered, or not."""
        limite = time.monotonic() + 5
        while passerelle.CONNEXIONS.asking and time.monotonic() < limite:
            time.sleep(0.01)
        self.assertEqual(passerelle.CONNEXIONS.asking, set())

    def test_nothing_changes_without_a_connection(self):
        self.assertEqual(self.connexion(), (200, {"connections": []}))
        self.assertFalse(self.etat.with_name("connections.json").exists())  # looking writes nothing
        self.assertTrue(all("/" not in nom and "connection" not in m for nom, m in self.liste().items()))
        self.assertEqual(self.refus(self.demander_modele("lm/gemma-4-e4b"))[:2], (404, "model_not_found"))
        self.assertEqual(PROGRAMME["vus"], [])

    def test_a_missing_or_broken_connections_file_means_no_connection(self):
        fichier = self.etat.with_name("connections.json")
        une = {"id": "ici", "name": "Here", "kind": "openai", "address": "http://127.0.0.1:9/v1"}
        for contenu, lignes, restent in (
                (None, [], []), ("{", ["not read"], []), ("[]", ["not read"], []),
                ('{"connections": 5}', ["not read"], []), ('{"connections": []}', [], []),
                (json.dumps({"connections": [une, "x", dict(une, id="Wrong Id"), dict(une, id="là", kind="mcp")]}),
                 ["one left out"] * 3, ["ici"])):
            fichier.unlink(missing_ok=True)
            if contenu is not None:
                fichier.write_text(contenu, encoding="utf-8")
            relies = self.redemarrer()
            relies.seen["ici"] = {"ok": False, "ms": None, "error": None, "models": {}, "at": time.monotonic()}
            with contextlib.redirect_stdout(io.StringIO()) as journal:
                self.assertEqual([c["id"] for c in self.connexion()[1]["connections"]], restent, contenu)
                self.assertEqual(self.demander("GET", "/v1/models")[0].status, 200)
                self.assertEqual(self.demander("GET", "/v1/capabilities")[0].status, 200)
            sorties = journal.getvalue().splitlines()
            self.assertEqual(len(sorties), len(lignes), contenu)  # said once, not at each request
            self.assertTrue(all(attendu in sortie for attendu, sortie in zip(lignes, sorties)), sorties)

    def test_a_connection_is_kept_in_its_file_and_its_key_is_never_given(self):
        PROGRAMME["cle"] = "sk-secret"
        statut, carte = self.relier(key=" sk-secret ")
        self.assertEqual((statut, carte["has_key"], carte["ok"], carte["error"]), (200, True, True, None))
        fichier = self.etat.with_name("connections.json")
        self.assertEqual(json.loads(fichier.read_text(encoding="utf-8")), {"connections": [{
            "kind": "openai", "remote": False, "models": {}, "channels": ["llm", "translation"], "id": "lm",
            "name": "LM Studio", "address": self.adresse, "key": "sk-secret", "program": "openai"}]})
        self.assertEqual(sorted(f.name for f in fichier.parent.iterdir()), ["connections.json", "state.json"])
        if os.name != "nt":
            self.assertEqual(fichier.stat().st_mode & 0o077, 0)  # it holds the key: its owner only
        self.redemarrer()  # the gateway starts again: the connection is there, with its key
        self.assertEqual(self.demander_modele("lm/gemma-4-e4b")[0].status, 200)
        self.assertEqual(PROGRAMME["entetes"]["Authorization"], "Bearer sk-secret")
        # No route gives the key, changing something else keeps it, "" removes it.
        statut, change = self.connexion("PUT", "/lm", {"name": "Studio"})
        self.assertEqual((statut, change["name"], change["has_key"], change["ok"]), (200, "Studio", True, True))
        for chemin in ("/moawee/v1/connections", "/v1/models", "/moawee/v1/capabilities"):
            recu = self.demander("GET", chemin)[1].decode()
            self.assertNotIn("sk-secret", recu)
            self.assertNotIn('"key"', recu)
        self.assertNotIn("sk-secret", json.dumps([carte, change, self.connexion("POST", "/lm/test")]))
        statut, sans = self.connexion("PUT", "/lm", {"key": ""})
        self.assertEqual((sans["has_key"], sans["ok"], sans["error"]["code"], sans["error"]["type"]),
                         (False, False, "invalid_api_key", "upstream_error"))  # the program's own refusal
        self.assertNotIn("key", json.loads(fichier.read_text(encoding="utf-8"))["connections"][0])

    def test_connections_file_that_cannot_be_written_adds_nothing(self):
        fichier = self.etat.with_name("connections.json")
        fichier.mkdir()  # a folder where the file should be
        self.addCleanup(fichier.rmdir)
        with contextlib.redirect_stdout(io.StringIO()):
            self.redemarrer()
            self.assertEqual(self.refus(self.relier())[:2], (500, "connections_not_saved"))
            self.assertEqual(self.connexion(), (200, {"connections": []}))

    def test_connection_routes(self):
        self.lmstudio()
        statut, carte = self.relier()
        trouves = [
            {"id": "lm/gemma-4-e4b", "model": "gemma-4-e4b", "channels": ["llm"], "hidden": False, "loaded": False},
            {"id": "lm/google/translategemma-4b", "model": "google/translategemma-4b", "channels": ["translation"],
             "hidden": False, "loaded": True},
            {"id": "lm/text-embedding-nomic-embed-text-v1.5", "model": "text-embedding-nomic-embed-text-v1.5",
             "channels": [], "hidden": False, "loaded": False},
            {"id": "lm/whisper-large-v3", "model": "whisper-large-v3", "channels": ["llm"], "hidden": False,
             "loaded": False},
            {"id": "lm/kokoro", "model": "kokoro", "channels": ["llm"], "hidden": False, "loaded": False},
            {"id": "lm/nomic-v2", "model": "nomic-v2", "channels": [], "hidden": False, "loaded": False}]
        self.assertEqual((statut, carte), (200, {
            "id": "lm", "name": "LM Studio", "kind": "openai", "address": self.adresse,
            "channels": ["llm", "translation"], "remote": False, "has_key": False, "models": {},
            "program": "lmstudio", "ok": True, "time_ms": carte["time_ms"], "error": None, "found": trouves}))
        self.assertIsInstance(carte["time_ms"], int)
        self.assertEqual(self.connexion(), (200, {"connections": [carte]}))
        # Changed: the whole connection, as the administration page sends it back.
        corrections = {"whisper-large-v3": {"hidden": True}, "gemma-4-e4b": {"channels": ["translation", "llm"]},
                       "kokoro": {"hidden": False}}
        statut, change = self.connexion("PUT", "/lm", dict(carte, name="Studio", models=corrections))
        self.assertEqual((statut, change["name"], change["models"]), (200, "Studio", {
            "whisper-large-v3": {"hidden": True}, "gemma-4-e4b": {"channels": ["translation", "llm"]}}))
        self.assertEqual([(m["model"], m["channels"], m["hidden"]) for m in change["found"][:4]], [
            ("gemma-4-e4b", ["llm", "translation"], False), ("google/translategemma-4b", ["translation"], False),
            ("text-embedding-nomic-embed-text-v1.5", [], False), ("whisper-large-v3", [], True)])
        # Tested: the answer time and the models found.
        statut, essai = self.connexion("POST", "/lm/test", {})
        self.assertEqual((statut, essai), (200, {"ok": True, "time_ms": essai["time_ms"], "found": change["found"]}))
        self.assertEqual(self.demander("GET", "/health")[0].status, 200)  # the body of the test was read
        # A second one, then both removed.
        self.assertEqual(self.relier("autre", name="Other", channels=["llm"])[0], 200)
        self.assertEqual([c["id"] for c in self.connexion()[1]["connections"]], ["lm", "autre"])
        self.assertEqual(self.connexion("DELETE", "/lm"), (200, {"deleted": "lm"}))
        self.assertEqual(self.connexion("DELETE", "/autre"), (200, {"deleted": "autre"}))
        self.assertEqual(self.connexion(), (200, {"connections": []}))
        self.assertEqual(json.loads(self.etat.with_name("connections.json").read_text(encoding="utf-8")),
                         {"connections": []})
        self.assertNotIn("lm/gemma-4-e4b", self.liste())

    def test_connection_routes_refusals(self):
        self.relier()
        self.assertEqual(self.refus(self.relier())[:2], (409, "connection_exists"))
        for methode, chemin in (("PUT", "/nowhere"), ("DELETE", "/nowhere"), ("POST", "/nowhere/test")):
            self.assertEqual(self.refus(self.connexion(methode, chemin, {}))[:2], (404, "connection_not_found"))
        # Under /moawee/v1/ only, and nothing else there.
        self.erreur(self.demander("GET", "/v1/connections"), 404, "not_found")
        self.erreur(self.json("/v1/connections", {"id": "x", "address": self.adresse}), 404, "not_found")
        self.erreur(self.demander("DELETE", "/v1/connections/lm"), 404, "not_found")
        self.erreur(self.json("/moawee/v1/connections/lm/other", {}), 404, "not_found")
        self.erreur(self.demander("DELETE", "/moawee/v1/connections"), 404, "not_found")
        # The key and Origin rules of every route.
        self.erreur(self.demander("GET", "/moawee/v1/connections", entetes={"Origin": "http://mal.test"}),
                    403, "origin_refused")
        passerelle.CLE = "abc"
        self.erreur(self.demander("GET", "/moawee/v1/connections"), 401, "invalid_api_key")
        passerelle.CLE = ""
        # From the machine itself only, like the channel states.
        self.addCleanup(setattr, passerelle, "local", passerelle.local)
        passerelle.local = lambda adresse: False
        for methode, chemin in (("GET", ""), ("POST", ""), ("PUT", "/lm"), ("DELETE", "/lm"), ("POST", "/lm/test")):
            statut, code, message = self.refus(self.connexion(methode, chemin, None if methode == "GET" else {}))
            self.assertEqual((statut, code), (403, "local_only"), (methode, chemin))
            self.assertIn("from the machine itself only", message)
        self.assertEqual(self.demander("GET", "/health")[0].status, 200)
        passerelle.local = lambda adresse: True
        self.assertEqual([c["id"] for c in self.connexion()[1]["connections"]], ["lm"])  # nothing was changed

    def test_a_connection_with_a_wrong_field_is_refused_in_plain_words(self):
        bon = {"id": "x", "name": "X", "kind": "openai", "address": self.adresse, "channels": ["llm"]}
        for champs, raison in (
                ({"id": "Mon Studio"}, "« id » is a short name"), ({"id": ""}, "« id »"), ({"id": 3}, "« id »"),
                ({"id": "a/b"}, "« id »"), ({"id": "x" * 33}, "« id »"),
                ({"name": ""}, "« name »"), ({"name": "n" * 61}, "« name »"),
                ({"kind": "mcp"}, "openai, voicestudio, wangp, freevideo"),
                ({"kind": "ollama"}, "« kind » is the API"), ({"kind": ["openai"]}, "« kind »"),
                ({"address": None}, "« address »"), ({"address": "127.0.0.1:1234"}, "« address »"),
                ({"address": "ftp://127.0.0.1/v1"}, "« address »"), ({"address": "http://"}, "« address »"),
                ({"address": "http://moi:secret@127.0.0.1:1234/v1"}, "« address »"),
                ({"address": "http://127.0.0.1:1234/v1?key=1"}, "« address »"),
                ({"address": "http://127.0.0.1:port/v1"}, "« address »"),
                ({"channels": []}, "« channels »"), ({"channels": "llm"}, "« channels »"),
                ({"channels": ["llm", "image"]}, "among stt, tts, translation, llm"),
                ({"remote": "yes"}, "« remote »"), ({"key": 5}, "« key »"), ({"key": "a\nb"}, "« key »"),
                ({"models": []}, "« models »"), ({"models": {"m": "hidden"}}, "« m »"),
                ({"models": {"m": {"hidden": "yes"}}}, "« m »"), ({"models": {"m": {"channels": "llm"}}}, "« m »"),
                ({"models": {"m": {"memory_mb": 5}}}, "« m »"),
                ({"models": {"m": {"channels": ["tts"]}}}, "« m » cannot serve tts"),
                ({"password": "x"}, "unknown field « password »")):
            statut, code, message = self.refus(self.connexion("POST", corps=dict(bon, **champs)))
            self.assertEqual((statut, code), (400, "invalid_body"), champs)
            self.assertIn(raison, message)
        for corps in ([], "x", 3):
            self.assertEqual(self.refus(self.connexion("POST", corps=corps))[:2], (400, "invalid_body"))
        self.erreur(self.demander("POST", "/moawee/v1/connections", b"{"), 400, "invalid_body")
        self.assertEqual(self.refus(self.connexion("POST", corps={"address": self.adresse}))[:2],
                         (400, "invalid_body"))  # the caller gives the id
        self.assertEqual(self.connexion()[1], {"connections": []})
        self.assertEqual(PROGRAMME["vus"], [])  # nothing was asked of the program
        # What is left out takes its usual value, and an address without a path is the one of OpenAI's routes.
        statut, carte = self.connexion("POST", corps={"id": "court", "address": self.adresse[:-3] + "/"})
        self.assertEqual((statut, carte["name"], carte["kind"], carte["address"], carte["channels"], carte["ok"]),
                         (200, "court", "openai", self.adresse, ["llm", "translation"], True))
        # Changing: the id stays, and a wrong field changes nothing.
        self.assertEqual(self.refus(self.connexion("PUT", "/court", {"id": "long"}))[:2], (400, "invalid_body"))
        self.assertEqual(self.refus(self.connexion("PUT", "/court", {"channels": ["video"]}))[:2],
                         (400, "invalid_body"))
        self.assertEqual(self.connexion()[1]["connections"][0]["channels"], ["llm", "translation"])

    def test_a_connection_is_local_unless_it_says_remote(self):
        vues = []
        noms = {"studio.home": {"192.168.1.20"}, "example.com": {"93.184.216.34"},
                "mixed.example": {"10.0.0.2", "2606:2800:220:1::1"}, "localhost": {"127.0.0.1", "::1"}}

        def adresses(hote):
            vues.append(hote)
            if hote in noms:
                return noms[hote]
            if re.fullmatch(r"[0-9a-f.:]+", hote):
                return {hote}
            raise OSError("unknown name")
        self.addCleanup(setattr, connections, "addresses", connections.addresses)
        connections.addresses = adresses
        for rang, (adresse, locale) in enumerate((
                ("http://127.0.0.1:1/v1", True), ("http://localhost:1/v1", True), ("http://[::1]:1/v1", True),
                ("http://192.168.1.20:1/v1", True), ("http://10.1.2.3:1/v1", True), ("http://172.16.9.9:1/v1", True),
                ("http://169.254.1.1:1/v1", True), ("http://[fd00::1]:1/v1", True), ("http://studio.home:1/v1", True),
                ("http://8.8.8.8:1/v1", False), ("https://example.com/v1", False), ("http://172.32.0.1/v1", False),
                ("http://[2606:2800:220:1::1]/v1", False), ("http://mixed.example/v1", False),
                ("http://unknown.example/v1", False), ("http://100.64.0.7:1/v1", False))):
            passerelle.CONNEXIONS.seen.clear()
            with unittest.mock.patch.object(connections.Connections, "ask"):  # the address alone is looked at
                statut, recu = self.connexion("POST", corps={"id": f"c{rang}", "address": adresse})
                if locale:
                    self.assertEqual((statut, recu["remote"]), (200, False), adresse)
                    continue
                self.assertEqual(self.refus((statut, recu))[:2], (400, "connection_not_local"), adresse)
                self.assertIn('"remote": true', recu["error"]["message"])
                # Said so, it is accepted, and the name is not even looked up.
                del vues[:]
                statut, recu = self.connexion("POST", corps={"id": f"c{rang}", "address": adresse, "remote": True})
                self.assertEqual((statut, recu["remote"], vues), (200, True, []), adresse)
                # Local again only if the address is.
                self.assertEqual(self.refus(self.connexion("PUT", f"/c{rang}", {"remote": False}))[:2],
                                 (400, "connection_not_local"))
        # A name is looked up when the connection is added or its address changed, never for a request.
        self.assertEqual(self.relier("ici")[0], 200)
        self.assertEqual(vues[-1], "127.0.0.1")
        del vues[:]
        self.assertEqual(self.connexion("PUT", "/ici", {"name": "Here"})[0], 200)
        self.assertEqual(self.connexion("POST", "/ici/test")[0], 200)
        self.assertEqual(self.demander_modele("ici/gemma-4-e4b")[0].status, 200)
        self.assertEqual((self.demander("GET", "/v1/models")[0].status, vues), (200, []))

    def test_a_vpn_range_is_local_once_it_is_listed(self):
        self.addCleanup(setattr, connections, "LOCAL_NETWORKS", connections.LOCAL_NETWORKS)
        corps = {"id": "vpn", "address": "http://100.64.0.7:1/v1"}
        self.assertEqual(self.refus(self.connexion("POST", corps=corps))[:2], (400, "connection_not_local"))
        with contextlib.redirect_stdout(io.StringIO()) as journal:
            connections.LOCAL_NETWORKS = connections.local_networks(" 100.64.0.0/10, tailscale ,, 10.0.0.300/8,fd7a::/48")
        lignes = journal.getvalue().splitlines()
        self.assertEqual(len(lignes), 2)  # one line for each wrong entry, and the others are kept
        self.assertIn("« tailscale » is not a network", lignes[0])
        with unittest.mock.patch.object(connections.Connections, "ask"):  # the address alone is looked at
            statut, carte = self.connexion("POST", corps=corps)
        self.assertEqual((statut, carte["remote"], carte["ok"]), (200, False, False))  # local now
        self.assertEqual(self.refus(self.connexion("POST", corps=dict(corps, id="autre", address="http://100.128.0.1/v1")))[:2],
                         (400, "connection_not_local"))

    def test_local_addresses(self):
        for adresse, attendu in (("127.0.0.1", True), ("127.9.9.9", True), ("::1", True), ("10.255.0.1", True),
                                 ("172.16.0.1", True), ("172.31.255.254", True), ("172.32.0.1", False),
                                 ("192.168.0.9", True), ("192.169.0.9", False), ("169.254.3.4", True),
                                 ("fe80::1", True), ("fe80::1%eth0", True), ("fd12:3456::1", True),
                                 ("::ffff:192.168.1.2", True), ("::ffff:8.8.8.8", False), ("100.64.0.1", False),
                                 ("8.8.8.8", False), ("2001:4860:4860::8888", False), ("0.0.0.0", False),
                                 ("localhost", False), ("", False)):  # in figures only: a name says nothing
            self.assertEqual(connections.is_local(adresse), attendu, adresse)
        with contextlib.redirect_stdout(io.StringIO()) as journal:
            self.assertEqual(connections.local_networks(""), connections.local_networks(" , "))
        self.assertEqual(journal.getvalue(), "")

    def test_connected_models_are_listed_with_their_channels(self):
        self.lmstudio()
        self.relier()
        liste = self.liste()
        self.assertEqual(list(liste)[:10], ["transcription", "voix", "plamo-3-translate", "lfm3-1.7b", "qwen3.5-2b",
                                            "ministral-3-3b", "gemma-4-e2b", "cohere-transcribe-2.0-nano", "piper",
                                            "kokoro"])  # the machine's own, as before
        # Embedding models are left out: LM Studio says which they are, or their name does.
        self.assertEqual(list(liste)[10:], ["lm/gemma-4-e4b", "lm/google/translategemma-4b", "lm/whisper-large-v3",
                                            "lm/kokoro"])
        self.assertEqual(liste["lm/gemma-4-e4b"], {
            "id": "lm/gemma-4-e4b", "object": "model", "created": 0, "owned_by": "lm", "connection": "lm",
            "channels": ["llm"], "memory_mb": None, "installed": True, "active": [], "loaded": False})
        self.assertEqual(liste["lm/google/translategemma-4b"], {
            "id": "lm/google/translategemma-4b", "object": "model", "created": 0, "owned_by": "lm",
            "connection": "lm", "channels": ["translation"], "memory_mb": None, "installed": True, "active": [],
            "loaded": True})
        self.assertEqual(liste["lfm3-1.7b"]["active"], ["llm"])  # the machine's own model is still the channel's
        canaux = self.canaux()
        self.assertEqual({canal: (c["model"], c["models"]) for canal, c in canaux.items()}, {
            "stt": ("cohere-transcribe-2.0-nano", ["cohere-transcribe-2.0-nano"]),
            "tts": ("piper", ["piper", "kokoro"]),
            "translation": ("plamo-3-translate", ["plamo-3-translate", "lm/google/translategemma-4b"]),
            "llm": ("lfm3-1.7b", ["lfm3-1.7b", "qwen3.5-2b", "ministral-3-3b", "gemma-4-e2b", "lm/gemma-4-e4b",
                                  "lm/whisper-large-v3", "lm/kokoro"])})
        # « channels » says that it listens and speaks too, « models » corrects a guess or hides a model.
        statut, carte = self.connexion("PUT", "/lm", {"channels": ["stt", "tts", "translation", "llm"], "models": {
            "gemma-4-e4b": {"channels": ["llm", "translation"]}, "google/translategemma-4b": {"hidden": True},
            "nomic-v2": {"channels": ["llm"]}}})
        self.assertEqual({m["model"]: m["channels"] for m in carte["found"]}, {
            "gemma-4-e4b": ["translation", "llm"], "google/translategemma-4b": [], "whisper-large-v3": ["stt"],
            "text-embedding-nomic-embed-text-v1.5": [], "kokoro": ["tts"], "nomic-v2": ["llm"]})
        self.assertEqual({nom: m["channels"] for nom, m in self.liste().items() if "connection" in m}, {
            "lm/gemma-4-e4b": ["translation", "llm"], "lm/whisper-large-v3": ["stt"], "lm/kokoro": ["tts"],
            "lm/nomic-v2": ["llm"]})
        self.assertEqual([c["models"][-1] for c in self.canaux().values()],
                         ["lm/whisper-large-v3", "lm/kokoro", "lm/gemma-4-e4b", "lm/nomic-v2"])
        # Any other program: the names alone say.
        del PROGRAMME["lmstudio"]
        statut, essai = self.connexion("POST", "/lm/test")
        self.assertEqual((self.connexion()[1]["connections"][0]["program"], "loaded" in essai["found"][0]),
                         ("openai", False))
        self.assertEqual(essai["found"][-1], {"id": "lm/nomic-v2", "model": "nomic-v2", "channels": ["llm"],
                                              "hidden": False})
        self.assertNotIn("loaded", self.liste()["lm/gemma-4-e4b"])

    def test_what_a_name_says_of_a_model(self):
        relies = passerelle.CONNEXIONS
        texte = {"id": "c", "channels": ["translation", "llm"], "models": {}}
        tout = dict(texte, channels=["stt", "tts", "translation", "llm"])
        for nom, attendu, partout in (
                ("gemma-4-e4b", ["llm"], ["llm"]), ("qwen/qwen3-4b", ["llm"], ["llm"]), ("llama3.2:3b", ["llm"], ["llm"]),
                ("google/translategemma-4b", ["translation"], ["translation"]),
                ("mmnga/plamo-3-translate-gguf", ["translation"], ["translation"]),
                ("nllb-200-distilled-600m", ["translation"], ["translation"]),
                ("hunyuan-mt-7b", ["translation"], ["translation"]),
                ("text-embedding-3-small", [], []), ("nomic-embed-text", [], []), ("bge-m3", [], []),
                ("BAAI/bge-reranker-v2-m3", [], []), ("multilingual-e5-large", [], []),
                ("whisper-1", ["llm"], ["stt"]), ("Systran/faster-whisper-small", ["llm"], ["stt"]),
                ("gpt-4o-transcribe", ["llm"], ["stt"]), ("parakeet-tdt-0.6b", ["llm"], ["stt"]),
                ("tts-1", ["llm"], ["tts"]), ("gpt-4o-mini-tts", ["llm"], ["tts"]), ("kokoro", ["llm"], ["tts"])):
            self.assertEqual((relies.channels_of(texte, nom), relies.channels_of(tout, nom)), (attendu, partout), nom)
        # A connection that serves no chat: a name that says nothing is whatever the connection is for.
        self.assertEqual(relies.channels_of(dict(texte, channels=["translation"]), "gemma-4-e4b"), ["translation"])
        self.assertEqual(relies.channels_of(dict(texte, channels=["stt", "tts"]), "speaches-1"), ["stt", "tts"])
        self.assertEqual(relies.channels_of(dict(texte, channels=["tts"]), "whisper-1"), ["tts"])
        self.assertEqual(relies.channels_of(dict(texte, channels=["llm"]), "translategemma"), ["llm"])

    def test_a_slow_or_dead_program_never_slows_the_models_down(self):
        eteinte = self.eteint()
        self.addCleanup(LENT.set)
        LENT.clear()  # the program takes the request and does not answer
        self.etat.with_name("connections.json").write_text(json.dumps({"connections": [
            {"id": "lent", "name": "Slow", "kind": "openai", "address": self.adresse},
            {"id": "eteint", "name": "Off", "kind": "openai", "address": eteinte}]}), encoding="utf-8")
        relies = self.redemarrer()  # as the gateway finds them when it starts: neither has been asked yet
        connections.SHORT = 4
        debut = time.monotonic()
        liste, canaux = self.liste(), self.canaux()
        self.assertLess(time.monotonic() - debut, 1.5)
        # Both are asked meanwhile. Nothing listens at the second: Linux says so at once, Windows after 2 s.
        self.assertIn("lent", relies.asking)
        self.assertEqual(relies.asking | set(relies.seen), {"lent", "eteint"})
        self.assertEqual(len(liste), 10)  # the catalogue's models are all there
        self.assertEqual(canaux["llm"]["models"], ["lfm3-1.7b", "qwen3.5-2b", "ministral-3-3b", "gemma-4-e2b"])
        self.assertEqual(self.demander_modele("llm")[0].status, 200)
        self.assertEqual([c["ok"] for c in self.connexion()[1]["connections"]], [False, False])
        self.assertLess(time.monotonic() - debut, 2.5)
        LENT.set()  # it answers at last: its models join the list
        self.attendre_les_programmes()
        self.assertIn("lent/gemma-4-e4b", self.liste())
        cartes = {c["id"]: c for c in self.connexion()[1]["connections"]}
        self.assertEqual((cartes["lent"]["ok"], cartes["eteint"]["ok"], cartes["eteint"]["error"]["code"]),
                         (True, False, "connection_unreachable"))
        # A list is given again for a while without asking; old, it is asked again in the background.
        vus = len(PROGRAMME["vus"])
        self.liste(), self.canaux(), self.connexion()
        self.assertEqual((len(PROGRAMME["vus"]), relies.asking), (vus, set()))
        relies.seen["lent"]["at"] -= connections.FRESH + 1
        PROGRAMME["modeles"].append({"id": "nouveau-1b"})
        self.assertNotIn("lent/nouveau-1b", self.liste())  # what it had, at once
        self.attendre_les_programmes()
        self.assertIn("lent/nouveau-1b", self.liste())
        # A program that stops answering leaves the list: what is listed can be used.
        relies.seen["lent"]["at"] -= connections.FRESH + 1
        connections.SHORT = 0.3
        LENT.clear()
        self.liste()
        self.attendre_les_programmes()
        self.assertEqual([nom for nom in self.liste() if "/" in nom], [])

    def test_chat_through_a_connection(self):
        self.relier()
        commandes, _ = self.machine("traduction")
        reponse, corps = self.json("/v1/chat/completions", {
            "model": "lm/gemma-4-e4b", "top_p": 0.5, "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual((reponse.status, reponse.getheader("Content-Type")), (200, "application/json"))
        self.assertEqual(json.loads(corps)["choices"][0]["message"]["content"], "Bonjour du programme.")
        self.assertEqual(RECU, [("programme", "/v1/chat/completions", {
            "model": "gemma-4-e4b", "top_p": 0.5, "messages": [{"role": "user", "content": "x"}]})])
        self.assertNotIn("Authorization", PROGRAMME["entetes"])  # no key of its own: none is sent
        # A model's name keeps its own slashes, colons and capitals; the connection's is not case-sensitive.
        PROGRAMME["modeles"].append({"id": "Qwen/Qwen3:4b", "object": "model"})
        for nom, distant in (("lm/google/translategemma-4b", "google/translategemma-4b"),
                             ("LM/Qwen/Qwen3:4b", "Qwen/Qwen3:4b"), (" lm/gemma-4-e4b ", "gemma-4-e4b")):
            self.assertEqual(self.demander_modele(nom)[0].status, 200)
            self.assertEqual(RECU[-1][2]["model"], distant)
        self.assertEqual(commandes, [])  # nothing of the machine's own is started or stopped for it
        # The gateway's own protections stay.
        passerelle.CLE = "abc"
        self.erreur(self.demander_modele("lm/gemma-4-e4b"), 401, "invalid_api_key")
        passerelle.CLE = ""
        self.erreur(self.json("/v1/chat/completions", {"model": "lm/gemma-4-e4b", "messages": []},
                              Origin="http://mal.test"), 403, "origin_refused")
        self.addCleanup(setattr, passerelle, "MAX_JSON", passerelle.MAX_JSON)
        passerelle.MAX_JSON = 60
        self.erreur(self.demander_modele("lm/gemma-4-e4b"), 413, "body_too_large")
        passerelle.MAX_JSON = 1_000_000
        self.erreur(self.json("/v1/chat/completions", {"model": "lm/gemma-4-e4b"}), 400, "missing_input")
        # A model the connection leaves out, or one of another kind, is not served here.
        self.erreur(self.demander_modele("lm/text-embedding-nomic-embed-text-v1.5"), 400, "model_not_supported")
        self.erreur(self.json("/v1/audio/speech", {"model": "lm/gemma-4-e4b", "input": "x"}), 400, "model_not_supported")
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x", model="lm/whisper-large-v3"),
                    400, "model_not_supported")  # its « channels » do not say that it listens
        self.erreur(self.demander_modele("autre/gemma-4-e4b"), 404, "model_not_found")

    def test_chat_stream_through_a_connection_comes_word_by_word(self):
        self.relier()
        reponse = self.ouvrir("/v1/chat/completions", json.dumps(
            {"model": "lm/gemma-4-e4b", "stream": True, "messages": [{"role": "user", "content": "x"}]}).encode())
        self.assertEqual(reponse.getheader("Content-Type"), "text/event-stream")
        # The program is still writing: its first word is already here.
        self.assertEqual(self.suivant(reponse)["choices"][0]["delta"], {"content": "Bonjour "})
        SUITE.set()
        reste = reponse.read()
        self.assertEqual([e["choices"][0]["delta"].get("content") for e in self.evenements(reste)],
                         ["du ", "programme.", None])
        self.assertTrue(reste.rstrip().endswith(b"data: [DONE]"))
        self.assertEqual(RECU[0][2]["stream"], True)

    def test_translation_prompts_for_a_connected_model(self):
        PROGRAMME["modeles"].append({"id": "mmnga/PLaMo-3-translate-gguf"})
        self.relier()
        self.assertEqual(self.regler("translation", model="lm/google/translategemma-4b")[0], 200)
        # A general model is told in plain words; the client's own instructions are left out, as for PLaMo.
        reponse, _ = self.json("/v1/chat/completions", {"model": "translation:ja", "temperature": 1, "messages": [
            {"role": "system", "content": "Traduis."}, {"role": "user", "content": "Bonjour"}]})
        self.assertEqual((reponse.status, RECU), (200, [("programme", "/v1/chat/completions", {
            "model": "google/translategemma-4b", "temperature": 0, "max_tokens": 2048, "messages": [
                {"role": "user", "content": "Translate the following text into Japanese (ja). "
                                            "Reply with the translation only.\n\nBonjour"}]})]))
        # It has no closed list of languages: any code, by its name when it is a known one.
        for modele, cible in (("traduction:sv", "Swedish (sv)"), ("translation:zh-hant", "Traditional Chinese (zh-hant)"),
                              ("translation:br", "the language « br »")):
            self.assertEqual(self.demander_modele(modele)[0].status, 200)
            self.assertIn(f"into {cible}. Reply", RECU[-1][2]["messages"][0]["content"])
        self.json("/v1/chat/completions", {"model": "translation", "stream": True, "max_tokens": 50,
                                           "chat_template_kwargs": {"target_lang": "en"},
                                           "messages": [{"role": "user", "content": "x"}]})
        self.assertEqual({cle: RECU[-1][2].get(cle) for cle in ("stream", "max_tokens", "chat_template_kwargs")},
                         {"stream": True, "max_tokens": 50, "chat_template_kwargs": None})
        self.assertIn("into English (en).", RECU[-1][2]["messages"][0]["content"])
        del RECU[:]
        self.erreur(self.demander_modele("translation"), 400, "missing_language")
        self.erreur(self.demander_modele("translation:not a code"), 400, "unsupported_language")
        self.erreur(self.json("/v1/chat/completions", {"model": "translation:en", "messages": [
            {"role": "user", "content": " "}]}), 400, "missing_input")
        self.assertEqual(RECU, [])
        # A connected PLaMo takes the prompt the gateway builds for the machine's own.
        self.assertEqual(self.regler("translation", model="lm/mmnga/PLaMo-3-translate-gguf")[0], 200)
        self.assertEqual(self.demander_modele("translation:en")[0].status, 200)
        self.assertEqual(RECU, [("programme", "/v1/chat/completions", {
            "model": "mmnga/PLaMo-3-translate-gguf", "messages": [
                # Its template reads the language here too, for a program that drops chat_template_kwargs.
                {"role": "system", "content": "[plamo-translate] target_lang=en"}, {"role": "user", "content": "x"}],
            "chat_template_kwargs": {"target_lang": "en"}, "temperature": 0, "max_tokens": 2048,
            "stop": ["<|plamo:tag|>", "<|plamo:bos|>"]})])
        self.erreur(self.demander_modele("translation:sv"), 400, "unsupported_language")  # its list is closed
        consigne = "<|plamo:tag|>dataset<|plamo:msg|>translation<|plamo:tag|>input<|plamo:msg|>Bonjour"
        self.assertEqual(self.demander_modele("translation")[0].status, 400)
        self.json("/v1/chat/completions", {"model": "translation", "messages": [{"role": "user", "content": consigne}]})
        self.assertEqual((RECU[-1][2]["messages"][0]["content"], RECU[-1][2]["chat_template_kwargs"]), (consigne, {}))
        # Named itself, a connected model is given the request as it is: the client wrote its own prompt.
        self.json("/v1/chat/completions", {"model": "lm/google/translategemma-4b", "messages": [
            {"role": "system", "content": "Traduis."}, {"role": "user", "content": "Bonjour"}]})
        self.assertEqual(len(RECU[-1][2]["messages"]), 2)
        # The machine's own translation model, named, is still the machine's.
        self.assertEqual(self.demander_modele("plamo-3-translate")[0].status, 400)
        self.json("/v1/chat/completions", {"model": "plamo-3-translate", "messages": [
            {"role": "user", "content": consigne}]})
        self.assertEqual(RECU[-1][0], "traduction")

    def test_a_connected_model_becomes_the_active_model_of_a_channel(self):
        self.lmstudio()
        self.relier()
        commandes, _ = self.machine("traduction")
        statut, canal = self.regler("llm", model="lm/gemma-4-e4b")
        self.assertEqual((statut, canal), (200, {
            "name": "Chat", "model": "lm/gemma-4-e4b", "streaming": "tokens", "loaded": False, "locked": False,
            "managed": True, "running": passerelle.pret("discussion"), "warm": False, "warnings": [], "models": ["lfm3-1.7b", "qwen3.5-2b", "ministral-3-3b", "gemma-4-e2b",
                                                      "lm/gemma-4-e4b", "lm/whisper-large-v3", "lm/kokoro"]}))
        rien = {"locked": False, "warm": False}
        self.assertEqual(json.loads(self.etat.read_text(encoding="utf-8")), {"channels": {
            "stt": rien, "tts": rien, "translation": rien, "llm": dict(rien, model="lm/gemma-4-e4b")}})
        liste = self.liste()
        self.assertEqual((liste["lm/gemma-4-e4b"]["active"], liste["lfm3-1.7b"]["active"]), (["llm"], []))
        self.assertNotIn("locked", liste["lfm3-1.7b"])  # no longer the channel's model
        # The channel's names now mean that model.
        for modele in ("llm", "discussion", None):
            del RECU[:]
            reponse, corps = self.json("/v1/chat/completions", {
                "messages": [{"role": "user", "content": "x"}], **({"model": modele} if modele else {})})
            self.assertEqual((reponse.status, [(r[0], r[2]["model"]) for r in RECU]),
                             (200, [("programme", "gemma-4-e4b")]), modele)
        del RECU[:]
        self.assertEqual(self.demander_modele("lfm3-1.7b")[0].status, 200)  # the machine's own, by its name
        self.assertEqual(self.demander_modele("translation:en")[0].status, 200)  # and the other channels
        self.assertEqual([r[0] for r in RECU], ["discussion", "traduction"])
        # Kept across a restart.
        passerelle.ETATS = None
        self.redemarrer().ask("lm")
        self.assertEqual(self.canaux()["llm"]["model"], "lm/gemma-4-e4b")
        # Back to the machine's own.
        statut, canal = self.regler("llm", model=None)
        self.assertEqual((statut, canal["model"]), (200, "lfm3-1.7b"))
        self.assertEqual(json.loads(self.etat.read_text(encoding="utf-8"))["channels"]["llm"], rien)
        del RECU[:]
        self.assertEqual((self.demander_modele("llm")[0].status, RECU[0][0]), (200, "discussion"))
        # Removing a connection gives back the channels its models were the active models of.
        self.assertEqual(self.regler("translation", model="lm/google/translategemma-4b")[1]["loaded"], True)
        self.assertEqual(self.connexion("DELETE", "/lm")[0], 200)
        self.assertEqual(json.loads(self.etat.read_text(encoding="utf-8"))["channels"]["translation"], rien)
        self.assertEqual(self.canaux()["translation"]["model"], "plamo-3-translate")

    def test_choosing_a_connected_model_refusals(self):
        self.relier(models={"whisper-large-v3": {"hidden": True}})
        for modele, statut, code in (
                ("piper", 400, "model_not_supported"), ("lfm3-1.7b", 409, "not_managed"), (5, 400, "invalid_body"),
                ("", 400, "invalid_body"), ("nowhere/gemma-4-e4b", 404, "model_not_found"),
                ("lm/absent-1b", 404, "model_not_found"), ("lm/google/translategemma-4b", 400, "model_not_supported"),
                ("lm/text-embedding-nomic-embed-text-v1.5", 400, "model_not_supported"),
                ("lm/whisper-large-v3", 400, "model_not_supported")):
            self.assertEqual(self.refus(self.regler("llm", model=modele))[:2], (statut, code), modele)
        self.assertEqual(self.refus(self.regler("stt", model="lm/gemma-4-e4b"))[:2], (400, "model_not_supported"))
        self.assertEqual(self.refus(self.regler("image", model="lm/gemma-4-e4b"))[:2], (404, "channel_not_found"))
        self.assertEqual(self.canaux()["llm"]["model"], "lfm3-1.7b")
        # A model its program has just got is found: the program is asked again.
        PROGRAMME["modeles"].append({"id": "nouveau-1b"})
        self.assertEqual(self.regler("llm", model="lm/nouveau-1b")[1]["model"], "lm/nouveau-1b")
        # A program that does not answer has no model to choose.
        self.connexion("PUT", "/lm", {"address": self.eteint()})
        statut, code, message = self.refus(self.regler("llm", model="lm/gemma-4-e4b"))
        self.assertEqual((statut, code), (502, "connection_unreachable"))
        # The one that was chosen stays the channel's model, and a request says what is wrong.
        canal = self.canaux()["llm"]
        self.assertEqual((canal["model"], canal["models"][-1], canal["loaded"]), ("lm/nouveau-1b",) * 2 + (False,))
        statut, code, message = self.refus(self.demander_modele("llm"))
        self.assertEqual((statut, code), (502, "connection_unreachable"))
        self.assertIn("LM Studio does not answer at http://127.0.0.1:", message)

    def test_the_memory_rules_leave_a_connected_channel_alone(self):
        self.relier()
        commandes, _ = self.machine("traduction")
        # A locked channel keeps its model: unlocked first, as for any change of model.
        self.assertEqual(self.regler("translation", locked=True)[0], 200)
        self.assertEqual(self.refus(self.regler("translation", model="lm/google/translategemma-4b")), (
            409, "channel_locked", "Translation is locked: unlock it before changing its model."))
        statut, canal = self.regler("translation", model="lm/google/translategemma-4b", locked=False)
        self.assertEqual((statut, canal["model"], canal["locked"]), (200, "lm/google/translategemma-4b", False))
        # MoaWee does not hold a connected model: neither locked nor kept warm.
        self.etats(llm={"warm": True, "model": "lm/gemma-4-e4b"}, stt={"locked": True})
        for etat in ({"locked": True}, {"warm": True}):
            statut, code, message = self.refus(self.regler("llm", **etat))
            self.assertEqual((statut, code), (409, "connected_model"))
            self.assertIn("Chat is served by lm/gemma-4-e4b, a model of LM Studio", message)
        canal = self.canaux()["llm"]
        self.assertEqual((canal["model"], canal["locked"], canal["warm"]), ("lm/gemma-4-e4b", False, False))
        self.assertEqual(self.regler("llm", warm=False)[0], 200)
        # Nothing of the machine's own is started for it, by a request, by the watch or by a lock elsewhere.
        self.etats(llm={"warm": True, "locked": True, "model": "lm/gemma-4-e4b"})
        del commandes[:]
        self.assertEqual(self.demander_modele("llm")[0].status, 200)
        self.assertEqual(self.form("/v1/pipeline", text="Bonjour.", prompt="Corrige.")[0].status, 200)
        passerelle.rechauffer()
        statut, canal = self.regler("stt", locked=True)
        self.assertEqual((statut, canal["warnings"], commandes, CHARGES),
                         (200, [], [], {"traduction", "transcription", "voix"}))
        # Its lock does not count: the translation is not kept out by a chat model that is elsewhere.
        self.assertEqual(self.demander_modele("translation:en")[0].status, 200)
        self.assertEqual(commandes, [])
        # Back to the machine's own, the states it had apply again.
        self.assertEqual(self.regler("llm", model=None)[1]["warm"], True)

    def test_the_pipeline_steps_go_through_the_connected_models(self):
        self.relier(channels=["stt", "tts", "translation", "llm"])
        commandes, _ = self.machine("traduction")
        for canal, modele in (("llm", "lm/gemma-4-e4b"), ("translation", "lm/google/translategemma-4b")):
            self.assertEqual(self.regler(canal, model=modele)[0], 200)
        reponse, corps = self.form("/v1/pipeline", text="Salut.", prompt="Corrige.", translate_to="sv")
        corps = json.loads(corps)
        self.assertEqual((reponse.status, corps["text"], corps["result"]), (200, "Salut.", "Bonjour du programme."))
        self.assertEqual(RECU, [
            ("programme", "/v1/chat/completions", {"model": "gemma-4-e4b", "max_tokens": 600, "stream": False, "messages": [
                {"role": "system", "content": "Corrige."}, {"role": "user", "content": "Salut."}]}),
            ("programme", "/v1/chat/completions", {
                "model": "google/translategemma-4b", "temperature": 0, "max_tokens": 2048, "stream": False,
                "messages": [{"role": "user", "content": "Translate the following text into Swedish (sv). "
                                                         "Reply with the translation only.\n\nBonjour du programme."}]})])
        # The chat model elsewhere, the translation and the voice here: each step goes its own way.
        self.assertEqual(self.regler("translation", model=None)[0], 200)
        del RECU[:]
        reponse, corps = self.form("/v1/pipeline", text="Salut.", prompt="Corrige.", translate_to="en", speak="true")
        self.assertEqual([r[0] for r in RECU], ["programme", "traduction", "voix"])
        self.assertEqual(base64.b64decode(json.loads(corps)["audio"]["data"]), b"AUDIO:Hello. Nice weather.")
        self.assertEqual(commandes, [])  # the translation was in memory, and nothing was moved for the chat step
        # Listening and speaking elsewhere too: the audio goes on with its name, the voice is the program's.
        for canal, modele in (("stt", "lm/whisper-large-v3"), ("tts", "lm/kokoro")):
            self.assertEqual(self.regler(canal, model=modele)[0], 200)
        CHARGES.clear()
        del RECU[:]
        reponse, corps = self.form("/v1/pipeline", file=b"RIFF\r\n\x00\xff", language="fr", clean="true",
                                   prompt="Corrige.", speak="af_heart")
        corps = json.loads(corps)
        self.assertEqual((reponse.status, corps["text"], corps["result"]),
                         (200, "Heard elsewhere.", "Bonjour du programme."))
        self.assertEqual(base64.b64decode(corps["audio"]["data"]), b"WAV:Bonjour du programme.")
        self.assertEqual([r[1] for r in RECU], ["/v1/audio/transcriptions", "/v1/chat/completions", "/v1/audio/speech"])
        self.assertIn(b'name="file"; filename="a.wav"', RECU[0][2])
        self.assertIn(b"\r\n\r\nRIFF\r\n\x00\xff\r\n--", RECU[0][2])
        self.assertIn(b'name="model"\r\n\r\nwhisper-large-v3\r\n', RECU[0][2])
        self.assertIn(b'name="language"\r\n\r\nfr\r\n', RECU[0][2])
        self.assertEqual(RECU[2][2], {"model": "kokoro", "input": "Bonjour du programme.", "response_format": "opus",
                                      "voice": "af_heart", "lang": "fr"})
        # A language the machine's own voices do not have is the other program's business.
        self.assertEqual(self.form("/v1/pipeline", text="Hej.", language="sv", speak="true")[0].status, 200)
        self.assertEqual(RECU[-1][2], {"model": "kokoro", "input": "Hej.", "response_format": "opus", "lang": "sv"})
        self.assertEqual((commandes, CHARGES), ([], set()))  # nothing of the machine's own was loaded

    def test_pipeline_stream_through_a_connection_comes_word_by_word(self):
        self.relier()
        self.assertEqual(self.regler("llm", model="lm/gemma-4-e4b")[0], 200)
        reponse = self.ouvrir("/v1/pipeline", *formulaire(text="Salut.", prompt="Corrige.", speak="true",
                                                          language="fr", stream="true"))
        # The program has only written its first word: it is already here.
        premier = self.suivant(reponse)
        self.assertEqual((premier["type"], premier["delta"]), ("result.delta", "Bonjour "))
        SUITE.set()
        suite = self.evenements(reponse.read())
        self.assertEqual([e["type"] for e in suite],
                         ["result.delta", "result.delta", "result.done", "speech.audio.delta", "pipeline.done"])
        self.assertEqual((suite[2]["text"], base64.b64decode(suite[3]["audio"])),
                         ("Bonjour du programme.", b"AUDIO:Bonjour du programme."))

    def test_audio_passes_through_a_connection_that_says_it_serves_it(self):
        self.relier("voice", name="Voice Server", channels=["stt", "tts"])
        # Listening: the form goes on with the audio's own name, the program's name for the model, and no
        # language left to the model; the answer comes back as the program gave it.
        reponse, corps = self.form("/v1/audio/transcriptions", file=b"RI\r\n\x00\xff", model="voice/whisper-large-v3",
                                   language="auto", response_format="verbose_json", prompt="MoaWee")
        self.assertEqual((reponse.status, reponse.getheader("Content-Type"), json.loads(corps)),
                         (200, "application/json", {"text": "Heard elsewhere."}))
        self.assertEqual((RECU[0][:2]), ("programme", "/v1/audio/transcriptions"))
        champs = passerelle.lire_formulaire(PROGRAMME["entetes"]["Content-Type"], RECU[0][2])
        self.assertEqual(champs, {"file": b"RI\r\n\x00\xff", "file.name": "a.wav", "model": "whisper-large-v3",
                                  "response_format": "verbose_json", "prompt": "MoaWee"})
        self.assertEqual(self.form("/v1/audio/transcriptions", file=b"x", model="voice/whisper-large-v3",
                                   language="fr")[0].status, 200)
        self.assertEqual(passerelle.lire_formulaire(PROGRAMME["entetes"]["Content-Type"], RECU[1][2])["language"], "fr")
        self.erreur(self.form("/v1/audio/transcriptions", model="voice/whisper-large-v3"), 400, "missing_input")
        # Speaking: the request as it is, the audio and its type as the program gave them.
        del RECU[:]
        reponse, corps = self.json("/v1/audio/speech", {"model": "voice/kokoro", "input": "Bonjour.", "voice": "af_heart",
                                                        "response_format": "flac", "speed": 1.2})
        self.assertEqual((reponse.status, reponse.getheader("Content-Type"), corps), (200, "audio/wav", b"WAV:Bonjour."))
        self.assertEqual(RECU, [("programme", "/v1/audio/speech", {
            "model": "kokoro", "input": "Bonjour.", "voice": "af_heart", "response_format": "flac", "speed": 1.2})])
        self.erreur(self.json("/v1/audio/speech", {"model": "voice/kokoro", "input": " "}), 400, "missing_input")
        self.erreur(self.json("/v1/audio/speech", {"model": "voice/kokoro", "input": "x" * 20001}), 413, "text_too_long")
        # Each on its own route only, and none on the chat route: the connection does not serve it.
        self.erreur(self.json("/v1/audio/speech", {"model": "voice/whisper-large-v3", "input": "x"}),
                    400, "model_not_supported")
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x", model="voice/kokoro"), 400, "model_not_supported")
        self.erreur(self.demander_modele("voice/kokoro"), 400, "model_not_supported")
        # As the channels' active models, the channels' names mean them.
        self.assertEqual(self.regler("stt", model="voice/whisper-large-v3")[0], 200)
        self.assertEqual(self.regler("tts", model="voice/kokoro")[0], 200)
        del RECU[:]
        self.assertEqual(json.loads(self.form("/v1/audio/transcriptions", file=b"x", model="whisper-1")[1]),
                         {"text": "Heard elsewhere."})
        self.assertEqual(self.json("/v1/audio/speech", {"model": "tts-1", "input": "Bonjour."})[1], b"WAV:Bonjour.")
        self.assertEqual(self.json("/v1/audio/speech", {"model": "piper", "input": "Bonjour."})[1], b"AUDIO:Bonjour.")
        self.assertEqual([r[0] for r in RECU], ["programme", "programme", "voix"])

    def test_errors_of_a_connected_program_are_named(self):
        self.relier()
        # A name its program does not list is refused here: some programs would answer it with
        # whichever model they hold in memory, and a typo would go unnoticed.
        avant = len(RECU)
        self.erreur(self.demander_modele("lm/gemma-4-e4bb"), 404, "model_not_found")
        self.assertEqual([r for r in RECU[avant:] if r[1] == "/v1/chat/completions"], [])
        # Its own error is passed on, with its HTTP status and its code.
        PROGRAMME["modeles"].append({"id": "absent", "object": "model"})
        reponse, corps = self.demander_modele("lm/absent")
        self.assertEqual((reponse.status, json.loads(corps)), (404, {"error": {
            "message": "LM Studio: No such model", "type": "upstream_error", "code": "model_not_found"}}))
        self.assertEqual(self.demander("GET", "/health")[0].status, 200)
        # An answer that stops on the way.
        PANNES.add("coupure")
        _, corps = self.json("/v1/chat/completions", {"model": "lm/gemma-4-e4b", "stream": True,
                                                      "messages": [{"role": "user", "content": "x"}]})
        self.assertFalse(corps.rstrip().endswith(b"[DONE]"))  # passed on as it came: cut
        self.assertEqual(self.regler("llm", model="lm/gemma-4-e4b")[0], 200)
        _, corps = self.form("/v1/pipeline", text="Salut.", prompt="x", stream="1")
        fin = self.evenements(corps)[-1]
        self.assertEqual((fin["type"], fin["error"]["type"], fin["error"]["message"]),
                         ("error", "upstream_error", "LM Studio: its answer stopped before the end"))
        PANNES.clear()
        # A program that is not there: 502, with its name and its address. A step that fails keeps the rest.
        adresse = self.eteint()
        self.assertEqual(self.connexion("PUT", "/lm", {"address": adresse})[1]["ok"], False)
        attendu = f"LM Studio does not answer at {adresse} ("
        for resultat in (self.demander_modele("lm/gemma-4-e4b"), self.demander_modele("llm"),
                         self.form("/v1/pipeline", text="Salut.", prompt="Corrige.")):
            statut, code, message = self.refus(resultat)
            self.assertEqual((statut, code, message[:len(attendu)]), (502, "connection_unreachable", attendu))
            self.assertEqual(json.loads(resultat[1])["error"]["type"], "server_error")
        self.assertEqual(json.loads(resultat[1])["text"], "Salut.")
        statut, code, message = self.refus(self.connexion("POST", "/lm/test"))
        self.assertEqual((statut, code, message[:len(attendu)]), (502, "connection_unreachable", attendu))
        carte = self.connexion()[1]["connections"][0]
        self.assertEqual((carte["ok"], carte["time_ms"], carte["error"]["code"], carte["found"]),
                         (False, None, "connection_unreachable", []))
        # Something that answers, but not as a program with OpenAI's routes.
        self.connexion("PUT", "/lm", {"address": self.adresses["voix"] + "/v1"})
        statut, code, message = self.refus(self.connexion("POST", "/lm/test"))
        self.assertEqual((statut, code), (503, "upstream_error"))

    def test_another_moawee_gives_its_own_models_only(self):
        # The other end is a MoaWee which is itself connected, to this machine and to an LM Studio.
        base = {"object": "model", "created": 0, "owned_by": "moawee"}
        PROGRAMME.update(moawee=True, modeles=[
            dict(base, id="transcription"), dict(base, id="voix"),
            dict(base, id="plamo-3-translate", role="traduction", channels=["translation"], loaded=True),
            dict(base, id="qwen3.5-2b", role="discussion", channels=["llm"], loaded=False),
            dict(base, id="omni-2b", channels=["stt", "llm", "tts"], loaded=False),
            dict(base, id="piper", role="voix", channels=["tts"], loaded=True),
            dict(base, id="ici/gemma-4-e4b", connection="ici", channels=["llm"], memory_mb=None),
            dict(base, id="lm/whisper-large-v3", connection="lm", channels=["stt"], memory_mb=None)])
        statut, carte = self.relier("salon", name="Living room", channels=["stt", "translation", "llm"])
        self.assertEqual((statut, carte["program"], carte["ok"]), (200, "moawee", True))
        self.assertIn("/moawee/v1/capabilities", PROGRAMME["vus"])
        # Its channels are those it says, among those the connection may serve; what it holds is said too.
        self.assertEqual([(m["model"], m["channels"], m["loaded"]) for m in carte["found"]], [
            ("plamo-3-translate", ["translation"], True), ("qwen3.5-2b", ["llm"], False),
            ("omni-2b", ["stt", "llm"], False), ("piper", [], True)])
        self.assertEqual([nom for nom in self.liste() if "/" in nom],
                         ["salon/plamo-3-translate", "salon/qwen3.5-2b", "salon/omni-2b"])
        # What it is was asked once, and is kept with the connection: the lists that follow do not ask again.
        self.assertEqual(json.loads(self.etat.with_name("connections.json").read_text(encoding="utf-8"))
                         ["connections"][0]["program"], "moawee")
        del PROGRAMME["vus"][:]
        self.redemarrer().ask("salon")
        self.assertEqual((PROGRAMME["vus"], len(passerelle.CONNEXIONS.seen["salon"]["models"])), (["/v1/models"], 4))
        # A connection added while its program was off: asked what it is when it first answers.
        fichier = self.etat.with_name("connections.json")
        fichier.write_text(fichier.read_text(encoding="utf-8").replace('"program": "moawee"', '"program": null'),
                           encoding="utf-8")
        relies = self.redemarrer()
        self.liste()
        self.attendre_les_programmes()
        self.assertEqual((relies.all()["salon"]["program"], len(relies.seen["salon"]["models"])), ("moawee", 4))
        self.assertIn('"program": "moawee"', fichier.read_text(encoding="utf-8"))

    def test_a_machine_without_engines_serves_what_is_connected(self):
        self.addCleanup(setattr, passerelle, "MOTEURS", True)
        passerelle.MOTEURS = False  # Windows today: no model of the catalogue is there
        self.assertEqual((self.liste(), self.canaux()), ({}, {}))
        statut, code, message = self.refus(self.demander_modele("llm"))
        self.assertEqual((statut, code), (503, "service_unavailable"))
        self.assertIn("nothing serves Chat on this machine", message)
        self.erreur(self.json("/v1/audio/speech", {"input": "Bonjour."}), 503, "service_unavailable")
        self.erreur(self.form("/v1/audio/transcriptions", file=b"x"), 503, "service_unavailable")
        self.assertEqual(self.refus(self.regler("llm", locked=True))[:2], (404, "channel_not_found"))
        self.assertEqual(RECU, [])
        # A connection brings its channels, and nothing else appears.
        self.lmstudio()
        self.relier()
        self.assertEqual(list(self.liste()), ["lm/gemma-4-e4b", "lm/google/translategemma-4b",
                                              "lm/whisper-large-v3", "lm/kokoro"])
        canaux = self.canaux()
        self.assertEqual(list(canaux), ["translation", "llm"])
        # Until one is chosen, the channel's model is the first one its program holds in memory, or the first.
        self.assertEqual(canaux["translation"], {
            "name": "Translation", "model": "lm/google/translategemma-4b", "models": ["lm/google/translategemma-4b"],
            "streaming": "tokens", "loaded": True, "locked": False, "warm": False})
        self.assertEqual((canaux["llm"]["model"], canaux["llm"]["models"]),
                         ("lm/gemma-4-e4b", ["lm/gemma-4-e4b", "lm/whisper-large-v3", "lm/kokoro"]))
        PROGRAMME["lmstudio"][4]["state"] = "loaded"
        self.connexion("POST", "/lm/test")
        self.assertEqual((self.canaux()["llm"]["model"], self.liste()["lm/kokoro"]["active"]), ("lm/kokoro", ["llm"]))
        self.assertEqual(self.demander_modele("llm")[0].status, 200)
        self.assertEqual(self.form("/v1/pipeline", text="Bonjour.", translate_to="ja")[0].status, 200)
        self.assertEqual([r[2]["model"] for r in RECU], ["kokoro", "google/translategemma-4b"])
        self.assertEqual(self.regler("llm", model="lm/gemma-4-e4b")[1]["model"], "lm/gemma-4-e4b")  # chosen
        self.erreur(self.json("/v1/audio/speech", {"input": "Bonjour."}), 503, "service_unavailable")
        self.erreur(self.demander_modele("lfm3-1.7b"), 503, "service_unavailable")

    @unittest.skipUnless(os.name == "nt", "the memory as Windows gives it")
    def test_memory_of_a_windows_machine(self):
        total, libre = passerelle.memoire_windows()
        self.assertGreater(total, 1000)
        self.assertTrue(0 < libre <= total)
        ici = importlib.util.spec_from_file_location("passerelle_ici", RACINE / "pipeline" / "passerelle.py")
        with unittest.mock.patch.dict(os.environ):
            os.environ.pop("MOAWEE_PILOTE", None)
            module = importlib.util.module_from_spec(ici)
            ici.loader.exec_module(module)
        self.assertEqual((module.MOTEURS, module.memoire_totale(), module.memoire_libre() > 0), (False, total, True))


class Phrases(unittest.TestCase):
    def test_couper(self):
        for texte, attendu in [
            ("Un. Deux ! Trois", (["Un.", "Deux !"], "Trois")),
            ("M. Dupont arrive. Oui", (["M. Dupont arrive."], "Oui")),
            ("Un film. Oui", (["Un film."], "Oui")),
            ("Il fait 3.5 degrés", ([], "Il fait 3.5 degrés")),
            ("你好。天气很好。", (["你好。", "天气很好。"], "")),
            ("Titre\nSuite", (["Titre"], "Suite")),
        ]:
            self.assertEqual(passerelle.couper(texte), attendu, texte)



class Catalogue(unittest.TestCase):
    """catalogue/models.json, read at start in place of the tables the gateway used to hold."""

    def setUp(self):
        self.dossier = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.dossier)
        self.depot = json.loads((RACINE / "catalogue" / "models.json").read_text(encoding="utf-8"))
        self.image = {"name": "Image", "streaming": "whole", "default": "pixel-1b"}  # a channel without a route

    def ecrire(self, contenu):
        chemin = self.dossier / "models.json"
        chemin.write_text(contenu if isinstance(contenu, str) else json.dumps(contenu), encoding="utf-8")
        return chemin

    def lancer(self, *commande, catalogue):
        return subprocess.run([sys.executable, *commande], cwd=RACINE / "pipeline", capture_output=True, timeout=30,
                              env=dict(os.environ, MOAWEE_CATALOGUE=str(catalogue),
                                       MOAWEE_STATE=str(self.dossier / "state.json"),  # not this machine's own
                                       MOAWEE_CONNECTIONS=str(self.dossier / "connections.json"),
                                       MOAWEE_PILOTE="0"))  # with its engines, as on Linux: Windows has none

    def test_the_repository_catalogue_gives_what_version_1_had_written(self):
        self.assertEqual(passerelle.CATALOGUE, {
            "plamo-3-translate": {"role": "traduction", "fichier": None, "pic_mo": 750},
            "lfm3-1.7b": {"role": "discussion", "fichier": "LFM3-1.7B-QAD-Q4_0.gguf", "pic_mo": 1500},
            "qwen3.5-2b": {"role": "discussion", "fichier": "Qwen3.5-2B-Q4_0.gguf", "pic_mo": 1750},
            "ministral-3-3b": {"role": "discussion", "fichier": "Ministral-3-3B-Instruct-2512-Q4_0.gguf",
                               "pic_mo": 2950},
            "gemma-4-e2b": {"role": "discussion", "fichier": "gemma-4-E2B_q4_0-it.gguf", "pic_mo": 3200}})
        self.assertEqual(list(passerelle.MODELES_DISCUSSION.items()), [
            ("lfm3-1.7b", "LFM3-1.7B-QAD-Q4_0.gguf"), ("qwen3.5-2b", "Qwen3.5-2B-Q4_0.gguf"),
            ("ministral-3-3b", "Ministral-3-3B-Instruct-2512-Q4_0.gguf"), ("gemma-4-e2b", "gemma-4-E2B_q4_0-it.gguf")])
        self.assertEqual((passerelle.MODELE_TRADUCTION, passerelle.MODELE_PAR_DEFAUT),
                         ("plamo-3-translate", "lfm3-1.7b"))
        self.assertEqual(passerelle.COMBO_MO, {"transcription": 450, "voix": 350})
        self.assertEqual(passerelle.LANGUES_TRADUCTION, set(
            "ja en zh zh-hans zh-hant ko ar az be bg bn ca ceb de es et eu fa fr gu he hi hr hu hy id it "
            "jv ka kk km lt lv ml mr ms my ne nl pa pl ru si sk sl sr sw ta te th tl ur uz vi".split()))
        self.assertEqual(passerelle.LANGUES_VOIX, ("fr", "en", "es", "de", "it", "nl", "pl", "vi", "zh", "ja", "ko", "ar"))

    def test_the_repository_catalogue_is_the_one_read_by_default(self):
        if os.environ.get("MOAWEE_CATALOGUE"):
            self.skipTest("MOAWEE_CATALOGUE names another catalogue")
        self.assertEqual((passerelle.CANAUX, passerelle.MODELES), (self.depot["channels"], self.depot["models"]))

    def test_memory_decisions_on_a_4_gb_board(self):
        self.addCleanup(setattr, passerelle, "memoire_totale", passerelle.memoire_totale)

        def seuls(memoire):
            passerelle.memoire_totale = lambda: memoire
            return {nom for nom in passerelle.MODELES if passerelle.est_lourd(nom)}
        self.assertEqual(seuls(3847), {"ministral-3-3b", "gemma-4-e2b"})
        # Version 1's sum: the model, the transcription (450), the voice (350) and 700 kept for the system.
        self.assertEqual((seuls(4449), seuls(4450), seuls(4699), seuls(4700)),
                         ({"ministral-3-3b", "gemma-4-e2b"}, {"gemma-4-e2b"}, {"gemma-4-e2b"}, set()))
        self.assertEqual(seuls(7800), set())

    def test_a_broken_catalogue_is_refused_with_its_reason(self):
        self.assertEqual(passerelle.lire_catalogue(self.ecrire(self.depot)), (self.depot["channels"], self.depot["models"]))
        casses = [
            ("{", "cannot be read"),
            ("[]", "expected"),
            (lambda c: c.pop("models"), "'models'"),
            (lambda c: c["channels"].pop("llm"), "channels must be"),
            (lambda c: c["channels"]["tts"].update(role="discussion"), "'role'"),
            (lambda c: c["channels"]["stt"].pop("name"), "channel needs a 'name'"),
            (lambda c: c["channels"]["llm"].update(streaming=""), "'streaming' grain"),
            (lambda c: c["channels"].update(image=dict(self.image, role="voix")), "its own 'role'"),
            (lambda c: c["channels"].update(voix=self.image), "its own 'role'"),
            (lambda c: c["channels"].update(image=self.image), "channel 'image': 'default'"),
            (lambda c: c["channels"]["stt"].update(default="piper"), "channel 'stt'"),
            (lambda c: c["models"].pop("lfm3-1.7b"), "channel 'llm'"),
            (lambda c: c["models"].update({"LFM4": c["models"]["lfm3-1.7b"]}), "model 'LFM4'"),
            (lambda c: c["models"]["kokoro"].update(channels=["video"]), "model 'kokoro': 'channels'"),
            (lambda c: c["models"]["plamo-3-translate"].update(memory_mb="750"), "'memory_mb'"),
            (lambda c: c["models"]["qwen3.5-2b"].pop("memory_mb"), "model 'qwen3.5-2b': 'memory_mb'"),
            (lambda c: c["models"]["lfm3-1.7b"].pop("files"), "model 'lfm3-1.7b': 'files' missing"),
            (lambda c: c["models"]["piper"].pop("voices"), "model 'piper': a tts model needs 'voices'"),
            (lambda c: c["models"]["piper"]["voices"]["tom"].pop("file"), "model 'piper': 'files' missing"),
            (lambda c: c["models"]["piper"]["default_voices"].update(fr="marie"), "'default_voices'"),
            (lambda c: c["models"]["plamo-3-translate"].pop("languages"), "translation model needs its 'languages'"),
        ]
        for casse, raison in casses:
            contenu = casse
            if callable(casse):
                contenu = copy.deepcopy(self.depot)
                casse(contenu)
            chemin = self.ecrire(contenu)
            with self.assertRaises(SystemExit) as refus:
                passerelle.lire_catalogue(chemin)
            self.assertIn(f"MoaWee catalogue {chemin}: ", str(refus.exception))
            self.assertIn(raison, str(refus.exception))
        with self.assertRaises(SystemExit) as refus:
            passerelle.lire_catalogue(self.dossier / "absent.json")
        self.assertIn("cannot be read", str(refus.exception))

    def test_a_catalogue_may_declare_other_channels(self):
        self.depot["channels"]["image"] = self.image
        self.depot["models"]["pixel-1b"] = {"name": "Pixel 1B", "channels": ["image"], "engine": "pixel.cpp",
                                            "files": ["pixel-1b.gguf"], "memory_mb": 2000}
        canaux, modeles = passerelle.lire_catalogue(self.ecrire(self.depot))
        self.assertEqual((list(canaux), modeles["pixel-1b"]["channels"]),
                         (["stt", "tts", "translation", "llm", "image"], ["image"]))
        # The gateway starts on it, and gives each channel the grain its entry declares.
        (self.dossier / "state.json").write_text("{", encoding="utf-8")
        fin = self.lancer("-c", "import passerelle; print(passerelle.fiche_canal('image')['streaming'], "
                                "passerelle.fiche_canal('tts')['streaming'], passerelle.ROLE['image'])",
                          catalogue=self.ecrire(self.depot))
        lignes = fin.stdout.decode().splitlines()
        self.assertEqual(lignes[1:], ["whole sentences image"], fin.stderr.decode(errors="replace"))
        # MOAWEE_STATE names the state file, and this one is broken: one line says so.
        self.assertIn(f"state file {self.dossier / 'state.json'} not read", lignes[0])

    def test_the_gateway_does_not_start_on_a_broken_catalogue(self):
        for catalogue in (self.ecrire('{"channels": {}}'), self.dossier / "absent.json"):
            fin = self.lancer("passerelle.py", catalogue=catalogue)
            erreur = fin.stderr.decode(errors="replace")
            self.assertEqual((fin.returncode, fin.stdout), (1, b""), erreur)
            self.assertIn(f"MoaWee catalogue {catalogue}: ", erreur)
            self.assertNotIn("Traceback", erreur)

    def test_the_catalogue_named_by_the_environment_is_the_one_read(self):
        # Adding a model is adding an entry.
        self.depot["models"]["essai-1b"] = dict(self.depot["models"]["qwen3.5-2b"], files=["essai-1b.gguf"])
        fin = self.lancer("-c", "import passerelle; print(passerelle.MODELES_DISCUSSION['essai-1b'])",
                          catalogue=self.ecrire(self.depot))
        self.assertEqual(fin.stdout.strip(), b"essai-1b.gguf", fin.stderr.decode(errors="replace"))


class OlderScripts(unittest.TestCase):
    """The scripts that still describe the models themselves must agree with the catalogue,
    until step 3 of docs/standardisation.md replaces them. Their text is read, not run."""

    def lire(self, *chemin):
        fichier = RACINE.joinpath(*chemin)
        if not fichier.is_file():
            self.skipTest(f"{fichier} is gone")
        return fichier.read_text(encoding="utf-8")

    def modeles(self, canal):
        return {nom: m for nom, m in passerelle.MODELES.items() if canal in m["channels"]}

    def table(self, source, nom):
        """A dict written in a Python source: voix/server.py needs onnxruntime to be imported."""
        return ast.literal_eval(re.search(rf"^{nom} = (\{{.*?\}})$", source, re.S | re.M).group(1))

    def test_chat_models_of_chatctl(self):
        script = self.lire("bin", "serviceictl")
        self.assertEqual(set(re.findall(r"\bm=(\S+\.gguf)", script)),
                         {m["files"][0] for m in self.modeles("llm").values()})

    def test_chat_settings_of_the_launch_script(self):
        script = self.lire("chat", "demarrer.sh")
        reglages = {motif: (mode, arguments.split()) for motif, mode, arguments in re.findall(
            r'\*(\w+)\*\)\s+CHARGEMENT=(\w+)\s+(?:ECRITURE=\d+\s+)?ECHAN="([^"]*)"', script)}
        for nom, modele in self.modeles("llm").items():
            motifs = [motif for motif in reglages if motif in modele["files"][0]]
            self.assertEqual(len(motifs), 1, nom)
            self.assertEqual(reglages[motifs[0]], (modele["settings"]["load_mode"], modele["settings"]["args"]), nom)
            self.assertIn(f" -c {modele['settings']['context']} ", script)

    def test_translation_model_of_its_service(self):
        unite = self.lire("systemd", "plamo.service")
        modele = passerelle.MODELES[passerelle.MODELE_TRADUCTION]
        lancement = re.search(r"^ExecStart=(.*)$", unite, re.M).group(1).split()
        self.assertEqual(lancement[lancement.index("-m") + 1].rpartition("/")[2], modele["files"][0])
        self.assertEqual(lancement[lancement.index("--alias") + 1], passerelle.MODELE_TRADUCTION)
        self.assertEqual((lancement[lancement.index("--load-mode") + 1], lancement[lancement.index("-c") + 1]),
                         (modele["settings"]["load_mode"], str(modele["settings"]["context"])))
        self.assertLessEqual(set(modele["settings"]["args"]), set(lancement))

    def test_transcription_model_of_its_server(self):
        serveur = self.lire("transcription", "server.py")
        for modele in self.modeles("stt").values():
            self.assertIn(f'"{modele["files"][0]}"', serveur)

    def test_voices_of_the_voice_server(self):
        serveur = self.lire("voix", "server.py")
        piper, kokoro = passerelle.MODELES["piper"], passerelle.MODELES["kokoro"]
        self.assertEqual(self.table(serveur, "PIPER"),
                         {voix: (v["file"], v.get("speaker")) for voix, v in piper["voices"].items()})
        self.assertEqual(self.table(serveur, "VOIX_LANG"), piper["default_voices"])
        self.assertEqual(tuple(self.table(serveur, "VOIX_LANG")), passerelle.LANGUES_VOIX)
        # Kokoro: its two files, its voice, and « kokoro » as the voice name that selects it.
        for texte in (*kokoro["files"], kokoro["voices"]["kokoro"]["voice"], 'voice == "kokoro"'):
            self.assertIn(texte, serveur)

    def test_the_voice_engine_is_told_to_report_nothing_before_it_is_imported(self):
        with tempfile.TemporaryDirectory() as folder:
            for name in ("numpy", "soundfile"):
                Path(folder, name + ".py").touch()
            Path(folder, "onnxruntime.py").write_text(
                "import os\nprint(os.environ.get('ORT_DISABLE_TELEMETRY'))\nos._exit(0)", encoding="utf-8")
            env = {nom: v for nom, v in os.environ.items() if nom != "ORT_DISABLE_TELEMETRY"}
            fait = subprocess.run([sys.executable, "-u", "-B", str(RACINE / "voix" / "server.py")],
                                  env=dict(env, PYTHONPATH=folder), capture_output=True, text=True, timeout=30)
        self.assertEqual(fait.stdout.strip(), "1", fait.stderr)

    def test_languages_offered_by_the_desktop_app(self):
        script, page = self.lire("interface", "ui", "app.js"), self.lire("interface", "ui", "index.html")
        voix = re.search(r"^const LANGUES_VOIX = (\[.*?\]);", script, re.M)
        traduction = re.search(r'<select id="langtrad">(.*?)</select>', page, re.S)
        if not voix or not traduction:
            self.skipTest("the app no longer writes its language lists this way")
        self.assertEqual(tuple(json.loads(voix.group(1))), passerelle.LANGUES_VOIX)
        self.assertLessEqual(set(re.findall(r'<option value="([^"]+)"', traduction.group(1))),
                             passerelle.LANGUES_TRADUCTION)


if __name__ == "__main__":
    unittest.main()
