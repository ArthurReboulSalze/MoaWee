"""Jobs: what takes long to make, a picture, a video, music, a sound (docs/spec-v2.md, "Jobs").

A job is started in another program (studios.py), followed by a thread of its own, and kept for a day.
Its file stays with the program that made it, and is fetched from there: MoaWee copies nothing. The
jobs are in memory: when MoaWee restarts it forgets them, and the program finishes on its own.
Standard library only, Python 3.9.
"""
import secrets
import threading
import time

from connections import Error

KEEP = 24 * 3600   # seconds a finished job can be asked for
OPEN = 16          # unfinished jobs at the same time
LOST = 600         # seconds a program may stop answering before its job is given up
AGAIN = 5          # seconds between two tries meanwhile
PACE = 1           # seconds at least between two questions about a job
DONE = ("completed", "failed", "cancelled")
CHANNELS = {"image": "Image", "video": "Video", "music": "Music", "sound": "Sound"}


class Job:
    """One thing being made, and the last news of it."""

    def __init__(self, relies, studio, connection, channel, model, asked):
        self.id = "job_" + secrets.token_hex(16)
        self.relies, self.studio, self.connection = relies, studio, connection
        self.channel, self.model, self.asked = channel, f"{connection['id']}/{model}", asked
        self.created, self.ended = time.time(), None
        self.news, self.number = {"status": "queued"}, 1
        self.changed = threading.Condition()
        self.reference = studio.start(relies, connection, channel, model, asked, self.id)

    def view(self):
        """The job as its routes give it."""
        news = self.news
        view = {"id": self.id, "object": "job", "channel": self.channel, "model": self.model,
                "created": int(self.created), "status": news["status"], "progress": news.get("progress")}
        view.update({field: news[field] for field in ("phase", "step", "stale", "error") if news.get(field)})
        return dict(view, outputs=[{"index": index, "type": one["type"], "bytes": one["bytes"]}
                                   for index, one in enumerate(news.get("outputs") or ())])

    def tell(self, news):
        """Keeps the news, unless the job has ended: what was cancelled stays cancelled."""
        with self.changed:
            if self.news["status"] in DONE or news == self.news:
                return
            self.news, self.number = news, self.number + 1
            if news["status"] in DONE:
                self.ended = time.time()
            self.changed.notify_all()

    def fail(self, code, message):
        self.tell({"status": "failed", "error": {"code": code, "message": message}})

    def run(self):
        """Follows the job until it ends."""
        lost = None
        while self.news["status"] not in DONE:
            asked = time.monotonic()
            try:
                news = self.studio.follow(self.relies, self.connection, self.reference)
            except Error as error:
                now = time.monotonic()
                lost = lost or now
                if error.code != "connection_unreachable" or not self.studio.again or now - lost > LOST:
                    return self.fail(error.code, error.message)
                self.tell(dict(self.news, stale=True))  # it may well be working on it still
                time.sleep(AGAIN)
                continue
            except Exception as error:  # an answer nobody expected must not leave the job without an end
                print(f"job {self.id}: {type(error).__name__}: {error}", flush=True)
                return self.fail("upstream_error", f"{self.connection['name']}: an answer MoaWee does not understand")
            lost = None
            if news["status"] == "failed":
                self.fail("upstream_error", f"{self.connection['name']}: {news['error']}")
            elif news["status"] == "completed" and not news["outputs"]:
                self.fail("upstream_error", f"{self.connection['name']}: the job is done and gave no file")
            else:
                self.tell(news)
                if news["status"] not in DONE:
                    time.sleep(max(0, PACE - (time.monotonic() - asked)))

    def follow(self, after, wait):
        """(number, view) of the last news when it is newer than `after`; None when `wait` seconds bring nothing."""
        with self.changed:
            if self.changed.wait_for(lambda: self.number > after, wait):
                return self.number, self.view()

    def finish(self):
        """Waits for the end, and gives it; an end without a result is an error."""
        with self.changed:
            self.changed.wait_for(lambda: self.news["status"] in DONE)
        if self.news["status"] == "failed":
            raise Error(502, self.news["error"]["code"], self.news["error"]["message"], "upstream_error")
        if self.news["status"] == "cancelled":
            raise Error(409, "job_cancelled", "the job was cancelled")

    def cancel(self):
        """Stops it, here first: a program that cannot stop, or does not answer, finishes for nothing."""
        with self.changed:
            running = self.news["status"] not in DONE
            self.tell({"status": "cancelled"})
        if running:
            try:
                self.studio.cancel(self.relies, self.connection, self.reference)
            except Error as error:
                print(f"job {self.id}: not cancelled there: {error.message}", flush=True)

    def content(self, index, headers=None):
        """The open answer that holds one of its files, and what it is."""
        outputs = self.news.get("outputs") or ()
        if self.news["status"] not in DONE:
            raise Error(409, "job_not_finished", "the job is not finished: follow it, then fetch its file")
        if not 0 <= index < len(outputs):
            raise Error(404, "output_not_found", f"this job has no file {index}")
        return self.studio.content(self.relies, self.connection, outputs[index], headers or {}), outputs[index]


class Jobs:
    def __init__(self):
        self.lock, self.jobs = threading.Lock(), {}
        self.starting = 0

    def start(self, relies, studio, connection, channel, model, asked):
        with self.lock:
            now = time.time()
            self.jobs = {ident: job for ident, job in self.jobs.items() if not job.ended or now - job.ended < KEEP}
            if self.starting + sum(not job.ended for job in self.jobs.values()) >= OPEN:
                raise Error(429, "too_many_jobs", f"{OPEN} jobs are waiting or being made: let one finish")
            self.starting += 1  # the program is asked without the lock: it may take a minute
        try:
            job = Job(relies, studio, connection, channel, model, asked)
            with self.lock:
                self.jobs[job.id] = job
        finally:
            with self.lock:
                self.starting -= 1
        threading.Thread(target=job.run, daemon=True).start()
        return job

    def find(self, ident, channel=None):
        job = self.jobs.get(ident)
        if not job or channel not in (None, job.channel):
            raise Error(404, "job_not_found", f"no job « {ident} »: it was removed, or MoaWee restarted since")
        return job

    def remove(self, job):
        job.cancel()
        with self.lock:
            self.jobs.pop(job.id, None)
