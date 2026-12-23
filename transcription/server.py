#!/usr/bin/env python3
"""Service de transcription (Cohere Transcribe 2.0 Nano), modèle gardé en mémoire. N'écoute que la machine :
tout client passe par la passerelle (TRANSCRIBE_HOST=0.0.0.0 pour l'ouvrir au réseau, à éviter).

GET  /health                    -> {"status": "ok", "model": ...}
GET  /v1/models                 -> {"data": [{"id": ...}]} (format llama.cpp, pour Handy)
POST /v1/audio/transcriptions   -> {"text": ...}
     multipart/form-data (champs "file", "language", "clean"), ou corps audio brut avec ?language=fr.
     Formats : wav, ogg/opus, flac, mp3.
     "clean" (1/true) : nettoyage natif du modele (fillers, repetitions, faux demarrs).
"""
import ctypes
import io
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from email.parser import BytesParser
from email.policy import HTTP
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import numpy as np
import soundfile as sf
import soxr
import transcribe_cpp

MODEL = Path(os.environ.get("TRANSCRIBE_MODELS") or Path(__file__).resolve().parent / "models") / os.environ.get(
    "TRANSCRIBE_MODEL", "cohere-transcribe-2.0-nano-Q4_K_M.gguf")
LANGUAGE = os.environ.get("TRANSCRIBE_LANGUAGE", "fr")
HOTE = os.environ.get("TRANSCRIBE_HOST", "127.0.0.1")
PORT = int(os.environ.get("TRANSCRIBE_PORT", "8882"))
# Tous les cœurs : 17,9 s d'audio en 5,3 s avec 8 cœurs, 7,0 s avec 4 (Orange Pi, 21/12/2026).
# Avec PLaMo sur 2 cœurs, les deux en même temps restent corrects (8,6 s).
# Windows ne dit pas quels cœurs sont permis.
THREADS = int(os.environ.get("TRANSCRIBE_THREADS") or len(getattr(os, "sched_getaffinity", lambda _: range(os.cpu_count() or 1))(0)))
MAX_BODY = 30_000_000
SESSION = None
LOCK = threading.Lock()  # une seule transcription à la fois
# One thread for every resampling: the libsoxr of Termux (0.1.3) crashes when a second one uses it, and
# each request has its own.
RESAMPLER = ThreadPoolExecutor(1, "soxr")


def decode(data):
    audio, rate = sf.read(io.BytesIO(data), dtype="float32", always_2d=True)
    audio = audio.mean(axis=1)
    if rate != 16000:
        audio = RESAMPLER.submit(soxr.resample, audio, rate, 16000).result()
    return np.ascontiguousarray(audio, dtype=np.float32)


def rendre_la_memoire():
    """Le calcul d'un long audio prend plusieurs centaines de Mo, que la bibliothèque C garde ensuite pour
    elle : les rendre laisse la place aux autres modèles. glibc seulement (ni Windows, ni Android)."""
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (AttributeError, OSError, TypeError):
        pass


def transcribe(pcm, language, clean=False):
    with LOCK:
        try:
            return SESSION.run(pcm, language=language,
                               transcript_style="clean" if clean else "default").text.strip()
        finally:
            rendre_la_memoire()


class Handler(BaseHTTPRequestHandler):
    timeout = 60

    def reply(self, code, body):
        data = json.dumps(body, ensure_ascii=False).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"status": "ok", "model": MODEL.name})
        elif self.path == "/v1/models":
            modeles = sorted(p.name for p in MODEL.parent.glob("*.gguf"))
            self.reply(200, {"data": [{"id": nom, "object": "model", "owned_by": "transcription"}
                                      for nom in modeles]})
        else:
            self.reply(404, {"error": "unknown path"})

    def do_POST(self):
        url = urlsplit(self.path)
        if url.path != "/v1/audio/transcriptions":
            return self.reply(404, {"error": "unknown path"})
        if self.headers.get("Origin"):  # refuser les envois venant d'une page web
            return self.reply(403, {"error": "web pages may not call this"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                return self.reply(413, {"error": "empty or too large a body"})
            body = self.rfile.read(length)
            requete = parse_qs(url.query)
            language = requete.get("language", [LANGUAGE])[0]
            clean = requete.get("clean", ["0"])[0].lower() in ("1", "true", "oui")
            content_type = self.headers.get("Content-Type", "")
            if content_type.startswith("multipart/form-data"):
                message = BytesParser(policy=HTTP).parsebytes(
                    b"Content-Type: " + content_type.encode() + b"\r\n\r\n" + body)
                fields = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True)
                          for part in message.iter_parts()}
                body = fields["file"]
                if fields.get("language"):
                    language = fields["language"].decode().strip()
                if fields.get("clean"):
                    clean = fields["clean"].decode().strip().lower() in ("1", "true", "oui")
            pcm = decode(body)
        except (ValueError, KeyError, RuntimeError) as error:
            return self.reply(400, {"error": f"unreadable audio: {error}"})
        started = time.perf_counter()
        try:
            text = transcribe(pcm, language, clean)
        except Exception as error:  # le service doit survivre à un audio inattendu
            print(f"failed: {type(error).__name__}: {error}", flush=True)
            return self.reply(500, {"error": "the transcription failed"})
        print(f"{len(pcm) / 16000:.1f}s d'audio en {time.perf_counter() - started:.1f}s", flush=True)
        self.reply(200, {"text": text})

    def log_message(self, *args):  # ne pas journaliser les requêtes ni les textes
        pass


def pin():
    """MOAWEE_PIN: what this engine holds now, its model above all, never goes to swap (Linux). The gateway
    looks at the result: a refusal is only said here."""
    if not os.environ.get("MOAWEE_PIN"):
        return
    try:
        libc = ctypes.CDLL(None, use_errno=True)
        if libc.mlockall(1 | 4):  # MCL_CURRENT | MCL_ONFAULT: no memory is taken for what is not used yet
            raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
    except (AttributeError, OSError, TypeError) as error:
        print(f"memory not pinned: {error}", flush=True)


if __name__ == "__main__":
    started = time.perf_counter()
    model = transcribe_cpp.Model(str(MODEL), no_mmap=True)  # tout le modele en memoire
    SESSION = model.session(n_threads=THREADS)
    transcribe(np.zeros(16000 * 10, dtype=np.float32), LANGUAGE)  # échauffement sur 10 s : la 1re vraie demande sera aussi rapide
    pin()
    server = ThreadingHTTPServer((HOTE, PORT), Handler)
    print(f"ready in {time.perf_counter() - started:.1f}s: {MODEL.name}, {HOTE}:{PORT}", flush=True)
    server.serve_forever()
