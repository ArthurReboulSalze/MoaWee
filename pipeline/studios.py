"""The programs that generate: VoiceStudio, WanGP and FreeVideo (docs/spec-v2.md, "Connections").

One class per kind of connection. Each lists its program's models with the channels they serve, and
the ones that generate pictures, videos, music or sounds do it as jobs (jobs.py): start one, follow
it, fetch what it made. A program may offer much more at the same address, such as running code or
deleting files: only the calls written here are ever sent, whatever a client asks.

Written from each program's own code and documentation. Standard library only, Python 3.9.
"""
import json
import re
from urllib.parse import quote, urlsplit

from connections import Error

INSTRUMENTAL = "[Instrumental]"  # what the music models take for « no words »


def said(connection, answer):
    """The JSON object of an open answer."""
    with answer:
        try:
            data = json.loads(answer.read(5_000_000))
        except ValueError:
            data = None
    if not isinstance(data, dict):
        raise Error(502, "upstream_error", f"{connection['name']} does not answer in JSON", "upstream_error")
    return data


def model(ident, *channels, **more):
    return dict({"id": ident, "channels": list(channels), "loaded": None, "embeds": False}, **more)


def origin(connection):
    parts = urlsplit(connection["address"])
    return f"{parts.scheme}://{parts.netloc}"


def path_of(connection, given):
    """A path the program gave for a file. An address is not one: what is fetched stays with the program."""
    if not isinstance(given, str) or not given.startswith("/") or given.startswith("//"):
        raise Error(502, "upstream_error", f"{connection['name']} did not say where the file is", "upstream_error")
    return given


def fraction(done, total):
    return min(1.0, max(0.0, done / total)) if all(
        type(n) in (int, float) for n in (done, total)) and total > 0 else None


class Studio:
    """What a kind says of itself. `follow` gives the news of a job: status (queued, running, completed,
    failed or cancelled), and when they are known progress (0 to 1), step, phase, outputs and error."""

    path = "/v1"      # where the API is when the address has no path
    channels = ()     # what a new connection serves
    timeout = 3       # seconds the program has to list its models
    fresh = 30        # seconds its list is given again without asking
    again = True      # following can be asked again after the program stopped answering

    def cancel(self, relies, connection, reference):
        pass

    def content(self, relies, connection, output, headers):
        """The open answer that holds a file, or the part of it `headers` asks for."""
        return relies.open(connection, path_of(connection, output["path"]), root=origin(connection), timeout=60,
                           headers=headers)


class VoiceStudio(Studio):
    """VoiceStudio: OpenAI's audio routes, its own voices, and its sound effects."""

    channels = ("tts", "stt", "sound")
    again = False  # a sound is one long request: asked again, it would be made again

    def models(self, relies, connection):
        root, kept, aliases = origin(connection), {}, set()
        for one in relies.fetch(connection, "/models").get("data") or ():
            what = one.get("voicestudio") if isinstance(one, dict) else None
            kind = what.get("kind") if isinstance(what, dict) else None
            if kind not in ("tts", "stt") or not isinstance(one.get("id"), str):
                continue
            if what.get("alias_for_active_engine"):  # several names for the engine in use: one is enough
                if kind in aliases:
                    continue
                aliases.add(kind)
            kept[one["id"]] = model(one["id"], kind)
        if not kept:
            raise Error(502, "upstream_error", f"{connection['name']} gives no model that speaks or listens: is it "
                        "VoiceStudio?", "upstream_error")
        voices = {}
        try:
            for voice in relies.fetch(connection, "/audio/voices")["voices"]:
                if voice.get("type") == "profile":  # the others are OpenAI's names for the default voice
                    name = voice["name"] if voice.get("addressable_by_name") else voice["id"]
                    voices[name] = {"language": voice.get("language") or ""}
        except (Error, LookupError, TypeError, AttributeError):
            pass
        for one in kept.values():
            if voices and one["channels"] == ["tts"]:
                one["voices"] = voices
        try:
            if relies.fetch(connection, "/api/sfx/status", root)["available"] is True:
                kept["sound-effects"] = model("sound-effects", "sound")
        except (Error, LookupError, TypeError):
            pass  # a VoiceStudio without sound effects still speaks and listens
        return kept

    def start(self, relies, connection, channel, name, asked, ident):
        return {"prompt": asked["prompt"], "duration": asked.get("seconds") or 10,
                **({"seed": asked["seed"]} if "seed" in asked else {})}

    def follow(self, relies, connection, reference):
        # Its model alone is 11 GB to load: VoiceStudio itself allows 900 s.
        made = said(connection, relies.open(connection, "/api/sfx/generate", json.dumps(reference).encode(),
                                            timeout=1000, root=origin(connection)))
        return {"status": "completed",
                "outputs": [{"type": "audio/wav", "bytes": None, "path": path_of(connection, made.get("audio_url"))}]}


class WanGP(Studio):
    """WanGP, by the tools it offers to agents (MCP over HTTP, one JSON answer per request)."""

    path = "/mcp"
    channels = ("image", "video", "music", "sound")
    timeout = 15
    fresh = 300  # its lists change when the user edits a template
    TASKS = {"image": "gen_image", "video": "gen_video", "music": "gen_song"}  # its ready-made templates
    SOUNDS = "sound effects"  # the speciality that tells them from music and speech, all « audio » to WanGP

    def rpc(self, relies, connection, method, parameters, timeout):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": parameters}
        answer = relies.open(connection, "", json.dumps(body).encode(), timeout=timeout,
                             headers={"Accept": "application/json, text/event-stream"})
        if (answer.headers.get("Content-Type") or "").lower().startswith("text/event-stream"):
            with answer:
                parts = [line[5:] for line in answer.read(5_000_000).splitlines() if line.startswith(b"data:")]
            try:
                data = next(m for m in map(json.loads, parts) if isinstance(m, dict) and m.get("id") == 1)
            except (ValueError, StopIteration):
                data = {}
        else:
            data = said(connection, answer)
        if isinstance(data.get("error"), dict):
            raise Error(502, "upstream_error", f"{connection['name']}: {data['error'].get('message')}", "upstream_error")
        if not isinstance(data.get("result"), dict):
            raise Error(502, "upstream_error", f"{connection['name']} does not answer as an MCP server", "upstream_error")
        return data["result"]

    def tool(self, relies, connection, name, timeout=30, **arguments):
        result = self.rpc(relies, connection, "tools/call", {"name": name, "arguments": arguments}, timeout)
        content = result.get("content")
        text = next((part["text"] for part in content if isinstance(part, dict) and isinstance(part.get("text"), str)),
                    "") if isinstance(content, list) else ""
        if result.get("isError"):
            raise Error(400, "upstream_error", f"{connection['name']}: {text.strip()[:500] or name + ' failed'}",
                        "upstream_error")
        data = result.get("structuredContent")
        if not data:
            try:
                data = json.loads(text)
            except ValueError:
                data = None
        if not isinstance(data, dict):
            raise Error(502, "upstream_error", f"{connection['name']}: {name} gave no result", "upstream_error")
        return data

    def models(self, relies, connection):
        self.rpc(relies, connection, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                                    "clientInfo": {"name": "moawee", "version": "2"}}, self.timeout)
        kept, wanted = {}, connection["channels"]
        for channel, task in self.TASKS.items():
            if channel not in wanted:
                continue
            page = self.tool(relies, connection, "wangp_templates", self.timeout, task=task, limit=100)
            if page.get("templates"):  # the task alone is the template the user made its default
                kept[task] = model(task, channel)
            for row in page.get("templates") or ():
                if row["template"] != page.get("default_template"):
                    kept[f"{task}/{row['template']}"] = model(f"{task}/{row['template']}", channel)
        if "sound" in wanted:
            page = self.tool(relies, connection, "wangp_models", self.timeout, action="search", arguments={
                "filters": {"main_output": "audio"}, "specialities": [self.SOUNDS], "limit": 100})
            for row in page.get("models") or ():
                if self.SOUNDS in (row.get("specialities") or ()):
                    kept[row["model_type"]] = model(row["model_type"], "sound")
        return kept

    def start(self, relies, connection, channel, name, asked, ident):
        settings = {"model_type" if channel == "sound" else "template": name, "prompt": asked["prompt"]}
        if channel == "music":  # its prompt is the words, the music is described beside
            settings.update(prompt=asked.get("lyrics") or INSTRUMENTAL, alt_prompt=asked["prompt"])
        if "size" in asked:
            settings["resolution"] = "{}x{}".format(*asked["size"])
        if "seconds" in asked:
            settings.update({"video_length": f"{asked['seconds']:g}s"} if channel == "video"
                            else {"duration_seconds": asked["seconds"]})
        if "seed" in asked:
            settings["seed"] = asked["seed"]
        # Checked first: WanGP would download a model it does not have, several GB, without a word.
        report = self.tool(relies, connection, "wangp_validate", 60, settings=settings)
        task = dict(report.get("every_task") or {}, **(report.get("tasks") or [{}])[0])
        if (task.get("availability") or {}).get("available") is False:
            raise Error(409, "model_not_installed", f"{connection['name']} does not have the files of « {name} » yet: "
                        "generate with it once in the program itself, which downloads them")
        wrong = [one.get("message") for one in report.get("diagnostics") or () if one.get("severity") == "error"]
        if wrong or report.get("valid") is False:
            raise Error(400, "upstream_error", f"{connection['name']}: {wrong[0] if wrong else 'settings refused'}",
                        "upstream_error")
        made = self.tool(relies, connection, "wangp_generate", 60, settings=settings, wait=False, request_id=ident)
        if not isinstance(made.get("job_id"), str):
            raise Error(502, "upstream_error", f"{connection['name']} started no job", "upstream_error")
        return made["job_id"]

    def follow(self, relies, connection, reference):
        job = self.tool(relies, connection, "wangp_session", 40, action="get_job",
                        arguments={"job_id": reference, "wait_s": 3})
        result, progress = job.get("result"), job.get("progress") or {}
        if not job.get("done") and not isinstance(result, dict) and job.get("status") != "unknown_after_restart":
            # The steps are those of the phase it is in, not of the whole: no overall figure is made of them.
            total = progress.get("total_steps")
            return {"status": "running" if progress else "queued", "phase": progress.get("phase"),
                    **({"step": {"done": progress.get("current_step") or 0, "total": total}} if total else {})}
        result = result if isinstance(result, dict) else {}
        if result.get("cancelled") or job.get("status") == "interrupted":
            return {"status": "cancelled"}
        if not (result.get("success") or job.get("status") == "done"):
            errors = [one.get("message") for one in result.get("errors") or () if isinstance(one, dict)]
            return {"status": "failed", "error": (errors or ["it does not say what became of the job"])[0]}
        items = [one for one in result.get("gallery_items") or () if one.get("media_id")]
        final = [one for one in items if one.get("role") != "intermediate"] or items
        outputs = []
        for one in final:
            file = self.tool(relies, connection, "wangp_session", action="create_file_download",
                             arguments={"source": one["media_id"]})
            outputs.append({"type": file.get("mime_type") or "application/octet-stream",
                            "bytes": file.get("size_bytes"), "path": path_of(connection, file.get("download_url"))})
        return {"status": "completed", "outputs": outputs}

    def cancel(self, relies, connection, reference):
        self.tool(relies, connection, "wangp_session", action="cancel_job", arguments={"job_id": reference})


class FreeVideo(Studio):
    """FreeVideo, by its API for agents, which asks for its token."""

    path = "/freevideo/agent/v1"
    channels = ("video", "image")
    KINDS = {"vdn-h3": ("video", "generate"), "default-image": ("image", "image")}  # model -> channel, kind of job
    STATUS = {"waiting": "queued", "queued": "queued", "running": "running", "cancelling": "running",
              "succeeded": "completed", "cancelled": "cancelled"}  # any other: failed
    TYPES = {"mp4": "video/mp4", "png": "image/png", "jpg": "image/jpeg", "webp": "image/webp"}
    HEADERS = {"X-FreeVideo-Client": "MoaWee"}

    def ask(self, relies, connection, path, body=None, timeout=30, **headers):
        body = None if body is None else json.dumps(body).encode()
        return said(connection, relies.open(connection, path, body, timeout=timeout,
                                            headers=dict(self.HEADERS, **headers)))

    def models(self, relies, connection):
        able = self.ask(relies, connection, "/capabilities", timeout=self.timeout)
        if able.get("ready") is not True:
            raise Error(503, "upstream_error", f"{connection['name']}: {able.get('problem') or 'not ready'}",
                        "upstream_error")
        return {name: model(name, channel) for name, (channel, kind) in self.KINDS.items()
                if kind in (able.get("kinds") or ())}

    def start(self, relies, connection, channel, name, asked, ident):
        job = {"kind": self.KINDS[name][1], "prompt": asked["prompt"]}
        if "size" in asked:  # a video's sides are multiples of 32: 1280x720 becomes 1280x704
            sides = asked["size"] if channel == "image" else [max(256, round(side / 32) * 32) for side in asked["size"]]
            job.update(width=sides[0], height=sides[1])
        if "seconds" in asked and channel == "video":
            job["seconds"] = asked["seconds"]
        if "seed" in asked:
            job["seed"] = asked["seed"]
        made = self.ask(relies, connection, "/jobs", job, **{"Idempotency-Key": ident}).get("job")
        if not isinstance(made, dict) or not isinstance(made.get("id"), str):
            raise Error(502, "upstream_error", f"{connection['name']} started no job", "upstream_error")
        return made["id"]

    def follow(self, relies, connection, reference):
        job = self.ask(relies, connection, f"/jobs/{quote(reference, safe='')}?wait=3", timeout=40)
        status, progress = self.STATUS.get(job.get("status"), "failed"), job.get("progress") or {}
        if status in ("queued", "running"):
            part, step = progress.get("block") or {}, progress.get("step") or {}
            whole = progress.get("fraction")
            if (part.get("total") or 0) > 1:  # a long video is made in parts
                whole = (part.get("done") or 0) + (part.get("fraction") or 0)
            return {"status": status, "phase": progress.get("phase"),
                    "progress": fraction(whole, part["total"] if (part.get("total") or 0) > 1 else 1),
                    **({"step": {"done": step.get("done") or 0, "total": step["total"]}} if step.get("total") else {})}
        if status == "failed":
            return {"status": status, "error": (job.get("error") or {}).get("message") or f"job {job.get('status')}"}
        if status == "cancelled":
            return {"status": status}
        result = job.get("result") or {}
        file = result.get("video") if isinstance(result.get("video"), dict) else result
        name = re.search(r"\.(\w+)$", str(file.get("file")))
        kind = "video/mp4" if file is not result else "image/png"
        return {"status": status, "outputs": [{"type": self.TYPES.get(name.group(1).lower(), kind) if name else kind,
                                               "bytes": None, "path": path_of(connection, file.get("url"))}]}

    def cancel(self, relies, connection, reference):
        self.ask(relies, connection, f"/jobs/{quote(reference, safe='')}/cancel", {})


KINDS = {"voicestudio": VoiceStudio(), "wangp": WanGP(), "freevideo": FreeVideo()}
