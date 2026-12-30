"""Tests of the sounds brought in from Downloads.  python -m unittest discover -s tests"""
import json
import os
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import imports  # noqa: E402
import needs  # noqa: E402
import project  # noqa: E402
import server  # noqa: E402
from test_catalog import hit, write_wav  # noqa: E402
from test_needs import VALID  # noqa: E402

NAME = "Rope_on_wood_#2-17.wav"


class ImportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.downloads, self.made, self.needs_dir = root / "Downloads", root / "made", root / "Needs"
        self.needs_dir.mkdir()
        write_wav(self.downloads / NAME, hit(0.5))
        (self.downloads / "notes.txt").write_text("x", encoding="utf-8")
        write_wav(root / "secret.wav", hit(0.5))
        (root / "Assets").mkdir()
        need = json.loads(json.dumps(VALID))
        need.update(candidates=[], pick=None, status="open", now={"state": "silent", "clips": []})
        needs.save(need, self.needs_dir)
        for patch in (mock.patch.dict(project.LIBRARIES, {project.IMPORTED: self.made}),
                      mock.patch.dict(project.SOUND, {"downloads": str(self.downloads)}),
                      mock.patch.dict(server.STATE, dict(repo=root, cache=root / "cache.json",
                                                         needs_dir=self.needs_dir, catalog=None))):
            patch.start()
            self.addCleanup(patch.stop)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.base = f"http://127.0.0.1:{httpd.server_address[1]}"
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

    def call(self, path, data=None, kind="audio/wav"):
        req = urllib.request.Request(self.base + path, data, {"Content-Type": kind} if data is not None else {})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_only_recent_audio_is_listed(self):
        old = self.downloads / "old.wav"
        write_wav(old, hit(0.5))
        os.utime(old, (time.time() - 40 * 86400,) * 2)
        self.assertEqual([NAME], [f["name"] for f in json.loads(self.call("/api/downloads")[1])])

    def test_a_download_is_heard_but_nothing_outside_the_folder(self):
        quote = urllib.request.quote
        self.assertEqual(200, self.call("/audio?path=" + quote("Downloads/" + NAME, safe=""))[0])
        for bad in ("Downloads/../secret.wav", "Downloads/notes.txt", "Downloads/none.wav"):
            self.assertEqual(404, self.call("/audio?path=" + quote(bad, safe=""))[0], bad)

    def test_a_download_becomes_a_candidate_that_can_be_picked(self):
        data = (self.downloads / NAME).read_bytes()
        url = "/api/import?need=cook.stir&source=" + urllib.request.quote(NAME)
        clips = []
        for _ in range(2):
            status, body = self.call(url, data)
            self.assertEqual(200, status, body)
            clips.append(json.loads(body)["clip"])
        self.assertEqual(["Library/Imported/cook/Cook_Stir-1.wav", "Library/Imported/cook/Cook_Stir-2.wav"], clips)
        self.assertTrue((self.downloads / NAME).is_file())
        self.assertEqual(clips[::-1], [c["clip"] for c in needs.load(self.needs_dir / "cook.stir.json")[0]["candidates"]])
        rows = {c["path"]: c for c in json.loads(self.call("/api/catalog")[1])["clips"]}
        self.assertEqual((2, 2), tuple(rows[c]["familySize"] for c in clips))
        self.assertEqual(["cook.stir"] * 2, json.loads(self.call("/api/downloads")[1])[0]["usedFor"])
        pick = json.dumps({"id": "cook.stir", "clips": clips}).encode()
        self.assertEqual(200, self.call("/api/pick", pick, "application/json")[0])

    def test_a_bad_file_a_bad_need_or_another_type_leaves_nothing(self):
        data = (self.downloads / NAME).read_bytes()
        self.assertEqual(400, self.call("/api/import?need=cook.stir&source=a.wav", b"not a wav")[0])
        self.assertEqual(400, self.call("/api/import?need=../x&source=a.wav", data)[0])
        self.assertEqual(400, self.call("/api/import?need=cook.none&source=a.wav", data)[0])
        self.assertEqual(400, self.call("/api/import?need=cook.stir&source=a.wav", data, "text/plain")[0])
        self.assertEqual([], [f for f in self.made.rglob("*") if f.is_file()])


if __name__ == "__main__":
    unittest.main()
