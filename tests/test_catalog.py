"""Tests of the clip catalog (F-29 task 29-2).  python -m unittest discover -s tests"""
import math
import random
import struct
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import catalog  # noqa: E402

RATE = 44100


def write_wav(path, frames, channels=1, bits=16, float32=False):
    """frames: a list of floats in -1..1 (the same on every channel)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    width = 4 if float32 else bits // 8
    data = bytearray()
    for v in frames:
        for _ in range(channels):
            if float32:
                data += struct.pack("<f", v)
            else:
                full = int(max(-1.0, min(1.0, v)) * (2 ** (bits - 1) - 1))
                data += full.to_bytes(width, "little", signed=True)
    fmt = struct.pack("<HHIIHH", 3 if float32 else 1, channels, RATE, RATE * width * channels, width * channels,
                      32 if float32 else bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(data)) + bytes(data)
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def sine(seconds, amplitude=0.5, hz=220.0):
    return [amplitude * math.sin(2 * math.pi * hz * i / RATE) for i in range(int(seconds * RATE))]


def hit(seconds, start=0.0, decay=0.08):
    """A noise burst decaying from `start`."""
    rnd = random.Random(1)
    out = []
    for i in range(int(seconds * RATE)):
        t = i / RATE - start
        out.append(0.0 if t < 0 else 0.8 * math.exp(-t / decay) * (rnd.random() * 2 - 1))
    return out


def noise(seconds, amplitude=0.3):
    rnd = random.Random(2)
    return [amplitude * (rnd.random() * 2 - 1) for _ in range(int(seconds * RATE))]


def describe(folder, rel):
    return catalog.describe(folder, rel)


class ReadingTests(unittest.TestCase):
    def test_levels_and_length_for_16_24_bit_and_float(self):
        with tempfile.TemporaryDirectory() as root:
            for name, kwargs in (("a16", {}), ("a24", {"bits": 24, "channels": 2}), ("af", {"float32": True})):
                rel = f"Assets/Pack/{name}.wav"
                write_wav(Path(root, rel), sine(1.0), **kwargs)
                row = describe(root, rel)
                with self.subTest(name):
                    self.assertNotIn("error", row)
                    self.assertAlmostEqual(1.0, row["seconds"], places=2)
                    self.assertAlmostEqual(-6.0, row["peakDb"], delta=0.6)      # 0.5 of full scale
                    self.assertAlmostEqual(-9.0, row["rmsDb"], delta=0.6)       # a sine's RMS is 3 dB under its peak
                    self.assertEqual("one-shot", row["shape"])                # 1 s: too short for a loop

    def test_a_broken_file_is_reported_not_raised(self):
        with tempfile.TemporaryDirectory() as root:
            Path(root, "Assets/Pack").mkdir(parents=True)
            Path(root, "Assets/Pack/bad.wav").write_bytes(b"not a wave")
            self.assertIn("error", describe(root, "Assets/Pack/bad.wav"))


class EnvelopeTests(unittest.TestCase):
    def test_a_hit_is_a_one_shot_with_one_onset_and_a_tail(self):
        with tempfile.TemporaryDirectory() as root:
            write_wav(Path(root, "Assets/P/hit.wav"), hit(0.6, start=0.1))
            row = describe(root, "Assets/P/hit.wav")
            self.assertEqual("one-shot", row["shape"])
            self.assertEqual(1, row["onsets"])
            self.assertAlmostEqual(0.1, row["leadS"], delta=0.03)
            self.assertLessEqual(row["attackS"], 0.04)
            self.assertGreater(row["tailS"], 0.1)
            self.assertFalse(row["steady"])

    def test_four_strokes_count_four_onsets(self):
        with tempfile.TemporaryDirectory() as root:
            strokes = [sum(v) for v in zip(*(hit(1.4, start=0.1 + 0.3 * k, decay=0.04) for k in range(4)))]
            write_wav(Path(root, "Assets/P/strokes.wav"), strokes)
            self.assertEqual(4, describe(root, "Assets/P/strokes.wav")["onsets"])

    def test_a_steady_bed_is_a_loop_and_a_named_loop_too(self):
        with tempfile.TemporaryDirectory() as root:
            write_wav(Path(root, "Assets/P/bed.wav"), noise(4.0))
            write_wav(Path(root, "Assets/P/Short_Loop.wav"), hit(0.5))
            write_wav(Path(root, "Assets/P/phrase.wav"), hit(7.0, decay=1.5))
            bed = describe(root, "Assets/P/bed.wav")
            self.assertTrue(bed["steady"])
            self.assertEqual("loop", bed["shape"])
            self.assertEqual("loop", describe(root, "Assets/P/Short_Loop.wav")["shape"])
            self.assertEqual("long", describe(root, "Assets/P/phrase.wav")["shape"])


class NameTests(unittest.TestCase):
    def test_family_bases(self):
        cases = {"Door_Close-003": "Door_Close", "Food Eat 01": "Food Eat", "Door Close 6-1": "Door Close 6",
                 "UI_Rpg_Eat_02": "UI_Rpg_Eat", "Eating": "Eating", "Knap (2)": "Knap", "123": "123"}
        for stem, base in cases.items():
            self.assertEqual(base, catalog.family_base(stem), stem)

    def test_tokens_split_camel_case_and_drop_numbers(self):
        self.assertEqual(["frozen", "meat", "cutting"], catalog.tokens("FrozenMeat_Cutting-002"))
        self.assertEqual(["food", "eat"], catalog.tokens("Food Eat 01"))


class BuildAndSearchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = self.root = Path(self.tmp.name)
        write_wav(root / "Assets/PackA/Doors/Door_Close-001.wav", hit(0.5))
        write_wav(root / "Assets/PackA/Doors/Door_Close-002.wav", hit(0.5, decay=0.05))
        write_wav(root / "Assets/PackA/Doors/Door_Open_Creak.wav", hit(0.9, decay=0.3))
        write_wav(root / "Assets/PackA/Kitchen/Pot_Boil_Loop.wav", noise(3.0))
        write_wav(root / "Assets/PackB/Food/Eating_Bite.wav", hit(0.4))
        write_wav(root / "Assets/PackB/Food/Eating_Bell.wav", hit(0.4))
        # the game's copy of Door_Close-001, used by a sound event
        write_wav(root / "Assets/Game/Sound/Audio/Sfx/Doors/Door_Close-001.wav", hit(0.5))
        guid = "0123456789abcdef0123456789abcdef"
        (root / "Assets/Game/Sound/Audio/Sfx/Doors/Door_Close-001.wav.meta").write_text(
            f"fileFormatVersion: 2\nguid: {guid}\n", encoding="utf-8")
        event = root / "Assets/Game/Audio/Events/DoorClose.asset"
        event.parent.mkdir(parents=True)
        event.write_text(f"  clips:\n  - {{fileID: 8300000, guid: {guid}, type: 3}}\n", encoding="utf-8")
        self.cache = root / "cache.json"
        self.logs = []
        self.cat = catalog.build(root, self.cache, workers=1, log=self.logs.append)

    def tearDown(self):
        self.tmp.cleanup()

    def row(self, path):
        return next(r for r in self.cat["clips"] if r["path"] == path)

    def test_every_clip_is_catalogued_with_families_and_usage(self):
        self.assertEqual(7, len(self.cat["clips"]))
        pack = self.row("Assets/PackA/Doors/Door_Close-001.wav")
        copy = self.row("Assets/Game/Sound/Audio/Sfx/Doors/Door_Close-001.wav")
        self.assertEqual(2, pack["familySize"])
        self.assertEqual("PackA", pack["pack"])
        self.assertEqual(["Assets/Game/Audio/Events/DoorClose.asset"], copy["usedBy"])
        self.assertEqual(pack["path"], copy["copyOf"])
        self.assertEqual([copy["path"]], pack["copies"])
        self.assertTrue(pack["used"])
        self.assertFalse(self.row("Assets/PackA/Doors/Door_Close-002.wav")["used"])

    def test_the_games_copies_are_not_listed_but_made_loops_are(self):
        self.assertFalse(catalog.listed({"path": "Assets/Game/Sound/Audio/Sfx/Doors/Door_Close-001.wav"}))
        self.assertFalse(catalog.listed({"path": "Assets/Game/Sound/Audio/Interface/Click.wav"}))
        self.assertTrue(catalog.listed({"path": "Assets/Game/Sound/Audio/Loops/Stir_Loop-1.wav"}))
        self.assertTrue(catalog.listed({"path": "Assets/Custom Sounds/Cooking/StewStir-001.wav"}))
        self.assertNotIn("Assets/Game/Sound/Audio/Sfx/Doors/Door_Close-001.wav",
                         [r["path"] for r in catalog.search(self.cat, "")])

    def test_a_second_build_analyses_only_what_changed(self):
        self.logs.clear()
        catalog.build(self.root, self.cache, workers=1, log=self.logs.append)
        self.assertIn("7 clips: 7 cached, 0 to analyse", self.logs[0])
        write_wav(self.root / "Assets/PackB/Food/Eating_Bite.wav", hit(0.6))
        self.logs.clear()
        catalog.build(self.root, self.cache, workers=1, log=self.logs.append)
        self.assertIn("7 clips: 6 cached, 1 to analyse", self.logs[0])

    def paths(self, query, **kw):
        return [r["path"].rsplit("/", 1)[1] for r in catalog.search(self.cat, query, **kw)]

    def test_search_words_exclusions_phrases_and_filters(self):
        self.assertEqual(["Eating_Bell.wav", "Eating_Bite.wav"], self.paths("eat"))      # 'eat' starts 'eating'
        self.assertEqual(["Eating_Bite.wav"], self.paths("eat -bell"))
        self.assertEqual(["Pot_Boil_Loop.wav"], self.paths("kitchen"))                   # a folder word
        self.assertEqual(["Pot_Boil_Loop.wav"], self.paths("", shape="loop"))
        self.assertEqual(["Door_Open_Creak.wav"], self.paths("door", min_s=0.8))
        self.assertNotIn("Door_Close-001.wav", self.paths("door close", unused=True))
        doors = self.paths('"door close"')
        self.assertEqual(2, len(doors))                                                  # the pack clips, not the copy
        self.assertEqual(1, len(self.paths('"door close"', families=True)))
        self.assertEqual([], self.paths("door bite"))


@unittest.skipUnless((catalog.REPO / "Assets/Survival Game Sounds - Lite Edition").is_dir(), "packs not imported")
class RealPacksTests(unittest.TestCase):
    def test_every_pack_clip_is_read_and_eating_is_found(self):
        with tempfile.TemporaryDirectory() as folder:
            cat = catalog.build(catalog.REPO, Path(folder, "catalog.json"), log=lambda *_: None)
        rows = cat["clips"]
        packs = [r for r in rows if not r["path"].startswith(catalog.GAME_AUDIO)]
        self.assertGreaterEqual(len(packs), 2527)
        self.assertEqual([], [r["path"] for r in rows if "error" in r])
        found = [r["name"] for r in catalog.search(cat, "food eat")]
        self.assertIn("Food Eat 01", found)


if __name__ == "__main__":
    unittest.main()
