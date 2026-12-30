"""Tests of the loop maker (F-29).  python -m unittest discover -s tests"""
import json
import math
import random
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import loops  # noqa: E402
from test_catalog import RATE, hit, noise, write_wav  # noqa: E402


def with_attack(seconds, attack=0.3):
    """A loud hit, then a steady bed: the attack must stay out of the loop."""
    rnd = random.Random(5)
    out = []
    for i in range(int(seconds * RATE)):
        t = i / RATE
        bed = 0.25 * (rnd.random() * 2 - 1)
        out.append(bed * (4.0 if t < attack else 1.0) * (t / 0.01 if t < 0.01 else 1.0))
    return out


class LoopTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def wav(self, name, frames, **kw):
        path = self.root / "Assets" / "Pack" / name
        write_wav(path, frames, **kw)
        return path

    def test_the_end_flows_into_the_start_sample_for_sample(self):
        for bits, channels in ((16, 1), (24, 2)):
            with self.subTest(bits=bits):
                src = loops.Wav.read(self.wav(f"bed{bits}.wav", noise(3.0), bits=bits, channels=channels))
                loop, points = loops.make_loop(src, 1.0, 2.5, 0.3, snap=False)
                self.assertEqual(("before", int(1.5 * RATE)), (points["side"], loop.frames))
                lsb = 1.0 / (1 << (bits - 1))
                first, before_start = loop.decode(0, 1), src.decode(int(1.0 * RATE) - 1, 2)
                last = loop.decode(loop.frames - 1, 1)
                for c in range(channels):
                    self.assertAlmostEqual(before_start[c][1], first[c][0], delta=lsb)    # the loop starts at the start
                    self.assertAlmostEqual(before_start[c][0], last[c][0], delta=lsb)      # and ends on the frame before it
                # outside the crossfade the loop is the source untouched
                self.assertEqual(src.slice(int(1.0 * RATE), int(2.0 * RATE)), loop.slice(0, int(1.0 * RATE)))

    def test_with_no_room_before_the_start_the_head_blends_with_what_follows_the_end(self):
        src = loops.Wav.read(self.wav("bed.wav", noise(3.0)))
        loop, points = loops.make_loop(src, 0.05, 2.0, 0.3, snap=False)
        self.assertEqual("after", points["side"])
        start, xfade, end = int(round(0.05 * RATE)), int(round(0.3 * RATE)), int(round(2.0 * RATE))
        self.assertEqual(src.slice(start + xfade, end), loop.slice(xfade, loop.frames))

    def test_cuts_snap_to_a_zero_crossing_and_a_wav_survives_a_round_trip(self):
        tone = [0.5 * math.sin(2 * math.pi * 100 * i / RATE) for i in range(RATE)]   # crosses zero every 5 ms
        src = loops.Wav.read(self.wav("tone.wav", tone, bits=24))
        at = loops.zero_crossing(src, int(0.1023 * RATE), int(0.004 * RATE))
        self.assertLess(abs(src.decode(at, 1)[0][0]), 0.01)
        (self.root / "Assets/Pack/copy.wav").write_bytes(src.to_bytes())
        again = loops.Wav.read(self.root / "Assets/Pack/copy.wav")
        self.assertEqual((src.rate, src.channels, src.bits, src.data), (again.rate, again.channels, again.bits, again.data))

    def test_suggest_skips_the_attack_and_grades_a_steady_bed_good(self):
        s = loops.suggest(self.wav("attack.wav", with_attack(5.0)))
        self.assertTrue(s["candidates"])
        best = s["candidates"][0]
        self.assertGreaterEqual(best["start"], 0.3)
        self.assertEqual("good", best["grade"])
        self.assertGreaterEqual(best["end"] - best["start"], 2.0)          # half of what can loop, at least
        self.assertEqual("", s["advice"])

    def test_strokes_with_silence_are_advised_as_variations(self):
        strokes = [sum(v) for v in zip(*(hit(4.0, start=0.2 + 0.6 * k, decay=0.03) for k in range(6)))]
        s = loops.suggest(self.wav("strokes.wav", strokes))
        self.assertGreaterEqual(s["strokes"], 5)
        self.assertIn("variations", s["advice"])

    def test_save_writes_the_loop_and_its_recipe_and_never_overwrites_unasked(self):
        self.wav("bed.wav", noise(3.0))
        recipe = loops.save("Assets/Pack/bed.wav", 1.0, 2.5, 0.3, "pan fry", project=self.root, now="2026-11-02T12:00:00")
        self.assertEqual(f"{loops.MADE_DIR}/pan_fry_Loop.wav", recipe["loop"])
        made = loops.Wav.read(self.root / recipe["loop"])
        self.assertAlmostEqual(1.5, made.frames / made.rate, delta=0.01)
        on_disk = json.loads((self.root / "docs/audio/loops/pan_fry_Loop.json").read_text(encoding="utf-8"))
        self.assertEqual("Assets/Pack/bed.wav", on_disk["source"])
        self.assertIn(on_disk["seam"]["grade"], ("good", "fair", "poor"))
        with self.assertRaises(FileExistsError):
            loops.save("Assets/Pack/bed.wav", 1.0, 2.0, 0.3, "pan_fry_Loop", project=self.root)
        again = loops.save("Assets/Pack/bed.wav", 1.0, 2.0, 0.3, "pan_fry_Loop", overwrite=True, project=self.root)
        self.assertAlmostEqual(1.0, again["seconds"], delta=0.01)
        with self.assertRaises(ValueError):
            loops.save("Assets/Pack/bed.wav", 1.0, 2.0, 0.3, "  ", project=self.root)
        with self.assertRaises(ValueError):
            loops.save("Assets/Pack/bed.wav", 1.0, 1.1, 0.3, "short", project=self.root)

    def test_the_loops_of_one_sound_are_numbered_variations_of_one_family(self):
        self.wav("fry.wav", noise(3.0))
        self.assertEqual("CookFryPan_Loop-1", loops.next_loop_name("CookFryPan", self.root))
        names = []
        for _ in range(3):
            name = loops.next_loop_name("CookFryPan", self.root)
            names.append(loops.save("Assets/Pack/fry.wav", 0.8, 2.5, 0.3, name, project=self.root)["loop"])
        self.assertEqual([f"{loops.MADE_DIR}/CookFryPan_Loop-{n}.wav" for n in (1, 2, 3)], names)
        self.assertEqual("CookFryPan_Loop-4", loops.next_loop_name("CookFryPan_Loop-2", self.root))
        self.assertEqual("CookFryPan_Loop-3", loops.loop_name("Cook Fry Pan_Loop-3".replace(" ", "")))
        rows = loops.catalog.build(self.root, self.root / "cache.json", workers=1, log=lambda *_: None)["clips"]
        made = [r for r in rows if r["path"].startswith(loops.MADE_DIR)]
        self.assertEqual({3}, {r["familySize"] for r in made})                 # F adds all three

    def test_the_start_saved_with_a_loop_ends_on_the_frame_before_the_loops_first(self):
        self.wav("fry.wav", with_attack(4.0))
        recipe = loops.save("Assets/Pack/fry.wav", 1.0, 3.0, 0.3, "CookFryPan_Loop-2", project=self.root, with_start=True)
        self.assertEqual(f"{loops.MADE_DIR}/CookFryPan_Start-2.wav", recipe["startClip"])
        start = loops.Wav.read(self.root / recipe["startClip"])
        loop = loops.Wav.read(self.root / recipe["loop"])
        src = loops.Wav.read(self.root / "Assets/Pack/fry.wav")
        cut = recipe["startFrame"]
        self.assertEqual(cut, start.frames)
        self.assertEqual(src.slice(0, cut), start.data)                        # the start is the source up to the loop
        self.assertEqual(src.slice(cut, cut + 100), loop.slice(0, 100))        # and the loop goes on from there
        self.assertEqual("CookFryPan_Start", loops.start_name("CookFryPan_Loop"))
        with self.assertRaises(FileExistsError):
            loops.save("Assets/Pack/fry.wav", 1.0, 3.0, 0.3, "CookFryPan_Loop-2", project=self.root, with_start=True)

    def test_no_start_when_the_loop_has_no_sound_before_it(self):
        self.wav("fry.wav", noise(3.0))
        with self.assertRaises(ValueError):
            loops.save("Assets/Pack/fry.wav", 0.02, 2.0, 0.3, "Early", project=self.root, with_start=True)
        self.assertIsNone(loops.save("Assets/Pack/fry.wav", 0.02, 2.0, 0.3, "Early", project=self.root)["startClip"])


if __name__ == "__main__":
    unittest.main()
