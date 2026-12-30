"""Tests of the sound need format (F-29 task 29-1).  python -m unittest discover -s tests"""
import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import needs  # noqa: E402

CLIP = "Assets/Game/Sound/Audio/Sfx/Cooking/Egg_Whisking_Loop_Soft.wav"

VALID = {
    "id": "cook.stir",
    "title": "Stirring a pot",
    "area": "cook",
    "kind": "action",
    "moment": "looping while held",
    "shape": "loop",
    "where": ["the local player"],
    "hook": "Audio/Events/Stir.asset",
    "now": {"state": "stand-in", "clips": [CLIP]},
    "origin": [{"by": "audit", "ref": "BOARD D-80"}],
    "status": "open",
    "candidates": [{"clip": CLIP, "why": "the stand-in", "family": False}],
    "pick": None,
}

PICK = {"clips": [CLIP], "volumeDb": -3, "loop": True, "note": "", "pickedAt": "2026-11-02T15:00:00"}


def broken(**changes):
    need = copy.deepcopy(VALID)
    need.update(changes)
    return need


class NeedFormatTests(unittest.TestCase):
    def test_the_repository_needs_are_valid(self):
        results = needs.check_dir()
        self.assertIsNotNone(results)  # a new project has no needs yet
        self.assertEqual({}, {name: errors for name, errors in results.items() if errors})

    def test_a_valid_need_has_no_errors_and_a_picked_one_neither(self):
        self.assertEqual([], needs.validate(VALID, "cook.stir"))
        self.assertEqual([], needs.validate(broken(status="picked", pick=PICK), "cook.stir"))

    def test_each_broken_need_is_reported(self):
        cases = {
            "file name": (VALID, "cook.stirring"),
            "id shape": (broken(id="Cook Stir"), None),
            "id outside its area": (broken(id="food.stir"), None),
            "kind": (broken(kind="noise"), None),
            "unknown field": (broken(colour="red"), None),
            "missing field": ({k: v for k, v in VALID.items() if k != "hook"}, None),
            "silent with clips": (broken(now={"state": "silent", "clips": [CLIP]}), None),
            "stand-in without clips": (broken(now={"state": "stand-in", "clips": []}), None),
            "windows path": (broken(candidates=[{"clip": CLIP.replace("/", "\\"), "why": "x"}]), None),
            "not audio": (broken(candidates=[{"clip": "Assets/a.png", "why": "x"}]), None),
            "no reason": (broken(candidates=[{"clip": CLIP, "why": ""}]), None),
            "twice": (broken(candidates=[{"clip": CLIP, "why": "a"}, {"clip": CLIP, "why": "b"}]), None),
            "origin by": (broken(origin=[{"by": "someone", "ref": "x"}]), None),
            "no where": (broken(where=[]), None),
            "picked without pick": (broken(status="picked"), None),
            "open with pick": (broken(pick=PICK), None),
            "volume out of range": (broken(status="picked", pick=dict(PICK, volumeDb=40)), None),
            "bad date": (broken(status="picked", pick=dict(PICK, pickedAt="yesterday")), None),
            "empty pick": (broken(status="picked", pick=dict(PICK, clips=[])), None),
        }
        for name, (need, stem) in cases.items():
            with self.subTest(name):
                self.assertNotEqual([], needs.validate(need, stem), name)

    def test_check_fails_on_a_folder_with_a_broken_need_and_unreadable_json(self):
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "cook.stir.json").write_text(json.dumps(VALID), encoding="utf-8")
            Path(folder, "food.eat.json").write_text(json.dumps(broken(id="food.eat", area="food", kind="?")),
                                                     encoding="utf-8")
            Path(folder, "food.drink.json").write_text("{ not json", encoding="utf-8")
            Path(folder, "README.md").write_text("skipped", encoding="utf-8")
            results = needs.check_dir(folder)
            self.assertEqual(["cook.stir.json", "food.drink.json", "food.eat.json"], sorted(results))
            self.assertEqual([], results["cook.stir.json"])
            self.assertTrue(results["food.eat.json"])
            self.assertTrue(results["food.drink.json"])
            self.assertEqual(1, needs.main(["check", folder]))
            Path(folder, "food.eat.json").unlink()
            Path(folder, "food.drink.json").unlink()
            self.assertEqual(0, needs.main(["check", folder]))

    def test_a_chat_moves_a_picked_need_to_applied_then_done_and_never_skips(self):
        with tempfile.TemporaryDirectory() as folder:
            needs.save(VALID, folder)
            with self.assertRaises(needs.NeedError):
                needs.set_status("cook.stir", "applied", folder)          # open: nothing picked to apply
            with self.assertRaises(needs.NeedError):
                needs.set_status("cook.stir", "picked", folder)           # the Picker's move, not a chat's
            needs.save(broken(status="picked", pick=PICK), folder)
            self.assertEqual("applied", needs.set_status("cook.stir", "applied", folder)["status"])
            self.assertEqual("done", needs.set_status("cook.stir", "done", folder)["status"])
            opened = needs.set_status("cook.stir", "open", folder)
            self.assertEqual(("open", None), (opened["status"], opened["pick"]))
            self.assertEqual("parked", needs.set_status("cook.stir", "parked", folder)["status"])
            with self.assertRaises(needs.NeedError):
                needs.set_status("no.such", "parked", folder)

    def test_start_clips_belong_to_a_loop(self):
        good = dict(PICK, startClips=[CLIP], loop=True)
        self.assertEqual([], needs.validate(broken(status="picked", pick=good), "cook.stir"))
        self.assertTrue(needs.validate(broken(status="picked", pick=dict(good, loop=False)), "cook.stir"))
        self.assertTrue(needs.validate(broken(status="picked", pick=dict(good, startClips="x.wav")), "cook.stir"))
        with tempfile.TemporaryDirectory() as folder:
            needs.save(VALID, folder)
            need = needs.set_pick("cook.stir", [CLIP], 0, True, directory=folder, start_clips=[CLIP])
            self.assertEqual([CLIP], need["pick"]["startClips"])
            self.assertNotIn("startClips", needs.set_pick("cook.stir", [CLIP], 0, True, directory=folder)["pick"])

    def test_check_files_reports_a_clip_missing_on_this_machine(self):
        need = broken(candidates=[{"clip": "Assets/Nowhere/none.wav", "why": "x"}])
        self.assertEqual([], needs.validate(need, "cook.stir"))
        self.assertTrue(needs.validate(need, "cook.stir", check_files=True))


if __name__ == "__main__":
    unittest.main()
