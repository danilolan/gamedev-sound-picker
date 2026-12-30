"""Tests of the Sound Picker server and the need writers (F-29 task 29-3).
python -m unittest discover -s tests"""
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import needs  # noqa: E402
import server  # noqa: E402
from test_catalog import hit, noise, write_wav  # noqa: E402
from test_needs import VALID  # noqa: E402

DOOR = "Assets/Pack/Doors/Door_Close-001.wav"
DOOR2 = "Assets/Pack/Doors/Door_Close-002.wav"


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = Path(cls.tmp.name)
        write_wav(root / DOOR, hit(0.5))
        write_wav(root / DOOR2, hit(0.5))
        write_wav(root / "Assets/Pack/Food/Eating.wav", hit(0.3))
        (root / "Assets/notes.txt").write_text("not audio", encoding="utf-8")
        (root / "secret.wav").write_bytes(b"RIFF outside Assets")
        cls.needs_dir = root / "Needs"
        cls.needs_dir.mkdir()
        server.STATE.update(repo=root, cache=root / "cache.json", needs_dir=cls.needs_dir, catalog=None)
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.base = f"http://127.0.0.1:{cls.httpd.server_address[1]}"
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.tmp.cleanup()

    def setUp(self):
        for f in self.needs_dir.glob("*.json"):
            f.unlink()
        need = json.loads(json.dumps(VALID))
        need["candidates"] = [{"clip": DOOR, "why": "a test"}]
        need["now"] = {"state": "silent", "clips": []}
        needs.save(need, self.needs_dir)

    def get(self, path, headers=None):
        req = urllib.request.Request(self.base + path, headers=headers or {})
        with urllib.request.urlopen(req) as r:
            return r.status, dict(r.headers), r.read()

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def status_of(self, path):
        try:
            return self.get(path)[0]
        except urllib.error.HTTPError as e:
            return e.code

    def test_the_page_the_catalog_the_search_and_the_needs(self):
        status, headers, body = self.get("/")
        self.assertEqual(200, status)
        self.assertIn(b"Sound Picker", body)
        clips = json.loads(self.get("/api/catalog")[2])["clips"]
        self.assertEqual(3, len(clips))
        self.assertIn("env", clips[0])
        self.assertEqual([DOOR, DOOR2], json.loads(self.get("/api/search?q=door&limit=0")[2]))
        self.assertEqual([DOOR], json.loads(self.get("/api/search?q=door&families=1")[2]))
        self.assertEqual(2, len(json.loads(self.get("/api/search?folder=Pack/Doors")[2])))
        loaded = json.loads(self.get("/api/needs")[2])
        self.assertEqual(["cook.stir"], [n["id"] for n in loaded])
        self.assertEqual([], loaded[0]["errors"])

    def test_audio_is_served_in_ranges_and_only_from_assets(self):
        full = (Path(self.tmp.name) / DOOR).read_bytes()
        status, headers, body = self.get("/audio?path=" + urllib.request.quote(DOOR))
        self.assertEqual((200, full), (status, body))
        status, headers, body = self.get("/audio?path=" + urllib.request.quote(DOOR), {"Range": "bytes=10-19"})
        self.assertEqual(206, status)
        self.assertEqual(full[10:20], body)
        self.assertEqual(f"bytes 10-19/{len(full)}", headers["Content-Range"])
        for bad in ("Assets/../secret.wav", "secret.wav", "Assets/notes.txt", "Assets/Pack/none.wav", "/etc/x.wav"):
            self.assertEqual(404, self.status_of("/audio?path=" + urllib.request.quote(bad)), bad)
        self.assertEqual(404, self.status_of("/../server.py"))

    def test_a_pick_is_written_cleared_and_keeps_a_chats_edit(self):
        status, need = self.post("/api/pick", {"id": "cook.stir", "clips": [DOOR, DOOR2], "volumeDb": -4.5,
                                               "loop": True, "note": "the softer ones"})
        self.assertEqual(200, status)
        on_disk = json.loads((self.needs_dir / "cook.stir.json").read_text(encoding="utf-8"))
        self.assertEqual("picked", on_disk["status"])
        self.assertEqual([DOOR, DOOR2], on_disk["pick"]["clips"])
        self.assertEqual(-4.5, on_disk["pick"]["volumeDb"])
        self.assertTrue(on_disk["pick"]["loop"])
        self.assertEqual([], needs.validate(on_disk, "cook.stir"))

        on_disk["candidates"].append({"clip": DOOR2, "why": "added by a chat meanwhile"})
        needs.save(on_disk, self.needs_dir)
        self.post("/api/pick", {"id": "cook.stir", "clips": [DOOR]})
        again = json.loads((self.needs_dir / "cook.stir.json").read_text(encoding="utf-8"))
        self.assertEqual(2, len(again["candidates"]))
        self.assertEqual([DOOR], again["pick"]["clips"])

        needs.set_status("cook.stir", "applied", self.needs_dir)
        self.assertEqual("picked", self.post("/api/pick", {"id": "cook.stir", "clips": [DOOR2]})[1]["status"])
        self.post("/api/pick", {"id": "cook.stir", "clips": []})
        cleared = json.loads((self.needs_dir / "cook.stir.json").read_text(encoding="utf-8"))
        self.assertEqual(("open", None), (cleared["status"], cleared["pick"]))

    def test_bad_picks_are_refused_and_nothing_is_written(self):
        before = (self.needs_dir / "cook.stir.json").read_text(encoding="utf-8")
        self.assertEqual(400, self.post("/api/pick", {"id": "cook.stir", "clips": ["Assets/Pack/none.wav"]})[0])
        self.assertEqual(400, self.post("/api/pick", {"id": "cook.stir", "clips": [DOOR], "volumeDb": 99})[0])
        self.assertEqual(400, self.post("/api/pick", {"id": "no.such", "clips": [DOOR]})[0])
        self.assertEqual(400, self.post("/api/pick", {"id": "cook.stir", "clips": [DOOR], "volumeDb": None})[0])
        self.assertEqual(400, self.post("/api/pick", {"clips": [DOOR]})[0])
        self.assertEqual(before, (self.needs_dir / "cook.stir.json").read_text(encoding="utf-8"))

    def test_loops_are_suggested_rendered_and_saved_into_the_game(self):
        bed = "Assets/Pack/Kitchen/Bed.wav"
        write_wav(Path(self.tmp.name) / bed, noise(4.0))
        server.STATE["catalog"] = None
        q = "path=" + urllib.request.quote(bed)
        suggestion = json.loads(self.get("/api/loop/suggest?" + q)[2])
        self.assertTrue(suggestion["candidates"])
        status, headers, body = self.get(f"/api/loop/render?{q}&start=1.0&end=3.0&xfade=0.3")
        self.assertEqual((200, b"RIFF"), (status, body[:4]))
        info = json.loads(headers["X-Loop"])
        self.assertEqual("before", info["side"])
        self.assertTrue(info["canStart"])
        self.assertIn(info["seam"]["grade"], ("good", "fair", "poor"))
        self.assertEqual(404, self.status_of("/api/loop/render?path=secret.wav&start=0&end=1"))
        self.assertEqual(400, self.status_of(f"/api/loop/render?{q}&start=1.0&end=1.1"))
        save = {"path": bed, "start": 1.0, "end": 3.0, "xfade": 0.3, "name": "KitchenBed"}
        self.assertEqual("KitchenBed_Loop-1", json.loads(self.get("/api/loop/name?base=KitchenBed")[2])["name"])
        status, saved = self.post("/api/loop/save", save)
        self.assertEqual(200, status)
        self.assertTrue((Path(self.tmp.name) / saved["loop"]).is_file())
        self.assertIn(saved["loop"], [c["path"] for c in json.loads(self.get("/api/catalog")[2])["clips"]])
        status, refused = self.post("/api/loop/save", save)
        self.assertEqual((409, True), (status, refused["exists"]))
        status, with_start = self.post("/api/loop/save", dict(save, overwrite=True, withStart=True))
        self.assertEqual(200, status)
        self.assertTrue((Path(self.tmp.name) / with_start["startClip"]).is_file())
        status, need = self.post("/api/pick", {"id": "cook.stir", "clips": [saved["loop"]], "loop": True,
                                               "startClips": [with_start["startClip"]]})
        self.assertEqual((200, [with_start["startClip"]]), (status, need["pick"]["startClips"]))
        self.assertEqual(400, self.post("/api/pick", {"id": "cook.stir", "clips": [saved["loop"]], "loop": False,
                                                      "startClips": [with_start["startClip"]]})[0])
        (Path(self.tmp.name) / with_start["startClip"]).unlink()
        (Path(self.tmp.name) / saved["loop"]).unlink()
        (Path(self.tmp.name) / bed).unlink()
        server.STATE["catalog"] = None

    def test_the_owner_adds_needs_with_unique_ids(self):
        status, first = self.post("/api/need", {"title": "Opening a crate!", "area": "Door", "kind": "action",
                                                "note": "silent in the playtest"})
        self.assertEqual(200, status)
        self.assertEqual("door.opening-a-crate", first["id"])
        self.assertEqual([{"by": "owner", "ref": "silent in the playtest"}], first["origin"])
        _, second = self.post("/api/need", {"title": "Opening a crate", "area": "door", "kind": "action"})
        self.assertEqual("door.opening-a-crate-2", second["id"])
        self.assertEqual({}, {k: v for k, v in needs.check_dir(self.needs_dir).items() if v})
        long_title = "Opening a very heavy oak crate that was nailed shut by somebody long ago"
        ids = [self.post("/api/need", {"title": long_title, "area": "door", "kind": "action"})[1]["id"] for _ in range(3)]
        self.assertEqual(3, len(set(ids)))
        self.assertTrue(ids[1].endswith("-2") and ids[2].endswith("-3"))
        self.assertEqual(400, self.post("/api/need", {"title": "", "area": "door", "kind": "action"})[0])
        self.assertEqual(400, self.post("/api/need", {"title": "x", "area": "door", "kind": "noise"})[0])


if __name__ == "__main__":
    unittest.main()
