"""Tests de la passerelle avec de faux services : python -m unittest discover tests"""
import base64
import http.client
import json
import shutil
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "pipeline"))
import passerelle  # noqa: E402

RECU = []        # (rôle, chemin, corps) de chaque demande arrivée aux faux services
PANNES = set()   # rôles qui doivent échouer
CHARGES = set()  # modèles de texte « en mémoire » quand la passerelle pilote la machine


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

    @classmethod
    def tearDownClass(cls):
        for serveur in [*cls.serveurs.values(), cls.passerelle]:
            serveur.shutdown()
            serveur.server_close()

    def setUp(self):
        RECU.clear()
        PANNES.clear()
        passerelle.SERVICES.update(self.adresses)
        passerelle.CLE, passerelle.ORIGINES, passerelle.PILOTE = "", set(), False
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
                                "ministral-3-3b", "gemma-4-e2b"])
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

        dossier = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, dossier)
        (dossier / "models").mkdir()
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


if __name__ == "__main__":
    unittest.main()
