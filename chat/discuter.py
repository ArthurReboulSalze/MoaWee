#!/usr/bin/env python3
"""discuter: talk to the small local model. /clear forgets the conversation, /quit leaves."""
import json
import readline  # noqa: F401  (arrows and history while typing)
import sys
import urllib.error
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:8883/v1/chat/completions"
CONSIGNE = Path.home() / "chat" / "consigne.txt"
MAX_ECHANGES = 8  # the oldest are forgotten: the context is small (4096)
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def repondre(messages):
    """Prints the answer as it comes, and returns it."""
    corps = json.dumps({"messages": messages, "stream": True, "max_tokens": 600}).encode()
    requete = urllib.request.Request(URL, corps, {"Content-Type": "application/json"})
    texte = ""
    with OPENER.open(requete, timeout=600) as reponse:
        for ligne in reponse:
            if not ligne.startswith(b"data: ") or ligne.startswith(b"data: [DONE]"):
                continue
            morceau = json.loads(ligne[6:])["choices"][0]["delta"].get("content") or ""
            print(morceau, end="", flush=True)
            texte += morceau
    print()
    return texte


def main():
    consigne = CONSIGNE.read_text(encoding="utf-8").strip() if CONSIGNE.exists() else ""
    historique = []
    print("Chat with the local model. /clear: start again, /quit: leave.")
    while True:
        try:
            question = input("\nYou > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if question in ("/quit", "/exit", "/fin", "/quitter"):
            return
        if question in ("/clear", "/efface"):
            historique.clear()
            print("Conversation forgotten.")
            continue
        if not question:
            continue
        historique.append({"role": "user", "content": question})
        del historique[:-(2 * MAX_ECHANGES - 1)]
        systeme = [{"role": "system", "content": consigne}] if consigne else []
        print("AI  > ", end="", flush=True)
        try:
            historique.append({"role": "assistant", "content": repondre(systeme + historique)})
        except KeyboardInterrupt:
            print(" (interrupted)")
            historique.pop()
        except urllib.error.HTTPError as erreur:
            print(f"refused ({erreur.code}). Type /clear and try again.")
            historique.pop()
        except urllib.error.URLError:
            sys.exit("\nThe chat model is not running. Start it from menu-pi, or: chatctl on")


if __name__ == "__main__":
    main()
