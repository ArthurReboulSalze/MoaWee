#!/usr/bin/env python3
"""Tests of the administration page in a real browser, with fake machines behind it.

    python tests/panel/run.py [services] [connected] [access] [windows]

Needs a Chromium browser (Edge, Chrome; MOAWEE_BROWSER gives another path) and Node 22 or later, so
it is not part of `python -m unittest discover tests`: run it after any change to panneau/. Nothing
real is touched: services, commands and gateway are fakes, everything is written in a temporary folder
whose path is printed (reports and screenshots), and what is started is stopped.

services   a Linux machine and its services: start, stop, lock, keep warm, model choice (machine.py)
connected  the same machine with channels served by another program (machine_connected.py)
access     the password: set, asked for, wrong, changed, signed out (machine.py)
windows    the panel as it is on Windows, with connections added, edited, removed (Windows only)
"""
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

ICI = Path(__file__).resolve().parent
BROWSERS = [os.environ.get("MOAWEE_BROWSER"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            *map(shutil.which, ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"))]
SUITES = {"services": [(["machine.py"], "http://127.0.0.1:8899/health", {})],
          "connected": [(["machine_connected.py"], "http://127.0.0.1:8899/health", {})],
          "access": [(["machine.py"], "http://127.0.0.1:8899/health", {})],
          "windows": [(["gateway.py", "8897"], "http://127.0.0.1:8897/moawee/v1/capabilities", {}),
                      ([str(ICI.parents[1] / "panneau" / "serveur.py")], "http://127.0.0.1:18890/health",
                       {"MOAWEE_PASSERELLE": "http://127.0.0.1:8897", "MOAWEE_PANEL_PORT": "18890"})]}


def answers(url):
    try:
        urllib.request.urlopen(url, timeout=1).close()
        return True
    except OSError:
        return False


def start(command, url, folder, extra, log):
    if answers(url):
        sys.exit(f"something already answers at {url}: stop it first")
    env = dict(os.environ, MOAWEE_BENCH=str(folder), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
               MOAWEE_PANEL_ACCESS=str(folder / f"{log}.access.json"), **extra)
    for name in ("MOAWEE_CLE", "MOAWEE_CATALOGUE"):
        env.pop(name, None)
    with open(folder / log, "wb") as out:
        process = subprocess.Popen(command, cwd=ICI, env=env, stdout=out, stderr=subprocess.STDOUT)
    for _ in range(100):
        if answers(url):
            return process
        if process.poll() is not None:
            break
        time.sleep(0.2)
    process.kill()
    sys.exit(f"{command[0]} did not start: see {folder / log}")


def stop(process):
    process.terminate()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        process.kill()


def main():
    wanted = sys.argv[1:] or [s for s in SUITES if s != "windows" or os.name == "nt"]
    if set(wanted) - set(SUITES):
        sys.exit(__doc__)
    browser = next((b for b in BROWSERS if b and Path(b).is_file()), None)
    node = shutil.which("node")
    if not browser or not node:
        sys.exit("a Chromium browser and Node are needed")
    folder = Path(tempfile.mkdtemp(prefix="moawee-panel-"))
    print(f"reports and screenshots: {folder}", flush=True)
    failed = []
    running = [start([browser, "--headless=new", "--remote-debugging-port=9334", f"--user-data-dir={folder / 'profile'}",
                      "--no-first-run", "--disable-extensions", "about:blank"],
                     "http://127.0.0.1:9334/json/version", folder, {}, "browser.log")]
    try:
        for suite in wanted:
            servers = []
            try:
                for command, url, extra in SUITES[suite]:
                    log = "panel.log" if "serveur.py" in command[0] else f"{suite}.log"
                    servers.append(start([sys.executable, *command], url, folder, extra, log))
                print(f"{suite}: ", end="", flush=True)
                if subprocess.run([node, str(ICI / f"{suite}.mjs")], env=dict(os.environ, MOAWEE_BENCH=str(folder))).returncode:
                    failed.append(suite)
            finally:
                for process in servers:
                    stop(process)
    finally:
        stop(running[0])
    shutil.rmtree(folder / "profile", ignore_errors=True)
    sys.exit(f"failed: {', '.join(failed)}" if failed else 0)


if __name__ == "__main__":
    main()
