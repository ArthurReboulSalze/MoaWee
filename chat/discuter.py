#!/usr/bin/env python3
"""discuter : parler au petit modèle local. /efface oublie la conversation, /fin quitte."""
import json
import readline  # noqa: F401  (flèches et historique dans la saisie)
import sys
import urllib.error
import urllib.request
from pathlib import Path

URL = "http://127.0.0.1:8883/v1/chat/completions"
CONSIGNE = Path.home() / "chat" / "consigne.txt"
MAX_ECHANGES = 8  # les plus anciens sont oubliés : le contexte est petit (4096)
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def repondre(messages):
    """Affiche la réponse au fil de l'eau et la renvoie."""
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
    print("Discussion avec le modèle local. /efface : repartir de zéro, /fin : quitter.")
    while True:
        try:
            question = input("\nToi > ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return
        if question in ("/fin", "/quitter", "/exit"):
            return
        if question == "/efface":
            historique.clear()
            print("Conversation oubliée.")
            continue
        if not question:
            continue
        historique.append({"role": "user", "content": question})
        del historique[:-(2 * MAX_ECHANGES - 1)]
        systeme = [{"role": "system", "content": consigne}] if consigne else []
        print("IA  > ", end="", flush=True)
        try:
            historique.append({"role": "assistant", "content": repondre(systeme + historique)})
        except KeyboardInterrupt:
            print(" (interrompu)")
            historique.pop()
        except urllib.error.HTTPError as erreur:
            print(f"refusé ({erreur.code}). Tape /efface et recommence.")
            historique.pop()
        except urllib.error.URLError:
            sys.exit("\nLe modèle de discussion est éteint. Bascule dessus avec menu-pi, ou : chatctl activer")


if __name__ == "__main__":
    main()
