#!/usr/bin/env python3
"""Test comparatif des modèles de discussion : mêmes questions pour chacun."""
import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HOME = Path.home()
CONSIGNE = (HOME / "chat" / "consigne.txt").read_text(encoding="utf-8").strip()
MODELES = sys.argv[1:] or ["lfm", "qwen", "ministral", "gemma"]
QUESTIONS = [
    "Bonjour ! Présente-toi en une phrase et dis-moi la capitale du Japon.",
    "Combien font 23 + 47 ? Réponds uniquement par le nombre.",
    "Est-ce que Paris est en Allemagne ? Si non, dis où elle se trouve.",
    "Raconte une blague courte en français.",
]
OP = urllib.request.build_opener(urllib.request.ProxyHandler({}))
CHATCTL = str(HOME / ".local" / "bin" / "chatctl")
SORTIE = HOME / f"chat/test-modeles-{time.strftime('%Y%m%d-%H%M%S')}.txt"


def attendre():
    for _ in range(180):
        try:
            OP.open("http://127.0.0.1:8883/health", timeout=3)
            return True
        except Exception:
            time.sleep(2)
    return False


def poser(question):
    corps = json.dumps({
        "messages": [{"role": "system", "content": CONSIGNE},
                     {"role": "user", "content": question}],
        "max_tokens": 200,
    }).encode()
    req = urllib.request.Request("http://127.0.0.1:8883/v1/chat/completions",
                                 corps, {"Content-Type": "application/json"})
    with OP.open(req, timeout=300) as rep:
        return json.load(rep)["choices"][0]["message"]["content"]


with open(SORTIE, "w", encoding="utf-8") as f:
    for m in MODELES:
        subprocess.run([CHATCTL, "choisir", m], capture_output=True)
        t0 = time.time()
        ok = attendre()
        f.write(f"\n=== {m} (chargé en {time.time() - t0:.0f} s) ===\n")
        f.flush()
        if not ok:
            f.write("SERVICE EN PANNE\n")
            continue
        for q in QUESTIONS:
            try:
                reponse = poser(q)
            except Exception as e:
                reponse = f"ERREUR : {e}"
            f.write(f"-- Q : {q}\nR : {reponse}\n")
            f.flush()
    subprocess.run([CHATCTL, "choisir", "lfm"], capture_output=True)
    f.write("\n(modèle remis sur lfm)\n")
print("FIN", SORTIE)
