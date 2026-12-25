#!/usr/bin/env python3
"""Tests of the administration page in a real browser, with fake machines behind it.

    python tests/panel/run.py [services] [connected] [access] [engines] [machines] [star] [windows] [app]
    python tests/panel/run.py images      draws the pictures of docs/images again

Needs a Chromium browser (Edge, Chrome; MOAWEE_BROWSER gives another path) and Node 22 or later, so
it is not part of `python -m unittest discover tests`: run it after any change to panneau/. Nothing
real is touched: services, commands and gateway are fakes, everything is written in a temporary folder
whose path is printed (reports and screenshots), and what is started is stopped.

services   a Linux machine and its services: start, stop, lock, keep warm, model choice (machine.py)
connected  the same machine with channels served by another program (machine_connected.py)
access     the password: set, asked for, wrong, changed, signed out (machine.py)
engines    a machine without systemd: the real gateway and panel, starting engines that are small
           programs (engine.py)
machines   two of those: one takes the other, with its password or a code, sets its channels, and gives it a
           model to serve (home.py keeps their network inside this computer)
star       the star view and the settings behind each machine, with none, one, several and ten machines, on a wide
           screen and a phone's (star.py)
windows    the panel as it is on Windows, with connections added, edited, removed (Windows only)
app        the pages of the app (interface/ui) as the Android app shows them, on a phone's screen (app.py)
images     no test, and only when asked for: the pages in front of sample data, for the documentation
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ICI = Path(__file__).resolve().parent
DEPOT = ICI.parents[1]
BROWSERS = [os.environ.get("MOAWEE_BROWSER"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            *map(shutil.which, ("microsoft-edge", "google-chrome", "chromium", "chromium-browser"))]
PANEL = str(DEPOT / "panneau" / "serveur.py")
SUITES = ("services", "connected", "access", "engines", "windows", "machines", "app", "star", "images")


def servers_of(suite, folder, ports):
    """What a suite needs running: [(command, address that answers once it is there, environment)]."""
    panel, gateway = (f"http://127.0.0.1:{ports[name]}" for name in ("BENCH_PANEL", "BENCH_GATEWAY"))
    if suite == "engines":
        env = machine(folder, ports)
        return [([str(DEPOT / "pipeline" / "passerelle.py")], gateway + "/health", env), ([PANEL], panel + "/health", env)]
    if suite == "machines":
        first = int(ports["BENCH_BROWSER"])
        other = dict(ports, BENCH_PANEL=str(first + 3), BENCH_GATEWAY=str(first + 4), BENCH_ENGINES=str(first + 14))
        wanted = []
        for name, its in (("host", ports), ("phone", other)):
            env = dict(machine(folder / name, its), MOAWEE_TLS_PORT=str(first + 5))  # the same everywhere, as at home
            wanted += [(["home.py"], f"http://127.0.0.1:{its['BENCH_GATEWAY']}/health", env),
                       ([PANEL], f"http://127.0.0.1:{its['BENCH_PANEL']}/health", env)]
        return wanted
    if suite == "star":
        return [(["star.py"], gateway + "/health", {}), ([PANEL], panel + "/health", machine(folder, ports))]
    if suite == "app":
        return [(["app.py"], panel + "/health", {})]
    if suite == "images":
        pages = str(int(ports["BENCH_BROWSER"]) + 3)
        return [(["machine.py"], panel + "/health", {}), (["app.py"], f"http://127.0.0.1:{pages}/health", {"BENCH_PANEL": pages})]
    if suite == "windows":
        return [(["gateway.py", ports["BENCH_GATEWAY"]], gateway + "/moawee/v1/capabilities", {}),
                ([PANEL], panel + "/health", {"MOAWEE_PASSERELLE": gateway, "MOAWEE_PANEL_PORT": ports["BENCH_PANEL"],
                                              "MOAWEE_LAUNCHER": "own"})]
    return [(["machine_connected.py" if suite == "connected" else "machine.py"], panel + "/health", {})]


def answers(url):
    try:
        urllib.request.urlopen(url, timeout=1).close()
        return True
    except OSError:
        return False


def machine(folder, ports):
    """A home folder with empty model files, and engines that are engine.py: what a machine without
    systemd gives the gateway. Returns the environment of the gateway and of the panel."""
    home = folder / "home"
    for file in ("transcription/models/cohere-transcribe-2.0-nano-Q4_K_M.gguf", "plamo/models/plamo-3-translate-0.8b-Q4_K_M.gguf",
                 "chat/models/LFM3-1.7B-QAD-Q4_0.gguf", "chat/models/Qwen3.5-2B-Q4_0.gguf", "piper/voix/fr_FR-upmc-medium.onnx",
                 "piper/voix/fr_FR-tom-medium.onnx"):
        (home / file).parent.mkdir(parents=True, exist_ok=True)
        (home / file).touch()
    engine = folder / ("engine.cmd" if os.name == "nt" else "engine.sh")
    line = f'"{sys.executable}" "{ICI / "engine.py"}"'
    engine.write_text(f"@{line} %*\n" if os.name == "nt" else f'#!/bin/sh\nexec {line} "$@"\n', encoding="utf-8")
    engine.chmod(0o755)
    said = folder / "machine.json"
    said.write_text(json.dumps({"llama_server": str(engine), "python": {"stt": str(engine), "tts": str(engine)}}), encoding="utf-8")
    engines = {name: int(ports["BENCH_ENGINES"]) + i for i, name in enumerate(("VOIX", "TRADUCTION", "TRANSCRIPTION", "DISCUSSION"))}
    return {"MOAWEE_HOME": str(home), "MOAWEE_MACHINE": str(said), "MOAWEE_STATE": str(folder / "state.json"),
            "MOAWEE_CONNECTIONS": str(folder / "connections.json"), "MOAWEE_PILOTE": "1", "MOAWEE_LAUNCHER": "own",
            "MOAWEE_HOST": "127.0.0.1", "MOAWEE_PORT": ports["BENCH_GATEWAY"], "MOAWEE_PANEL_HOST": "127.0.0.1",
            "MOAWEE_PASSERELLE": f"http://127.0.0.1:{ports['BENCH_GATEWAY']}", "MOAWEE_PANEL_PORT": ports["BENCH_PANEL"],
            **{f"MOAWEE_{name}": f"http://127.0.0.1:{port}" for name, port in engines.items()}}


class Failed(Exception):
    pass


def start(command, url, folder, extra, log):
    if answers(url):
        raise Failed(f"something already answers at {url}: stop it first")
    env = dict(os.environ, MOAWEE_BENCH=str(folder), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1",
               MOAWEE_PANEL_ACCESS=str(folder / "access.json"), **extra)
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
    raise Failed(f"{Path(command[0]).name} did not start: see {folder / log}")


def stop(process):
    process.terminate()
    try:
        process.wait(10)
    except subprocess.TimeoutExpired:
        process.kill()


def run(suite, folder, browser, node):
    """One suite, with its own ports, browser and folder: they all run at the same time. Returns (passed, what it said)."""
    folder.mkdir()
    first = 19000 + 20 * SUITES.index(suite)
    ports = {"BENCH_BROWSER": str(first), "BENCH_PANEL": str(first + 1), "BENCH_GATEWAY": str(first + 2), "BENCH_ENGINES": str(first + 10)}
    running = []
    try:
        running.append(start([browser, "--headless=new", f"--remote-debugging-port={first}", f"--user-data-dir={folder / 'profile'}",
                              "--no-first-run", "--disable-extensions", "--use-fake-device-for-media-stream",
                              "--use-fake-ui-for-media-stream", "about:blank"],
                             f"http://127.0.0.1:{first}/json/version", folder, {}, "browser.log"))
        for command, url, env in servers_of(suite, folder, ports):
            log = "panel.log" if command[0] == PANEL else "server.log"
            running.append(start([sys.executable, *command], url, folder, dict(ports, **env), log))
        env = dict(os.environ, MOAWEE_BENCH=str(folder), MOAWEE_IMAGES=str(DEPOT / "docs" / "images"), BENCH_APP=str(first + 3), **ports)
        done = subprocess.run([node, str(ICI / f"{suite}.mjs")], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=300)
        return done.returncode == 0, done.stdout.decode("utf-8", "replace").strip()
    except (Failed, subprocess.TimeoutExpired) as problem:
        return False, str(problem)
    finally:
        for process in reversed(running):
            stop(process)
        shutil.rmtree(folder / "profile", ignore_errors=True)


def main():
    wanted = sys.argv[1:] or [s for s in SUITES if s != "images" and (s != "windows" or os.name == "nt")]
    if set(wanted) - set(SUITES):
        sys.exit(__doc__)
    browser = next((b for b in BROWSERS if b and Path(b).is_file()), None)
    node = shutil.which("node")
    if not browser or not node:
        sys.exit("a Chromium browser and Node are needed")
    folder = Path(tempfile.mkdtemp(prefix="moawee-panel-"))
    print(f"reports and screenshots: {folder}", flush=True)
    failed = []
    with ThreadPoolExecutor(len(SUITES)) as pool:
        jobs = {pool.submit(run, suite, folder / suite, browser, node): suite for suite in wanted}
        for job in as_completed(jobs):
            passed, said = job.result()
            print(f"{jobs[job]}: {said}", flush=True)
            if not passed:
                failed.append(jobs[job])
    sys.exit(f"failed: {', '.join(failed)}" if failed else 0)


if __name__ == "__main__":
    main()
