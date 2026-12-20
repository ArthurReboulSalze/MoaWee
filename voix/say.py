#!/usr/bin/env python3
"""Fichier audio à partir d'un texte, par le service de voix. Usage : say.py SORTIE.(wav|ogg) [TEXTE]
Sans TEXTE, lit l'entrée standard. Le service doit être allumé (voixctl on)."""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

URL = f"http://127.0.0.1:{os.environ.get('VOIX_PORT', '8880')}/v1/audio/speech"


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    out = Path(sys.argv[1])
    text = " ".join(sys.argv[2:]) or sys.stdin.read()
    fmt = "ogg" if out.suffix == ".ogg" else "wav"
    started = time.perf_counter()
    request = urllib.request.Request(
        URL, json.dumps({"input": text, "response_format": fmt}).encode(),
        {"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=600) as response:
            out.write_bytes(response.read())
    except urllib.error.HTTPError as error:
        sys.exit(f"le service a refuse : {error.code} {error.read().decode(errors='replace')}")
    except urllib.error.URLError as error:
        sys.exit(f"service de voix injoignable ({error.reason}). Allume-le : voixctl on")
    print(f"{out} ({time.perf_counter() - started:.1f}s)", file=sys.stderr)


if __name__ == "__main__":
    main()
