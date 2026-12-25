#!/usr/bin/env python3
"""Service de voix (Piper ou Kokoro), modèle gardé en mémoire. N'écoute que la machine : tout client passe par la passerelle
(VOIX_HOST=0.0.0.0 pour l'ouvrir au réseau, à éviter).

Voix choisie par la variable VOIX (jessica, pierre, siwis, tom) ou par langue via le
champ `lang`/`voice` (VOIX_LANG : en, es, de, it, nl, pl, vi, zh, ja, ko, ar), ou kokoro.

GET  /health            -> {"status": "ok", "voix": ...}
POST /v1/audio/speech   -> audio. Corps JSON : {"input": "texte", "response_format": "wav"|"mp3"|"ogg"|"opus",
                           "speed": 1.0}.
POST /v1/speak/stream   -> flux : phrases découpées côté serveur, une par chunk Ogg/Opus,
                           chaque chunk préfixé par son taille en 4 octets (grandes premières),
                           fin marquée par la fermeture du flux. Corps : JSON {"text": ...} ou texte brut.
"""
import ctypes
import io
import json
import os
import re
import struct
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# onnxruntime tells Microsoft about the machine each time it starts: its system, its memory, the path of the
# program. It reads this as it is imported; its disable_telemetry_events() did not stop it (1.32.0, 2026-12-25).
os.environ["ORT_DISABLE_TELEMETRY"] = "1"

import numpy as np  # noqa: E402
import onnxruntime as ort  # noqa: E402
import soundfile as sf  # noqa: E402

HOME = Path(os.environ.get("MOAWEE_HOME") or Path.home())
VOIX = os.environ.get("VOIX", "jessica")
# nom de fichier du modèle Piper (sans .onnx) et id du locuteur si le modèle en porte plusieurs
PIPER = {"jessica": ("fr_FR-upmc-medium", 0), "pierre": ("fr_FR-upmc-medium", 1),
         "siwis": ("fr_FR-siwis-medium", None), "tom": ("fr_FR-tom-medium", None),
         "en-us": ("en_US-lessac-medium", None), "es-es": ("es_ES-carlfm-x_low", None),
         "de-de": ("de_DE-thorsten-medium", None), "it-it": ("it_IT-riccardo-x_low", None),
         "nl-be": ("nl_BE-flemishguy-medium", None), "pl-pl": ("pl_PL-darkman-medium", None),
         "vi-vn": ("vi_VN-vais1000-medium", None), "zh-cn": ("zh_CN-chaowen-medium", None),
         "ja-jp": ("ja_JP-hi_fi_captain-medium", None), "ko-kr": ("ko_KR-kss-medium", None),
         "ar-jo": ("ar_JO-clartts-medium", None)}
# langue cible d'une traduction -> voix Piper qui la parle réellement.
# Les trois maillons ne couvrent pas les mêmes langues : STT (Cohere Nano) = 14 langues
# (ar de el en es fr it ja ko nl pl pt vi zh), PLaMo = 53 langues mais sans el ni pt.
# L'intersection dictée+traduite+parlée est donc de 12 langues ; Piper ne couvre que celles-ci.
VOIX_LANG = {"fr": "jessica", "en": "en-us", "es": "es-es", "de": "de-de", "it": "it-it",
             "nl": "nl-be", "pl": "pl-pl", "vi": "vi-vn", "zh": "zh-cn",
             "ja": "ja-jp", "ko": "ko-kr", "ar": "ar-jo"}
HOTE = os.environ.get("VOIX_HOST", "127.0.0.1")
PORT = int(os.environ.get("VOIX_PORT", "8880"))
MAX_BODY = 100_000
FORMATS = {"wav": ("WAV", "PCM_16", "audio/wav"),
           "mp3": ("MP3", "MPEG_LAYER_III", "audio/mpeg"),
           "ogg": ("OGG", "OPUS", "audio/ogg"),
           "opus": ("OGG", "OPUS", "audio/ogg")}
# One thread for every resampling: the libsoxr of Termux (0.1.3) crashes when a second one uses it, and
# each request has its own.
RESAMPLER = ThreadPoolExecutor(1, "soxr")


def session(model):
    options = ort.SessionOptions()
    # Tous les cœurs, sans attente active. Mesuré sur l'Orange Pi (21/12/2026) : plus rapide qu'avec 4,
    # y compris quand un modèle de texte écrit en même temps.
    options.intra_op_num_threads = int(
        os.environ.get("VOIX_THREADS") or len(getattr(os, "sched_getaffinity", lambda _: range(os.cpu_count() or 1))(0)))
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return ort.InferenceSession(str(model), options, providers=["CPUExecutionProvider"])


def load_kokoro():
    from kokoro_onnx import Kokoro

    models = HOME / "kokoro" / "models"
    kokoro = Kokoro.from_session(session(models / "kokoro-v1.0.int8.onnx"), str(models / "voices-v1.0.bin"))
    return lambda text, speed: kokoro.create(text, voice="ff_siwis", speed=speed, lang="fr-fr")


def load_piper(voice):
    from piper_tts import PiperVoice, SynthesisConfig
    from piper_tts.config import PiperConfig

    name, speaker = PIPER[voice]
    model = HOME / "piper" / "voix" / f"{name}.onnx"
    config = PiperConfig.from_dict(json.loads(Path(f"{model}.json").read_text(encoding="utf-8")))
    voice_obj = PiperVoice(session=session(model), config=config)

    def speak(text, speed):
        settings = SynthesisConfig(speaker_id=speaker, length_scale=config.length_scale / speed)
        chunks = [chunk.audio_float_array for chunk in voice_obj.synthesize(text, syn_config=settings)]
        samples = np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.float32)
        return samples, config.sample_rate

    return speak


SPEAKS = {}  # voix -> fonction de synthèse, chargée à la première utilisation et gardée en RAM


def speak_de(voice):
    if voice not in SPEAKS:
        SPEAKS[voice] = load_piper(voice)
    return SPEAKS[voice]


SPEAK = None
KOKORO = None
LOCK = threading.Lock()  # un seul calcul à la fois


def kokoro():  # chargé à la demande : voice=kokoro marche même si VOIX est une voix Piper
    global KOKORO
    if KOKORO is None:
        KOKORO = load_kokoro()
    return KOKORO


def synthesize(text, speed, fmt, voice=None):
    voice = voice or VOIX
    with LOCK:
        if voice == "kokoro":
            samples, rate = kokoro()(text, speed)
        else:
            samples, rate = speak_de(voice)(text, speed)
    container, subtype, mime = FORMATS[fmt]
    if subtype == "OPUS" and rate not in (8000, 12000, 16000, 24000, 48000):
        import soxr

        samples, rate = RESAMPLER.submit(soxr.resample, samples, rate, 24000).result(), 24000
    buffer = io.BytesIO()
    with sf.SoundFile(buffer, "w", samplerate=rate, channels=1, format=container, subtype=subtype) as out:
        for start in range(0, len(samples), rate):  # par blocs d'une seconde
            out.write(samples[start:start + rate])
    return buffer.getvalue(), mime


def decouper(texte):
    """Découpe en phrases : ponctuation forte ou saut de ligne ; le ponctuel reste à la phrase.
    Les abrégés (« M. », « etc. ») et les segments minuscules sont rattachés à la phrase
    précédente pour ne pas produire de segments absurdes à synthétiser."""
    abr = ("m.", "mme.", "mm.", "mr.", "mrs.", "dr.", "st.", "etc.", "av.", "pg.")
    sortie = []
    for bloc in re.split(r"(?<=[.!?…])\s+|\n+", texte):
        bloc = bloc.strip()
        if not bloc:
            continue
        if sortie and (len(bloc) <= 2 or sortie[-1].lower().endswith(abr)):
            sortie[-1] += " " + bloc
        else:
            sortie.append(bloc)
    return sortie


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def reply(self, code, body, mime="application/json"):
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):  # client parti avant la réponse
            pass

    def do_GET(self):
        if self.path == "/health":
            self.reply(200, {"status": "ok", "voix": VOIX})
        else:
            self.reply(404, {"error": "unknown path"})

    def do_OPTIONS(self):  # pré-vol pour les appels JSON venant d'une autre origine (Handy)
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def stream(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                return self.reply(413, {"error": "empty or too large a body"})
            brut = self.rfile.read(length).decode("utf-8")
            if self.headers.get_content_type() == "application/json":
                data = json.loads(brut)
                text = str(data.get("text", "")).strip()
                voix = VOIX_LANG.get(str(data.get("lang", "")).lower(), VOIX)
            else:
                text, voix = brut.strip(), VOIX
            if not text:
                return self.reply(400, {"error": "no text"})
        except (ValueError, TypeError) as error:
            return self.reply(400, {"error": str(error)})
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        for phrase in decouper(text):
            try:
                audio, _ = synthesize(phrase, 1.0, "ogg", voix)
            except Exception as error:  # une phrase imprononçable ne casse pas les suivantes
                print(f"synthesis failed: {type(error).__name__}: {error}", flush=True)
                continue
            try:
                self.wfile.write(struct.pack(">I", len(audio)) + audio)
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):  # client déconnecté en plein flux
                return

    def do_POST(self):
        if self.path == "/v1/speak/stream":
            return self.stream()
        if self.path != "/v1/audio/speech":
            return self.reply(404, {"error": "unknown path"})
        # Une page web ouverte sur la machine ne peut pas envoyer du JSON sans pré-requête.
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, {"error": "expected Content-Type: application/json"})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BODY:
                return self.reply(413, {"error": "empty or too large a body"})
            data = json.loads(self.rfile.read(length))
            text = str(data["input"]).strip()
            fmt = str(data.get("response_format", "wav"))
            speed = float(data.get("speed", 1.0))
            voix = str(data.get("voice", "")) or VOIX_LANG.get(str(data.get("lang", "")).lower(), VOIX)
            if not text or fmt not in FORMATS or not 0.5 <= speed <= 2.0 or voix not in PIPER and voix != "kokoro":
                raise ValueError("invalid input, response_format, speed or voice")
        except (ValueError, KeyError, TypeError) as error:
            return self.reply(400, {"error": str(error)})
        started = time.perf_counter()
        try:
            audio, mime = synthesize(text, speed, fmt, voix)
        except Exception as error:  # le service doit survivre à un texte imprononçable
            print(f"synthesis failed: {type(error).__name__}: {error}", flush=True)
            return self.reply(500, {"error": "the synthesis failed"})
        print(f"{len(text)} caracteres en {time.perf_counter() - started:.1f}s", flush=True)
        self.reply(200, audio, mime)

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
    KOKORO = load_kokoro() if VOIX == "kokoro" else None
    synthesize("Prêt.", 1.0, "wav")  # échauffement : la première vraie demande sera aussi rapide
    pin()
    server = ThreadingHTTPServer((HOTE, PORT), Handler)
    print(f"ready in {time.perf_counter() - started:.1f}s: voice {VOIX}, {HOTE}:{PORT}", flush=True)
    server.serve_forever()
