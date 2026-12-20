#!/usr/bin/env bash
# Lance le service de voix avec l'environnement Python du moteur choisi (VOIX, voir voix.env).
if [ "${VOIX:-jessica}" = kokoro ]; then
    exec "$HOME/kokoro/venv/bin/python" "$HOME/voix/server.py"
fi
exec "$HOME/piper/venv/bin/python" "$HOME/voix/server.py"
