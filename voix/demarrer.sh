#!/usr/bin/env bash
# Starts the voice service with the Python of the chosen engine (VOIX, see voix.env).
if [ "${VOIX:-jessica}" = kokoro ]; then
    exec "$HOME/kokoro/venv/bin/python" "$HOME/voix/server.py"
fi
exec "$HOME/piper/venv/bin/python" "$HOME/voix/server.py"
