"""The whole app in test mode: upload -> worker -> review -> edit -> new render. Needs ffmpeg."""
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

TEMP = tempfile.mkdtemp()
os.environ.update(DATA_DIR=TEMP, MOCK_AI="1", LOCAL_MODE="1")

from fastapi.testclient import TestClient  # noqa: E402

from app import auth, db, web, worker  # noqa: E402
from clipper import media  # noqa: E402


def drain():
    while worker.run_once():
        pass


def clip(cid):
    with db.conn() as c:
        return c.execute("SELECT * FROM clips WHERE id=?", (cid,)).fetchone()


class AppTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.http = TestClient(web.app)
        cls.sample = Path(TEMP) / "sample.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=40", "-f", "lavfi",
                        "-i", "sine=f=300:d=40", "-shortest", "-pix_fmt", "yuv420p", str(cls.sample)], check=True)
        with open(cls.sample, "rb") as f:
            cls.http.post("/videos", files={"file": ("sample.mp4", f, "video/mp4")})
        drain()

    def form(self, cid, **changes):
        c = clip(cid)
        parts = json.loads(c["parts"])
        return {"title": c["title"], "start": parts[0][0], "end": parts[-1][1],
                "srt": web.to_srt(json.loads(c["cues"])), **changes}

    def test_upload_becomes_a_vertical_clip(self):
        c = clip(1)
        self.assertEqual(c["render_status"], "ready", c["render_error"])
        size = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=width,height",
                               "-of", "csv=p=0", c["file"]], capture_output=True, text=True).stdout.strip()
        self.assertEqual(size, "1080,1920")
        length = sum(b - a for a, b in json.loads(c["parts"]))
        self.assertAlmostEqual(media.duration(c["file"]), length, delta=.2)

    def test_pages_open(self):
        for url in ("/", "/clips", "/clips/1", "/clips/1/frame.jpg", "/media/1", "/settings", "/logs"):
            self.assertEqual(self.http.get(url).status_code, 200, url)

    def test_edit_renders_a_new_revision_and_same_form_does_not(self):
        before = clip(1)["revision"]
        self.http.post("/clips/1/edit", data=self.form(1))
        self.assertEqual(clip(1)["revision"], before)
        self.http.post("/clips/1/edit", data=self.form(1, title="A better title"))
        self.assertEqual(clip(1)["render_status"], "queued")
        drain()
        self.assertEqual((clip(1)["revision"], clip(1)["render_status"]), (before + 1, "ready"))

    def test_edit_during_render_is_not_lost(self):
        self.http.post("/clips/1/edit", data=self.form(1, title="First edit"))
        job = worker.next_job("clips", "render_status", "rendering", "id")
        self.http.post("/clips/1/edit", data=self.form(1, title="Second edit"))
        worker.render_clip(job)                         # the old render finishes late
        self.assertEqual(clip(1)["render_status"], "queued")
        drain()
        self.assertTrue(clip(1)["file"].endswith(f"r{clip(1)['revision']}.mp4"))

    def test_bad_edges_show_a_message(self):
        self.assertIn("The edges must be", self.http.post("/clips/1/edit", data=self.form(1, end=9999)).text)

    def test_broken_file_fails_with_a_reason_and_queue_goes_on(self):
        self.http.post("/videos", files={"file": ("bad.mp4", b"not a video", "video/mp4")})
        drain()
        with db.conn() as c:
            row = c.execute("SELECT * FROM videos ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual((row["status"], row["error"]), ("failed", "The file has no video track"))

    def test_other_sites_cannot_send_forms(self):
        r = self.http.post("/videos", data={"url": "https://example.com/v"}, headers={"origin": "https://evil.example"})
        self.assertEqual(r.status_code, 403)

    def test_login_is_required_outside_local_mode(self):
        users = {"CLIPDESK_USERS": "anna:" + auth.hash_password("test-only")}
        with patch.object(web, "LOCAL_MODE", False), patch.dict(os.environ, users), patch.object(web.time, "sleep"):
            http = TestClient(web.app)
            self.assertEqual(http.get("/", follow_redirects=False).headers["location"], "/login")
            self.assertEqual(http.post("/login", data={"name": "anna", "password": "no"}).status_code, 401)
            http.post("/login", data={"name": "anna", "password": "test-only"})
            self.assertEqual(http.get("/", follow_redirects=False).status_code, 200)
