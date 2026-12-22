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
import subprocess
import sys
import tempfile
import threading
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RACINE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE / "pipeline"))
import passerelle  # noqa: E402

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


class Passerelle(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.serveurs = {role: demarrer(faux_service(role)) for role in list(passerelle.SERVICES)}
        cls.adresses = {r: f"http://127.0.0.1:{s.server_address[1]}" for r, s in cls.serveurs.items()}
        cls.passerelle = demarrer(passerelle.Handler)
        cls.etat = Path(tempfile.mkdtemp()) / "moawee" / "state.json"  # never this machine's own states

    @classmethod
    def tearDownClass(cls):
        for serveur in [*cls.serveurs.values(), cls.passerelle]:
            serveur.shutdown()
            serveur.server_close()
        shutil.rmtree(cls.etat.parent.parent)

    def setUp(self):
        RECU.clear()
        PANNES.clear()
        passerelle.SERVICES.update(self.adresses)
        passerelle.CLE, passerelle.ORIGINES, passerelle.PILOTE = "", set(), False
        passerelle.FICHIER_ETAT = self.etat
        passerelle.ECHECS.clear()
        self.etats()  # nothing locked, nothing warm
        self.client = http.client.HTTPConnection("127.0.0.1", self.passerelle.server_address[1], timeout=10)
        self.addCleanup(self.client.close)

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
        lignes = [l[6:] for l in donnees.decode().split("\n\n") if l.startswith("data: ")]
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
        self.assertEqual(list(liste), ["transcription", "voix", "plamo-3-translate", "lfm3-1.7b", "qwen3.5-2b",
                                       "ministral-3-3b", "gemma-4-e2b", "cohere-transcribe-2.0-nano", "piper"])
        etat = {nom: (m["installed"], m["active"], m["loaded"]) for nom, m in liste.items() if "channels" in m}
        self.assertEqual(etat, {
            "plamo-3-translate": (False, ["translation"], False),  # listed all the same, as in version 1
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
                        models=["cohere-transcribe-2.0-nano"], streaming="whole"),
            "tts": dict(etat, name="Text to speech", model="piper", models=["piper", "kokoro"], streaming="sentences"),
            "translation": dict(etat, name="Translation", model="plamo-3-translate", models=["plamo-3-translate"],
                                streaming="tokens"),
            "llm": dict(etat, name="Chat", model="lfm3-1.7b", streaming="tokens",
                        models=["lfm3-1.7b", "qwen3.5-2b", "ministral-3-3b", "gemma-4-e2b"])}}))
        self.assertEqual(list(corps["channels"]["stt"]),
                         ["name", "model", "models", "streaming", "loaded", "locked", "warm"])  # as the spec writes it
        self.assertEqual(list(corps["channels"]), ["stt", "tts", "translation", "llm"])
        self.assertEqual(sorted(machine), ["arch", "cores", "memory_mb", "os", "tier"])
        self.assertEqual((machine["os"], machine["memory_mb"]), (platform.system().lower(), passerelle.memoire_totale()))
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
                                          "loaded": False, "locked": False, "warm": False}})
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
        def sans_temps(resultat):  # all of an answer but its timing
            reponse, corps = resultat
            corps = json.loads(corps)
            corps.pop("timing", None)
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
            self.assertEqual(len(lignes), 1, contenu)  # one line, not one for each request
            self.assertIn("nothing is locked or warm", lignes[0])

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
        for corps in ({}, {"model": "piper"}, {"locked": "yes"}, {"locked": True, "warm": 1}):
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
            # The two refusals of version 1, word for word.
            self.libre = 100
            self.assertEqual(self.refus(self.demander_modele("gemma-4-e2b")), (
                503, "insufficient_memory", "MoaWee n'a pas assez de mémoire pour charger gemma-4-e2b : il lui faut "
                                            "3500 Mo, il peut en libérer 1650. Choisis un modèle plus petit."))
            CHARGES.discard("voix")
            self.assertEqual(self.refus(self.json("/v1/audio/speech", {"input": "Bonjour."})), (
                503, "insufficient_memory", "MoaWee n'a pas assez de mémoire libre pour charger la voix : "
                                            "il lui faut 650 Mo, il en reste 100."))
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
                                       MOAWEE_STATE=str(self.dossier / "state.json")))  # not this machine's own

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
        fin = self.lancer("-c", "import passerelle; print(passerelle.fiche_canal('image')['streaming'], "
                                "passerelle.fiche_canal('tts')['streaming'], passerelle.ROLE['image'])",
                          catalogue=self.ecrire(self.depot))
        lignes = fin.stdout.decode().splitlines()
        self.assertEqual(lignes[1:], ["whole sentences image"], fin.stderr.decode(errors="replace"))
        # MOAWEE_STATE names the state file, and none is there: one line says so.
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
