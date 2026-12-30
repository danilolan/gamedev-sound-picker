"""Which game the Sound Picker works on, read from that game's devtools.json.

The project is the folder named by the environment variable GAME_PROJECT, else the first folder holding a
devtools.json going up from the current one, else going up from this tool, else
a folder beside this tool, else the
bundled example/. So the same tool serves any project.

Clip paths are "Assets/..." (inside the Unity project) or "Library/<name>/..." (a folder of sound packs outside it,
named in sound.libraries).
"""
import json
import os
from pathlib import Path

CONFIG_NAME = "devtools.json"


def find_project():
    named = os.environ.get("GAME_PROJECT")
    if named:
        return Path(named).resolve()
    for start in (Path.cwd(), Path(__file__).resolve().parent):
        for folder in (start, *start.parents):
            if (folder / CONFIG_NAME).is_file():
                return folder
    for folder in sorted(Path(__file__).resolve().parent.parent.iterdir()):
        if (folder / CONFIG_NAME).is_file():
            return folder
    return Path(__file__).resolve().parent / "example"      # nothing of yours found: the example project


ROOT = find_project()
CONFIG = json.loads((ROOT / CONFIG_NAME).read_text(encoding="utf-8"))
SOUND = CONFIG["sound"]
PROJECT = (ROOT / CONFIG.get("unityProject", ".")).resolve()          # the Unity project: holds Assets/
NEEDS_DIR = ROOT / SOUND["needs"]
RECIPES_DIR = ROOT / SOUND["loopRecipes"]
GAME_AUDIO = SOUND["gameAudio"]
MADE_AUDIO = SOUND["madeLoops"]
USAGE_ROOT = SOUND.get("usageRoot", "Assets")
PORT = SOUND.get("port", 8794)
LIBRARIES = {name: Path(path) for name, path in SOUND.get("libraries", {}).items() if Path(path).is_dir()}
LIBRARY_PREFIX = "Library/"
IMPORTED = "Imported"         # the library of the sounds the owner brings in (imports.py): inside the repository
LIBRARIES[IMPORTED] = ROOT / SOUND.get("imports", "art/sounds")


def library_root(path):
    """(folder, path inside it) of a "Library/<name>/..." clip, or None."""
    parts = path.split("/", 2)
    if len(parts) == 3 and parts[0] == "Library" and parts[1] in LIBRARIES:
        return LIBRARIES[parts[1]], parts[2]
    return None


def resolve(root, path):
    """The file of a clip path in the Unity project `root` or in a library."""
    found = library_root(path)
    return found[0] / found[1] if found else Path(root) / path
