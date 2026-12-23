"""VoiceStudio, WanGP and FreeVideo as connections, and the jobs they run, against fake programs that
answer what the real ones' code says they answer. None of the real programs has been called here."""
import base64
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest import mock

from tests.test_passerelle import demarrer, formulaire, passerelle

connections, jobs, studios = passerelle.connections, passerelle.jobs, passerelle.studios
FILE = bytes(range(256)) * 300  # what every fake program makes
GO = threading.Event()          # closed, a job stays unfinished
SAID = {}                       # what the fake programs answer, and what they received
TOKEN = "token-of-the-tests"
TEMPLATES = {"gen_image": ["Z-Image", "Flux"], "gen_video": ["LTX"], "gen_song": ["ACE"]}


class Programs(BaseHTTPRequestHandler):
    """The three programs at one address: their paths tell them apart."""

    def log_message(self, *args):
        pass

    def give(self, code, body, kind="application/json", **headers):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        for name, value in dict(headers, **{"Content-Type": kind, "Content-Length": str(len(body))}).items():
            self.send_header(name.replace("_", "-"), value)
        self.end_headers()
        self.wfile.write(body)

    def file(self):
        SAID["ranges"].append(self.headers.get("Range"))
        if self.headers.get("Range") == "bytes=100-":
            return self.give(206, FILE[100:], "application/octet-stream",
                             Content_Range=f"bytes 100-{len(FILE) - 1}/{len(FILE)}")
        self.give(200, FILE, "application/octet-stream")

    def do_GET(self):
        SAID["seen"].append(self.path)
        if self.path == "/v1/models":
            entry = {"object": "model", "created": 0, "owned_by": "voicestudio"}
            return self.give(200, {"object": "list", "data": [
                dict(entry, id=ident, voicestudio={"kind": kind, "alias_for_active_engine": alias})
                for ident, kind, alias in (("tts-1", "tts", True), ("tts-1-hd", "tts", True), ("whisper-1", "stt", True),
                                           ("gpt-4o-transcribe", "stt", True), ("omnivoice", "tts", False))]})
        if self.path == "/v1/audio/voices":
            return self.give(200, {"engines": [], "voices": [
                {"id": "alloy", "voice_id": "alloy", "name": "Alloy", "type": "openai_alias"},
                {"id": "p1", "name": "Narrator", "type": "profile", "language": "fr", "addressable_by_name": True},
                {"id": "p2", "name": "Twin", "type": "profile", "language": None, "addressable_by_name": False}]})
        if self.path == "/api/sfx/status":
            return self.give(200, {"installed": True, "available": SAID["sfx"]})
        if self.path.startswith(("/audio/", "/wangp_api/files/download/")):
            return self.file()
        self.freevideo(None)

    def do_POST(self):
        SAID["seen"].append(self.path)
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path == "/mcp":
            return self.wangp(body)
        if not self.path.startswith("/freevideo/"):
            SAID["asked"].append(body)
        if self.path == "/v1/audio/speech":
            return self.give(200, b"WAV:" + body["input"].encode(), "audio/wav")
        if self.path == "/api/sfx/generate":
            GO.wait(5)
            if SAID["error"]:
                return self.give(503, {"detail": {"code": "sfx_busy", "error": "sfx_busy", "message": SAID["error"]}})
            return self.give(200, {"id": "s1", "audio_url": "/audio/s1.wav", "duration_s": 5, "seed": 1})
        self.freevideo(body)

    def freevideo(self, body):
        prefix = "/freevideo/agent/v1"
        if not self.path.startswith(prefix):
            return self.give(404, {"detail": "Not Found"})
        if self.headers.get("Authorization") != "Bearer " + TOKEN:
            return self.give(401, {"error": {"code": "unauthorized", "message": "The bearer token is missing or incorrect."}})
        path = self.path[len(prefix):]
        if path == "/capabilities":
            return self.give(200, {"ready": SAID["ready"], "problem": None if SAID["ready"] else "Not installed.",
                                   "kinds": {"generate": "", "image": "", "vlm": ""}})
        if path == "/jobs":
            SAID["asked"].append(dict(body, key=self.headers.get("Idempotency-Key")))
            SAID["kind"] = body["kind"]
            return self.give(201, {"job": {"id": "j0123456789ab", "status": "queued"}, "jobs": []})
        if path == "/jobs/j0123456789ab/cancel":
            SAID["cancelled"].append(path)
            return self.give(200, {})
        if path.startswith("/jobs/j0123456789ab"):
            if not GO.wait(0.05):
                return self.give(200, {"id": "j0123456789ab", "status": "running", "progress": {
                    "phase": "sampling", "block": {"index": 2, "total": 4, "done": 1, "fraction": .5},
                    "step": {"done": 3, "total": 8}}})
            if SAID["error"]:
                return self.give(200, {"id": "j0123456789ab", "status": "failed", "error": {"code": "x", "message": SAID["error"]}})
            made = {"file": "a.png", "url": prefix + "/assets/a.png"} if SAID.get("kind") == "image" else {
                "library_id": "d/r", "video": {"file": "H3/d/r.mp4", "url": prefix + "/library/d/r/file"}}
            return self.give(200, {"id": "j0123456789ab", "status": "succeeded", "result": made})
        if path in ("/assets/a.png", "/library/d/r/file"):
            return self.file()
        self.give(404, {"error": {"code": "not_found", "message": "Unknown path."}})

    def wangp(self, body):
        def result(value):
            answer = {"jsonrpc": "2.0", "id": body["id"], "result": value}
            if SAID["sse"]:
                return self.give(200, b"event: message\ndata: " + json.dumps(answer).encode() + b"\n\n", "text/event-stream")
            self.give(200, answer)

        if body["method"] == "initialize":
            return result({"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "WanGP"}})
        name, given = body["params"]["name"], body["params"]["arguments"]
        SAID["asked"].append(dict(given, tool=name))
        if SAID["tool_error"] == name:
            return result({"isError": True, "content": [{"type": "text", "text": "Unknown tool: " + name}]})
        said = {}
        if name == "wangp_templates":
            names = TEMPLATES[given["task"]]
            said = {"task": given["task"], "default_template": names[0], "has_more": False,
                    "templates": [{"template": one, "model_type": one.lower()} for one in names]}
        elif name == "wangp_models":
            said = {"models": [{"model_type": "stable_audio3_small_sfx", "specialities": ["sound effects"]},
                               {"model_type": "ace_step_v1", "specialities": ["music generation"]}]}
        elif name == "wangp_validate":
            said = {"valid": not SAID["invalid"], "diagnostics": [{"severity": "error", "message": SAID["invalid"]}]
                    if SAID["invalid"] else [], "tasks": [{"availability": {"status": "x", "available": SAID["installed"]}}]}
        elif name == "wangp_generate":
            said = {"job_id": "w1", "done": False}
        elif given["action"] == "create_file_download":
            said = {"status": "done", "size_bytes": len(FILE), "mime_type": "video/mp4",
                    "download_url": SAID["url"] or "/wangp_api/files/download/abc"}
        elif given["action"] == "cancel_job":
            SAID["cancelled"].append(given["arguments"]["job_id"])
            said = {"job_id": "w1", "cancel_requested": True}
        elif not GO.wait(0.05):
            said = {"job_id": "w1", "done": False, "result": None,
                    "progress": {"phase": "denoising", "progress": 40, "current_step": 4, "total_steps": 10}}
        elif SAID["error"]:
            said = {"job_id": "w1", "done": True, "status": "error",
                    "result": {"success": False, "cancelled": False, "errors": [{"message": SAID["error"]}]}}
        else:
            said = {"job_id": "w1", "done": True, "status": "done", "result": {
                "success": True, "errors": [], "gallery_items": [{"media_id": "m0", "role": "intermediate"},
                                                                 {"media_id": "m1", "role": "final"}]}}
        if SAID["text"]:
            return result({"content": [{"type": "text", "text": json.dumps(said)}]})
        result({"structuredContent": said, "content": []})


class Studios(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = Path(tempfile.mkdtemp())
        cls.programs, cls.gateway = demarrer(Programs), demarrer(passerelle.Handler)
        cls.root = f"http://127.0.0.1:{cls.programs.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        for server in (cls.programs, cls.gateway):
            server.shutdown()
            server.server_close()
        shutil.rmtree(cls.folder)

    def setUp(self):
        SAID.clear()
        SAID.update(seen=[], asked=[], cancelled=[], ranges=[], sfx=True, ready=True, installed=True, error="", invalid="",
                    sse=False, text=False, tool_error="", url="")
        GO.set()
        for name, value in dict(CLE="", ORIGINES=set(), PILOTE=False, FICHIER_ETAT=self.folder / "state.json", ETATS=None,
                                RESEAU=None, TRAVAUX=jobs.Jobs(), CONNEXIONS=connections.Connections(
                                    self.folder / "connections.json", passerelle.CANAUX_SERVIS, studios.KINDS)).items():
            self.swap(passerelle, name, value)
        self.swap(jobs, "PACE", 0.02)
        self.swap(jobs, "AGAIN", 0.02)
        (self.folder / "connections.json").unlink(missing_ok=True)
        self.addCleanup(GO.set)

    def swap(self, where, name, value):
        patch = mock.patch.object(where, name, value)
        patch.start()
        self.addCleanup(patch.stop)

    def ask(self, method, path, data=None, **headers):
        client = http.client.HTTPConnection("127.0.0.1", self.gateway.server_address[1], timeout=20)
        try:
            body = data if isinstance(data, (bytes, type(None))) else json.dumps(data).encode()
            client.request(method, path, body, {name.replace("_", "-"): value for name, value in headers.items()})
            answer = client.getresponse()
            return answer, answer.read()
        finally:
            client.close()

    def json(self, method, path, data=None, status=200, **headers):
        answer, body = self.ask(method, path, data, **headers)
        self.assertEqual(answer.status, status, body[:500])
        return json.loads(body)

    def refused(self, method, path, data, status, code):
        error = self.json(method, path, data, status)["error"]
        self.assertEqual(error["code"], code)
        return error["message"]

    def connect(self, kind, status=200, **more):
        more = dict({"key": TOKEN} if kind == "freevideo" else {}, **more)
        return self.json("POST", "/moawee/v1/connections", dict({"id": kind, "kind": kind, "address": self.root}, **more), status)

    def until(self, ident, status="completed"):
        """The job once it has this status, by its events."""
        _, body = self.ask("GET", f"/moawee/v1/jobs/{ident}/events")
        last = json.loads(body.decode().strip().split("\n\n")[-1].partition("data: ")[2])
        self.assertEqual((last["status"], last["type"]), (status, "job." + status), last)
        return last

    # --- the kinds

    def test_each_kind_has_its_address_and_channels(self):
        for kind, path, channels in (("voicestudio", "/v1", ["tts", "stt", "sound"]),
                                     ("wangp", "/mcp", ["image", "video", "music", "sound"]),
                                     ("freevideo", "/freevideo/agent/v1", ["video", "image"])):
            card = self.connect(kind)
            self.assertEqual((card["address"], card["channels"], card["ok"], card["program"]),
                             (self.root + path, channels, True, kind), card["error"])
        self.assertIn("among tts, stt, sound", self.connect("voicestudio", 400, id="v", channels=["llm"])["error"]["message"])
        self.assertIn("does not change", self.refused("PUT", "/moawee/v1/connections/wangp", {"kind": "openai"}, 400,
                                                      "invalid_body"))
        # A gateway that starts again finds them in the file.
        again = connections.Connections(self.folder / "connections.json", passerelle.CANAUX_SERVIS, studios.KINDS)
        self.assertEqual([one["kind"] for one in again.all().values()], ["voicestudio", "wangp", "freevideo"])

    def test_models_join_the_channels_their_program_says(self):
        found = {kind: {one["model"]: one["channels"] for one in self.connect(kind)["found"]} for kind in studios.KINDS}
        self.assertEqual(found, {
            "voicestudio": {"tts-1": ["tts"], "whisper-1": ["stt"], "omnivoice": ["tts"], "sound-effects": ["sound"]},
            "wangp": {"gen_image": ["image"], "gen_image/Flux": ["image"], "gen_video": ["video"], "gen_song": ["music"],
                      "stable_audio3_small_sfx": ["sound"]},
            "freevideo": {"vdn-h3": ["video"], "default-image": ["image"]}})
        channels = self.json("GET", "/moawee/v1/capabilities")["channels"]
        self.assertEqual(channels["image"], {
            "name": "Image", "model": "wangp/gen_image", "streaming": "job", "loaded": False, "locked": False, "warm": False,
            "models": ["wangp/gen_image", "wangp/gen_image/Flux", "freevideo/default-image"]})
        self.assertEqual(channels["sound"]["models"], ["voicestudio/sound-effects", "wangp/stable_audio3_small_sfx"])
        models = {one["id"]: one for one in self.json("GET", "/v1/models")["data"]}
        self.assertEqual(models["wangp/gen_image"]["active"], ["image"])
        self.assertEqual((models["freevideo/default-image"]["active"], models["freevideo/default-image"]["memory_mb"]), ([], None))
        # Its own voices, by name when a name is enough; OpenAI's names for its default voice are left out.
        self.assertEqual(models["voicestudio/omnivoice"]["voices"], {"Narrator": {"language": "fr"}, "p2": {"language": ""}})
        self.assertNotIn("voices", models["voicestudio/whisper-1"])

    def test_a_channel_nobody_serves_is_absent_and_says_so(self):
        self.assertNotIn("image", self.json("GET", "/moawee/v1/capabilities")["channels"])
        self.assertIn("nothing serves Image", self.refused("POST", "/v1/images/generations", {"prompt": "a cat"}, 503,
                                                           "service_unavailable"))
        self.connect("wangp", channels=["video"])
        self.assertEqual({one["tool"] for one in SAID["asked"]}, {"wangp_templates"})
        self.assertEqual([one.get("task") for one in SAID["asked"]], ["gen_video"])  # only what it may serve is asked

    def test_voicestudio_speaks_through_the_usual_route(self):
        self.connect("voicestudio")
        answer, body = self.ask("POST", "/v1/audio/speech", {"model": "voicestudio/omnivoice", "input": "Hello.",
                                                             "voice": "Narrator", "response_format": "wav"})
        self.assertEqual((answer.status, body), (200, b"WAV:Hello."))
        self.assertEqual(SAID["asked"][-1], {"model": "omnivoice", "input": "Hello.", "voice": "Narrator",
                                             "response_format": "wav"})
        self.refused("POST", "/v1/chat/completions", {"model": "voicestudio/omnivoice", "messages": []}, 400,
                     "model_not_supported")

    def test_sound_effects_only_when_they_are_installed(self):
        SAID["sfx"] = False
        self.assertNotIn("sound-effects", [one["model"] for one in self.connect("voicestudio")["found"]])

    def test_wrong_programs_and_refusals_are_named(self):
        self.assertIn("missing or incorrect", self.connect("freevideo", key="wrong")["error"]["message"])
        SAID["ready"] = False
        card = self.json("PUT", "/moawee/v1/connections/freevideo", {"key": TOKEN})
        self.assertIn("Not installed.", card["error"]["message"])
        SAID["tool_error"] = "wangp_templates"
        self.assertIn("Unknown tool: wangp_templates", self.connect("wangp")["error"]["message"])
        # Something else than an MCP server at that address.
        card = self.connect("wangp", id="other", address=self.root + "/api/sfx/generate")
        self.assertIn("does not answer as an MCP server", card["error"]["message"])

    def test_wangp_may_answer_in_text_or_as_a_stream(self):
        SAID.update(sse=True, text=True)
        self.assertEqual(len(self.connect("wangp")["found"]), 5)

    # --- the jobs

    def test_an_image_comes_in_the_answer(self):
        for kind, wanted in (("wangp", {"settings": {"template": "gen_image/Flux", "prompt": "a cat", "resolution": "512x768",
                                                     "seed": 7}, "wait": False}),
                             ("freevideo", {"kind": "image", "prompt": "a cat", "width": 512, "height": 768, "seed": 7})):
            self.connect(kind)
            model = {"wangp": "wangp/gen_image/Flux", "freevideo": "freevideo/default-image"}[kind]
            made = self.json("POST", "/v1/images/generations", {"model": model, "prompt": " a cat ", "size": "512x768", "seed": 7,
                                                                "n": 1})
            self.assertEqual(base64.b64decode(made["data"][0]["b64_json"]), FILE)
            sent = next(one for one in SAID["asked"] if one.get("tool") == "wangp_generate" or one.get("kind") == "image")
            self.assertEqual({key: sent[key] for key in wanted}, wanted)
            self.assertEqual(sent.get("request_id") or sent.get("key"), made["job"])  # a retry would give the same job
            SAID["asked"].clear()

    def test_a_video_is_followed_then_fetched(self):
        self.connect("freevideo")
        GO.clear()
        video = self.json("POST", "/v1/videos", {"prompt": "waves", "size": "1280x720", "seconds": "4"})
        self.assertEqual((video["object"], video["status"], video["seconds"], video["size"], video["model"]),
                         ("video", "queued", "4", "1280x720", "freevideo/vdn-h3"))
        sent = SAID["asked"][-1]
        self.assertEqual((sent["kind"], sent["width"], sent["height"], sent["seconds"]), ("generate", 1280, 704, 4))
        job = passerelle.TRAVAUX.find(video["id"])
        number, view = job.follow(1, 5)
        self.assertEqual((view["status"], view["progress"], view["step"], view["phase"]),
                         ("running", .375, {"done": 3, "total": 8}, "sampling"))
        self.assertEqual(self.json("GET", "/v1/videos/" + video["id"])["status"], "in_progress")
        self.assertEqual(self.json("GET", "/v1/videos/" + video["id"])["progress"], 38)
        self.refused("GET", f"/v1/videos/{video['id']}/content", None, 409, "job_not_finished")
        GO.set()
        self.assertEqual(self.until(video["id"])["outputs"], [{"index": 0, "type": "video/mp4", "bytes": None}])
        self.assertEqual(self.json("GET", "/v1/videos/" + video["id"])["progress"], 100)
        for path in (f"/v1/videos/{video['id']}/content", f"/moawee/v1/jobs/{video['id']}/content/0"):
            answer, body = self.ask("GET", path)
            self.assertEqual((answer.status, answer.getheader("Content-Type"), body), (200, "video/mp4", FILE))
        answer, body = self.ask("GET", f"/moawee/v1/jobs/{video['id']}/content/0", Range="bytes=100-")
        self.assertEqual((answer.status, answer.getheader("Content-Range"), body),
                         (206, f"bytes 100-{len(FILE) - 1}/{len(FILE)}", FILE[100:]))
        self.refused("GET", f"/moawee/v1/jobs/{video['id']}/content/1", None, 404, "output_not_found")
        # A finished job gives its last event again; one already seen would leave the client waiting for nothing.
        self.until(video["id"])
        self.assertEqual(self.json("DELETE", "/v1/videos/" + video["id"]),
                         {"id": video["id"], "object": "video.deleted", "deleted": True})
        self.refused("GET", "/v1/videos/" + video["id"], None, 404, "job_not_found")
        self.assertEqual(SAID["cancelled"], [])  # it was finished

    def test_openai_s_own_client_sends_a_form(self):
        self.connect("wangp")
        body, kind = formulaire(prompt="waves", model="wangp/gen_video", seconds="8", size="720x1280")
        video = self.json("POST", "/v1/videos", body, Content_Type=kind)
        self.until(video["id"])
        sent = next(one for one in SAID["asked"] if one["tool"] == "wangp_generate")["settings"]
        self.assertEqual(sent, {"template": "gen_video", "prompt": "waves", "resolution": "720x1280", "video_length": "8s"})
        job = self.json("GET", "/moawee/v1/jobs/" + video["id"])  # the finished file alone, not the one on the way to it
        self.assertEqual(job["outputs"], [{"index": 0, "type": "video/mp4", "bytes": len(FILE)}])

    def test_music_and_sounds(self):
        self.connect("wangp")
        for asked, sent in (({"prompt": "jazz", "seconds": 30}, {"prompt": "[Instrumental]", "alt_prompt": "jazz"}),
                            ({"prompt": "jazz", "seconds": 30, "lyrics": "la la"}, {"prompt": "la la", "alt_prompt": "jazz"})):
            SAID["asked"].clear()
            job = self.json("POST", "/moawee/v1/music/generations", asked, 202)
            self.assertEqual((job["channel"], job["model"]), ("music", "wangp/gen_song"))
            self.until(job["id"])
            self.assertEqual(next(one for one in SAID["asked"] if one["tool"] == "wangp_generate")["settings"],
                             dict(sent, template="gen_song", duration_seconds=30))
        self.json("DELETE", "/moawee/v1/connections/wangp")
        self.connect("voicestudio")
        job = self.json("POST", "/moawee/v1/sound/generations", {"model": "sound", "prompt": "rain", "seconds": 5}, 202)
        self.assertEqual(self.until(job["id"])["outputs"], [{"index": 0, "type": "audio/wav", "bytes": None}])
        self.assertEqual(SAID["asked"][-1], {"prompt": "rain", "duration": 5})
        self.assertEqual(self.ask("GET", f"/moawee/v1/jobs/{job['id']}/content/0")[1], FILE)

    def test_a_job_that_fails_says_why(self):
        SAID["error"] = "Out of graphics memory."
        for kind in ("wangp", "freevideo"):
            self.connect(kind)
            message = self.refused("POST", "/v1/images/generations", {"prompt": "a cat", "model": {
                "wangp": "wangp/gen_image", "freevideo": "freevideo/default-image"}[kind]}, 502, "upstream_error")
            self.assertEqual(message, f"{kind}: Out of graphics memory.")
        self.connect("voicestudio")
        job = self.json("POST", "/moawee/v1/sound/generations", {"prompt": "rain", "model": "voicestudio/sound-effects"}, 202)
        self.assertEqual(self.until(job["id"], "failed")["error"],
                         {"code": "sfx_busy", "message": "voicestudio: Out of graphics memory."})
        self.refused("GET", f"/moawee/v1/jobs/{job['id']}/content/0", None, 404, "output_not_found")

    def test_wangp_never_downloads_a_model_unasked(self):
        self.connect("wangp")
        SAID["installed"] = False
        self.assertIn("does not have the files", self.refused("POST", "/v1/videos", {"prompt": "x"}, 409, "model_not_installed"))
        SAID.update(installed=True, invalid="Unknown resolution.")
        self.assertIn("Unknown resolution.", self.refused("POST", "/v1/videos", {"prompt": "x"}, 400, "upstream_error"))
        self.assertNotIn("wangp_generate", [one["tool"] for one in SAID["asked"]])

    def test_cancelling_stops_it_in_the_program_too(self):
        GO.clear()
        for kind, reference in (("wangp", "w1"), ("freevideo", "/jobs/j0123456789ab/cancel")):
            self.connect(kind)
            job = self.json("POST", "/v1/images/generations", {"prompt": "x", "background": True, "model": {
                "wangp": "wangp/gen_image", "freevideo": "freevideo/default-image"}[kind]}, 202)
            kept = passerelle.TRAVAUX.find(job["id"])
            self.assertEqual(self.json("DELETE", "/moawee/v1/jobs/" + job["id"]), {"deleted": job["id"]})
            self.assertEqual((kept.news["status"], SAID["cancelled"][-1]), ("cancelled", reference))

    def test_a_program_that_stops_answering_leaves_the_job_stale_then_failed(self):
        self.connect("wangp")
        GO.clear()
        job = passerelle.TRAVAUX.find(self.json("POST", "/v1/videos", {"prompt": "x"})["id"])
        good, job.connection = job.connection, dict(job.connection, address="http://127.0.0.1:9/mcp")
        number = 1
        while not job.view().get("stale"):
            number, view = job.follow(number, 5)
        self.assertEqual(job.view()["status"], "running")  # the last state known
        job.connection = good  # it is back, and so is the job
        GO.set()
        self.assertEqual(self.until(job.id)["status"], "completed")
        self.swap(jobs, "LOST", 0)
        GO.clear()
        job = passerelle.TRAVAUX.find(self.json("POST", "/v1/videos", {"prompt": "x"})["id"])
        job.connection = dict(job.connection, address="http://127.0.0.1:9/mcp")
        self.assertEqual(self.until(job.id, "failed")["error"]["code"], "connection_unreachable")

    def test_a_file_is_only_fetched_from_its_program(self):
        self.connect("wangp")
        for address in ("http://elsewhere.test/x", "//elsewhere.test/x"):
            SAID["url"] = address
            self.assertIn("did not say where the file is",
                          self.refused("POST", "/v1/images/generations", {"prompt": "x"}, 502, "upstream_error"))

    def test_wrong_requests_are_refused_in_plain_words(self):
        self.connect("wangp")
        for asked, code, said in (
                ({}, "missing_input", "« prompt »"), ({"prompt": " "}, "missing_input", "« prompt »"),
                ({"prompt": 3}, "invalid_body", "« prompt »"), ({"prompt": "x", "n": 2}, "invalid_body", "« n »"),
                ({"prompt": "x", "size": "big"}, "invalid_body", "« size »"), ({"prompt": "x", "size": 3}, "invalid_body", "« size »"),
                ({"prompt": "x", "seconds": 0}, "invalid_body", "« seconds »"),
                ({"prompt": "x", "seconds": "nan"}, "invalid_body", "« seconds »"),
                ({"prompt": "x", "seconds": True}, "invalid_body", "« seconds »"),
                ({"prompt": "x", "seed": "y"}, "invalid_body", "« seed »"),
                ({"prompt": "x", "model": "wangp/gen_image"}, "model_not_supported", "does not serve Video")):
            self.assertIn(said, self.refused("POST", "/v1/videos", asked, 400, code))
        for model in ("wangp/gen_vidéo", "sora-2", "other/x"):
            self.refused("POST", "/v1/videos", {"prompt": "x", "model": model}, 404, "model_not_found")
        self.refused("POST", "/v1/images/generations", {"prompt": "x", "response_format": "url"}, 400, "unsupported_format")
        for path in ("/moawee/v1/jobs/none", "/moawee/v1/jobs/none/events", "/v1/videos/none/content"):
            self.refused("GET", path, None, 404, "job_not_found")
        for path in ("/moawee/v1/jobs/none/content", "/moawee/v1/jobs/none/events/1", "/v1/videos/none/events"):
            self.refused("GET", path, None, 404, "not_found")

    def test_only_so_many_jobs_at_once(self):
        self.connect("wangp")
        self.swap(jobs, "OPEN", 1)
        GO.clear()
        first = self.json("POST", "/v1/videos", {"prompt": "x"})
        self.refused("POST", "/v1/videos", {"prompt": "x"}, 429, "too_many_jobs")
        GO.set()
        self.until(first["id"])
        self.until(self.json("POST", "/v1/videos", {"prompt": "x"})["id"])

    def test_no_more_than_the_listed_calls_reach_a_program(self):
        self.connect("wangp")
        self.json("POST", "/v1/images/generations", {"prompt": "x", "tool": "wangp_python", "settings": {"model_type": "y"},
                                                     "image_start": "/etc/passwd"})
        self.assertEqual({one["tool"] for one in SAID["asked"]},
                         {"wangp_templates", "wangp_models", "wangp_validate", "wangp_generate", "wangp_session"})
        sent = next(one for one in SAID["asked"] if one["tool"] == "wangp_generate")["settings"]
        self.assertEqual(sent, {"template": "gen_image", "prompt": "x"})


if __name__ == "__main__":
    unittest.main()
