"""Sound needs (F-29): the one definition of a need file in Docs/Audio/Needs/ and its check.

A need is one sound the game lacks or plays wrong. Every writer (a feature chat, new-interaction, bug-triage, the
audit, the Sound Picker) follows validate() below; Docs/Audio/Needs/README.md explains each field.

    python needs.py check            # every need in the game's Docs/Audio/Needs/
    python needs.py check --files    # also: every clip named exists on this machine
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

from project import LIBRARY_PREFIX, PROJECT, resolve
import project

REPO = PROJECT                # the game project (project.py)
NEEDS_DIR = project.NEEDS_DIR

ID_PATTERN = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*(\.[a-z0-9]+(-[a-z0-9]+)*)+$")
KINDS = ("action", "world", "ambience", "ui", "footstep")
NOW_STATES = ("silent", "stand-in", "wrong", "ok-but-review")
STATUSES = ("open", "picked", "applied", "done", "parked")
ORIGINS = ("audit", "coverage", "feature", "new-interaction", "bug-triage", "owner")
AUDIO_EXTENSIONS = (".wav", ".ogg", ".mp3")
VOLUME_DB_RANGE = (-24.0, 12.0)

FIELDS = ("id", "title", "area", "kind", "moment", "shape", "where", "hook", "now", "origin", "status",
          "candidates", "pick")
NOW_FIELDS = ("state", "clips")
ORIGIN_FIELDS = ("by", "ref")
CANDIDATE_FIELDS = ("clip", "why", "family")
PICK_FIELDS = ("clips", "startClips", "volumeDb", "loop", "note", "pickedAt")
USES_FILE = Path(__file__).resolve().parent / "ui" / "uses.json"
USE_FIELDS = ("group", "name", "uses")
USE_TODAY = ("script", "borrowed", "silent", "chosen")
PICKED_STATUSES = ("picked", "applied", "done")


def _text(value):
    return isinstance(value, str) and value.strip() != ""


def _keys(obj, allowed, required, where, errors):
    """Unknown keys are errors (a typo would silently drop a field) and so are missing required ones."""
    for key in obj:
        if key not in allowed:
            errors.append(f"{where}: unknown field '{key}'")
    for key in required:
        if key not in obj:
            errors.append(f"{where}: missing field '{key}'")


def _clip(path, where, errors, check_files):
    if not _text(path):
        errors.append(f"{where}: a clip must be a path")
        return
    if not path.startswith(("Assets/", LIBRARY_PREFIX)) or "\\" in path:
        errors.append(f"{where}: '{path}' must be relative to the project, start with Assets/ and use '/'")
    if not path.lower().endswith(AUDIO_EXTENSIONS):
        errors.append(f"{where}: '{path}' is not an audio file ({', '.join(AUDIO_EXTENSIONS)})")
    if check_files and not resolve(REPO, path).is_file():
        errors.append(f"{where}: '{path}' does not exist on this machine")


def validate(need, file_stem=None, check_files=False):
    """The errors of one need (empty when it is valid). file_stem: the file's name without .json, which must be the id."""
    if not isinstance(need, dict):
        return ["the file must hold one JSON object"]
    errors = []
    _keys(need, FIELDS, FIELDS, "need", errors)

    need_id = need.get("id")
    if not isinstance(need_id, str) or not ID_PATTERN.match(need_id):
        errors.append(f"id: '{need_id}' must be '<area>.<what>' in lower case, words joined by '-' (food.eat, foot.rock-walk)")
    elif file_stem is not None and file_stem != need_id:
        errors.append(f"id: '{need_id}' differs from the file name '{file_stem}.json'")
    for field in ("title", "area", "moment", "shape", "hook"):
        if field in need and not _text(need[field]):
            errors.append(f"{field}: must be a non-empty text")
    if isinstance(need_id, str) and _text(need.get("area")) and not need_id.startswith(need["area"] + "."):
        errors.append(f"area: the id '{need_id}' must start with the area '{need['area']}.'")
    if "kind" in need and need["kind"] not in KINDS:
        errors.append(f"kind: '{need['kind']}' is not one of {', '.join(KINDS)}")

    where = need.get("where")
    if "where" in need and (not isinstance(where, list) or not where or not all(_text(w) for w in where)):
        errors.append("where: must list at least one place where the sound is heard")

    now = need.get("now")
    if "now" in need:
        if not isinstance(now, dict):
            errors.append("now: must be an object {state, clips}")
        else:
            _keys(now, NOW_FIELDS, NOW_FIELDS, "now", errors)
            if "state" in now and now["state"] not in NOW_STATES:
                errors.append(f"now.state: '{now['state']}' is not one of {', '.join(NOW_STATES)}")
            clips = now.get("clips")
            if "clips" in now and not isinstance(clips, list):
                errors.append("now.clips: must be a list")
            elif isinstance(clips, list):
                for i, clip in enumerate(clips):
                    _clip(clip, f"now.clips[{i}]", errors, check_files)
                if now.get("state") == "silent" and clips:
                    errors.append("now.clips: a silent need plays no clip")
                if now.get("state") in ("stand-in", "wrong") and not clips:
                    errors.append(f"now.clips: a '{now['state']}' need names the clips that play now")

    origin = need.get("origin")
    if "origin" in need:
        if not isinstance(origin, list) or not origin:
            errors.append("origin: must list at least one {by, ref}")
        else:
            for i, entry in enumerate(origin):
                where_ = f"origin[{i}]"
                if not isinstance(entry, dict):
                    errors.append(f"{where_}: must be an object {{by, ref}}")
                    continue
                _keys(entry, ORIGIN_FIELDS, ORIGIN_FIELDS, where_, errors)
                if "by" in entry and entry["by"] not in ORIGINS:
                    errors.append(f"{where_}.by: '{entry['by']}' is not one of {', '.join(ORIGINS)}")
                if "ref" in entry and not _text(entry["ref"]):
                    errors.append(f"{where_}.ref: must say where it came from (a BOARD row, an F8 id, a task)")

    status = need.get("status")
    if "status" in need and status not in STATUSES:
        errors.append(f"status: '{status}' is not one of {', '.join(STATUSES)}")

    candidates = need.get("candidates")
    if "candidates" in need:
        if not isinstance(candidates, list):
            errors.append("candidates: must be a list (empty until Claude searched)")
        else:
            seen = set()
            for i, cand in enumerate(candidates):
                where_ = f"candidates[{i}]"
                if not isinstance(cand, dict):
                    errors.append(f"{where_}: must be an object {{clip, why, family}}")
                    continue
                _keys(cand, CANDIDATE_FIELDS, ("clip", "why"), where_, errors)
                _clip(cand.get("clip"), f"{where_}.clip", errors, check_files)
                if "why" in cand and not _text(cand["why"]):
                    errors.append(f"{where_}.why: must say why this clip may fit")
                if "family" in cand and not isinstance(cand["family"], bool):
                    errors.append(f"{where_}.family: must be true or false")
                if cand.get("clip") in seen:
                    errors.append(f"{where_}: '{cand.get('clip')}' is listed twice")
                seen.add(cand.get("clip"))

    pick = need.get("pick")
    if "pick" in need and pick is not None:
        if not isinstance(pick, dict):
            errors.append("pick: must be null or an object {clips, volumeDb, loop, note, pickedAt}")
        else:
            _keys(pick, PICK_FIELDS, ("clips", "volumeDb", "loop", "pickedAt"), "pick", errors)
            clips = pick.get("clips")
            if not isinstance(clips, list) or not clips:
                errors.append("pick.clips: must list at least one clip")
            else:
                for i, clip in enumerate(clips):
                    _clip(clip, f"pick.clips[{i}]", errors, check_files)
            starts = pick.get("startClips", [])
            if not isinstance(starts, list):
                errors.append("pick.startClips: must be a list")
            else:
                for i, clip in enumerate(starts):
                    _clip(clip, f"pick.startClips[{i}]", errors, check_files)
                if starts and pick.get("loop") is not True:
                    errors.append("pick.startClips: start clips play before a loop: set loop")
            volume = pick.get("volumeDb")
            if "volumeDb" in pick and (isinstance(volume, bool) or not isinstance(volume, (int, float))
                                       or not VOLUME_DB_RANGE[0] <= volume <= VOLUME_DB_RANGE[1]):
                errors.append(f"pick.volumeDb: must be a number from {VOLUME_DB_RANGE[0]:g} to {VOLUME_DB_RANGE[1]:g}")
            if "loop" in pick and not isinstance(pick["loop"], bool):
                errors.append("pick.loop: must be true or false")
            if "note" in pick and not isinstance(pick["note"], str):
                errors.append("pick.note: must be a text")
            picked_at = pick.get("pickedAt")
            if "pickedAt" in pick:
                try:
                    datetime.fromisoformat(picked_at)
                except (TypeError, ValueError):
                    errors.append(f"pick.pickedAt: '{picked_at}' is not an ISO date and time")

    if status in PICKED_STATUSES and pick is None:
        errors.append(f"status: a '{status}' need has a pick")
    if status == "open" and pick is not None:
        errors.append("status: a need with a pick is 'picked' (or later), not 'open'")
    return errors


def check_uses(uses, ids):
    """The errors of ui/uses.json: what each sound is for in the game, shown first by the page. `ids`: the needs that exist."""
    errors = []
    for need_id, use in uses.items():
        if need_id not in ids:
            errors.append(f"{need_id}: no need has this id")
        if not isinstance(use, dict):
            errors.append(f"{need_id}: must be an object {{group, name, uses}}")
            continue
        _keys(use, USE_FIELDS, USE_FIELDS, need_id, errors)
        if not _text(use.get("group")) or not _text(use.get("name")):
            errors.append(f"{need_id}: group and name must be non-empty texts")
        rows = use.get("uses")
        if not isinstance(rows, list) or not rows:
            errors.append(f"{need_id}: uses must list at least one {{when, today}}")
            continue
        for row in rows:
            if not isinstance(row, dict) or not _text(row.get("when")) or row.get("today") not in USE_TODAY:
                errors.append(f"{need_id}: each use is {{when, today}}, today one of {', '.join(USE_TODAY)}")
    return errors


def load(path):
    """(need, errors) of one file; need is None when the file is not readable JSON."""
    try:
        need = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as e:
        return None, [f"not readable JSON: {e}"]
    return need, []


def check_dir(directory=NEEDS_DIR, check_files=False):
    """{file name: errors} for every need file in the folder (README and other files are skipped)."""
    results = {}
    for path in sorted(Path(directory).glob("*.json")):
        need, errors = load(path)
        if need is not None:
            errors = validate(need, path.stem, check_files)
        results[path.name] = errors
    return results


def load_all(directory=NEEDS_DIR):
    """Every need of the folder, each with its 'errors' (a need that is not readable JSON is skipped)."""
    out = []
    for path in sorted(Path(directory).glob("*.json")):
        need, errors = load(path)
        if need is None:
            continue
        need = dict(need)
        need["errors"] = validate(need, path.stem)
        out.append(need)
    return out


class NeedError(ValueError):
    pass


def save(need, directory=NEEDS_DIR):
    """Write a valid need as <id>.json (two-space JSON, through a temporary file); raises NeedError when invalid."""
    errors = validate(need)
    if errors:
        raise NeedError("; ".join(errors))
    path = Path(directory) / f"{need['id']}.json"
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(need, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)
    return path


def set_pick(need_id, clips, volume_db=0.0, loop=False, note="", directory=NEEDS_DIR, now=None, start_clips=None):
    """The owner's pick (the Sound Picker): read the need fresh from disk, so a chat's edit made since is kept, set its
    pick and status 'picked'. An empty clip list clears the pick and opens the need again."""
    path = Path(directory) / f"{need_id}.json"
    need, errors = load(path)
    if need is None:
        raise NeedError(f"no readable need '{need_id}': {'; '.join(errors)}")
    if clips:
        try:
            volume = round(float(volume_db), 1)
        except (TypeError, ValueError):
            raise NeedError(f"volumeDb '{volume_db}' is not a number")
        need["pick"] = {"clips": list(clips), "volumeDb": volume, "loop": bool(loop),
                        "note": note or "", "pickedAt": (now or datetime.now()).isoformat(timespec="seconds")}
        if start_clips:
            need["pick"]["startClips"] = list(start_clips)
        need["status"] = "picked"      # a new pick, even of a need already applied, waits for sound-apply again
    else:
        need["pick"] = None
        need["status"] = "open"
    save(need, directory)
    return need


def add_candidate(need_id, clip, why, directory=NEEDS_DIR):
    """Put a clip first among the candidates of a need, read fresh from disk so a chat's edit is kept."""
    need, errors = load(Path(directory) / f"{need_id}.json")
    if need is None:
        raise NeedError(f"no readable need '{need_id}': {'; '.join(errors)}")
    need["candidates"] = [{"clip": clip, "why": why}] + [c for c in need["candidates"] if c.get("clip") != clip]
    save(need, directory)
    return need


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", (text or "").lower()).strip("-")


def new_need(title, area, kind, note="", directory=NEEDS_DIR):
    """A need the owner adds in the Picker: open, no candidates; the next chat describes and searches it."""
    area_slug, what = slug(area), slug(title)
    if not area_slug or not what:
        raise NeedError("a new need has a title and an area")
    base = f"{area_slug}.{what}"[:56].rstrip("-")     # room for a -2, -3... suffix that is never cut off
    need_id, n = base, 2
    while (Path(directory) / f"{need_id}.json").exists():
        need_id = f"{base}-{n}"
        n += 1
    need = {
        "id": need_id, "title": title.strip(), "area": area_slug, "kind": kind,
        "moment": "to be described by the next chat", "shape": "to be described by the next chat",
        "where": ["to be described by the next chat"], "hook": "to be decided by the next chat",
        "now": {"state": "silent", "clips": []},
        "origin": [{"by": "owner", "ref": (note or "").strip() or "added in the Sound Picker"}],
        "status": "open", "candidates": [], "pick": None,
    }
    save(need, directory)
    return need


# the moves a chat makes (sound-apply): picked -> applied, applied -> done or back to picked; any need can be parked
# or opened again. 'picked' itself is the Picker's (set_pick).
STATUS_MOVES = {"applied": ("picked",), "done": ("applied",), "picked": ("applied",), "parked": STATUSES,
                "open": STATUSES}


def set_status(need_id, status, directory=NEEDS_DIR):
    """Move a need to `status` (STATUS_MOVES); opening it again drops its pick."""
    path = Path(directory) / f"{need_id}.json"
    need, errors = load(path)
    if need is None:
        raise NeedError(f"no readable need '{need_id}': {'; '.join(errors)}")
    if status not in STATUS_MOVES:
        raise NeedError(f"a chat cannot set status '{status}' (the Picker sets 'picked')")
    if need.get("status") not in STATUS_MOVES[status]:
        raise NeedError(f"'{need_id}' is {need.get('status')}: it cannot become {status}")
    need["status"] = status
    if status == "open":
        need["pick"] = None
    save(need, directory)
    return need


def main(argv=None):
    parser = argparse.ArgumentParser(description="The sound needs (F-29).")
    sub = parser.add_subparsers(dest="command", required=True)
    check = sub.add_parser("check", help="validate every need file")
    check.add_argument("directory", nargs="?", default=str(NEEDS_DIR))
    check.add_argument("--files", action="store_true", help="also check every clip exists on this machine")
    listing = sub.add_parser("list", help="the needs, one line each (with the pick when there is one)")
    listing.add_argument("--status", choices=STATUSES)
    move = sub.add_parser("status", help="move a need: applied, done, picked (back from applied), parked, open")
    move.add_argument("id")
    move.add_argument("status", choices=tuple(STATUS_MOVES))
    args = parser.parse_args(argv)

    if args.command == "list":
        shown = [n for n in load_all() if not args.status or n.get("status") == args.status]
        for n in shown:
            print(f"{n['id']:28} {n.get('status', '?'):8} {n.get('kind', '?'):9} {n.get('title', '')}")
            print(f"{'':28} hook: {n.get('hook', '')}")
            pick = n.get("pick")
            if pick:
                print(f"{'':28} pick: {len(pick['clips'])} clips, {pick['volumeDb']:+g} dB, loop {pick['loop']}"
                      + (f", note: {pick['note']}" if pick.get("note") else ""))
                for clip in pick.get("startClips", []):
                    print(f"{'':30}start: {clip}")
                for clip in pick["clips"]:
                    print(f"{'':30}{clip}")
            if n["errors"]:
                print(f"{'':28} INVALID: {'; '.join(n['errors'])}")
        print(f"{len(shown)} needs")
        return 0
    if args.command == "status":
        try:
            need = set_status(args.id, args.status)
        except NeedError as e:
            print(e)
            return 1
        print(f"{need['id']} is {need['status']}")
        return 0

    results = check_dir(args.directory, args.files)
    bad = {name: errors for name, errors in results.items() if errors}
    for name, errors in bad.items():
        for error in errors:
            print(f"{name}: {error}")
    print(f"{len(results)} needs, {len(bad)} with errors")
    uses, use_errors = load(USES_FILE) if USES_FILE.is_file() and Path(args.directory) == Path(NEEDS_DIR) else ({}, [])
    use_errors = use_errors or check_uses(uses, {Path(name).stem for name in results})
    for error in use_errors:
        print(f"uses.json: {error}")
    return 1 if bad or use_errors else 0


if __name__ == "__main__":
    sys.exit(main())
