#!/usr/bin/env python3
"""The real gateway, whose whole home network is this computer: two of them find each other by the same
messages as at home, and nothing goes out."""
import runpy
import sys
from pathlib import Path

GATEWAY = Path(__file__).resolve().parents[2] / "pipeline" / "passerelle.py"
sys.path.insert(0, str(GATEWAY.parent))
import network  # noqa: E402

network.everyone = lambda: {"127.0.0.1"}
network.ASK_AGAIN = 1
sys.argv[0] = str(GATEWAY)
runpy.run_path(str(GATEWAY), run_name="__main__")
