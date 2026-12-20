#!/usr/bin/env python3
"""Pipeline unique pour Handy : transcription puis post-traitement / traduction, en un seul appel.

POST /v1/pipeline, multipart/form-data :
  file         audio (wav 16 kHz mono de préférence ; wav, ogg, flac, mp3 acceptés par 8882)
  language     langue dictée (ex. fr)
  clean        1/true : nettoyage natif du modèle de transcription (fillers, répétitions, faux départs)
  prompt       texte de post-traitement à appliquer (absent = pas de post-traitement)
  translate_to langue cible si traduction (ex. en) (absent = pas de traduction)
Réponse : {"text": transcription brute, "result": texte final, "timing": {...}}.
Le Pi enchaîne en local : 127.0.0.1:8882 (transcription), 8883 (post-traitement), 8881 (traduction).
"""
import json
import threading
import time
import urllib.request
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TRANS = "http://127.0.0.1:8882/v1/audio/transcriptions"
CHAT = "http://127.0.0.1:8883/v1/chat/completions"
PLAMO = "http://127.0.0.1:8881/v1/chat/completions"
PORT = 8884
TIMEOUT = 60  # même budget que Handy
LOCK = threading.Lock()  # une transcription à la fois : suffisant pour une dictée


def post_json(url, corps):
    req = urllib.request.Request(url, data=json.dumps(corps, ensure_ascii=False).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as reponse:
        return json.loads(reponse.read())


class Handler(BaseHTTPRequestHandler):
    timeout = TIMEOUT
    # HTTP/1.1 : garde la connexion TCP ouverte entre deux dictées (le client
    # Handy réutilise la connexion, sinon une poignée de main par requête).
    protocol_version = "HTTP/1.1"

    def reply(self, code, corps):
        donnees = json.dumps(corps, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(donnees)))
        self.end_headers()
        self.wfile.write(donnees)

    def do_POST(self):
        if self.path != "/v1/pipeline":
            return self.reply(404, {"error": "chemin inconnu"})
        if self.headers.get("Origin"):  # même garde que le service de transcription
            return self.reply(403, {"error": "origine refusee"})
        try:
            longueur = int(self.headers.get("Content-Length", "0"))
            if not 0 < longueur <= 30_000_000:
                return self.reply(413, {"error": "corps vide ou trop long"})
            corps = self.rfile.read(longueur)
            ctype = self.headers.get("Content-Type", "")
            if not ctype.startswith("multipart/form-data"):
                return self.reply(400, {"error": "attendu multipart/form-data"})
            message = BytesParser(policy=HTTP).parsebytes(
                b"Content-Type: " + ctype.encode() + b"\r\n\r\n" + corps)
            champs = {part.get_param("name", header="content-disposition"):
                      part.get_payload(decode=True) for part in message.iter_parts()}
            audio = champs.pop("file", None)  # binaire : à ne pas décoder
            langue = champs.pop("language", b"fr").decode().strip() or "fr"
            clean = champs.pop("clean", b"0").decode().strip().lower() in ("1", "true", "oui")
            prompt = champs.pop("prompt", b"").decode().strip()
            cible = champs.pop("translate_to", b"").decode().strip()
            if not audio:
                return self.reply(400, {"error": "champ file absent"})
        except (ValueError, KeyError) as erreur:
            return self.reply(400, {"error": f"requête illisible : {erreur}"})
        timings, debut = {}, time.perf_counter()
        try:
            with LOCK:
                url = f"{TRANS}?language={langue}" + ("&clean=1" if clean else "")
                req = urllib.request.Request(url, data=audio,
                                             headers={"Content-Type": "audio/wav"})
                with urllib.request.urlopen(req, timeout=TIMEOUT) as reponse:
                    texte = json.loads(reponse.read())["text"]
                timings["transcription"] = round(time.perf_counter() - debut, 2)
                resultat = texte
                if prompt and cible:
                    # Un seul passage LLM : nettoyage puis traduction, au lieu
                    # de 8883 puis 8881 (évite le second aller-retour, ~1 s).
                    etape = time.perf_counter()
                    resultat = post_json(CHAT, {"messages": [{"role": "system", "content": prompt + f"\nEnsuite, traduis en {cible}."},
                                                             {"role": "user", "content": texte}],
                                                 "max_tokens": 600})["choices"][0]["message"]["content"].strip()
                    timings["post_traitement"] = round(time.perf_counter() - etape, 2)
                elif prompt:
                    etape = time.perf_counter()
                    resultat = post_json(CHAT, {"messages": [{"role": "system", "content": prompt},
                                                             {"role": "user", "content": texte}],
                                                "max_tokens": 600})["choices"][0]["message"]["content"].strip()
                    timings["post_traitement"] = round(time.perf_counter() - etape, 2)
                elif cible:
                    etape = time.perf_counter()
                    resultat = post_json(PLAMO, {"messages": [{"role": "user", "content": resultat}],
                                                 "chat_template_kwargs": {"target_lang": cible},
                                                 "temperature": 0, "max_tokens": 512,
                                                 "stop": ["<|plamo:tag|>", "<|plamo:bos|>"]})["choices"][0]["message"]["content"].strip()
                    timings["traduction"] = round(time.perf_counter() - etape, 2)
        except Exception as erreur:  # un service éteint ou une réponse inattendue ne doit pas tuer le pipeline
            print(f"echec : {type(erreur).__name__}: {erreur}", flush=True)
            return self.reply(502, {"error": f"pipeline : {erreur}"})
        timings["total"] = round(time.perf_counter() - debut, 2)
        self.reply(200, {"text": texte, "result": resultat, "timing": timings})

    def log_message(self, *args):  # ne pas journaliser les textes
        pass


if __name__ == "__main__":
    print(f"pipeline pret sur 0.0.0.0:{PORT}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()