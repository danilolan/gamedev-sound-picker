"""Sounds brought in from outside (made with an AI app, or downloaded): the Picker lists the recent audio files of the
Downloads folder and copies the ones the owner chooses into the project, as candidates of the open need.

A copy goes to <sound.imports>/<area>/<Need_Name>-<n>.wav, which the catalog lists as "Library/Imported/...". The page
turns mp3 and ogg into WAV before sending them, because the catalog and the loop maker read only WAV. index.json keeps
where each one came from. The file in Downloads is never changed.
"""
import json
import struct
import time
from pathlib import Path

import catalog
import needs
import project

DOWNLOADS_PREFIX = "Downloads/"
RECENT_DAYS = 14
SHOWN = 40
MAX_BYTES = 200 * 1024 * 1024
INDEX = "index.json"


def downloads_folder():
    return Path(project.SOUND.get("downloads") or Path.home() / "Downloads")


def imports_folder():
    return project.LIBRARIES[project.IMPORTED]


def _index(folder):
    try:
        return json.loads((folder / INDEX).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def recent(downloads=None, folder=None, now=None):
    """The audio files of Downloads from the last days, newest first; usedFor: the needs each one was already added to."""
    downloads, folder = Path(downloads or downloads_folder()), Path(folder or imports_folder())
    now = time.time() if now is None else now
    used = {}
    for row in _index(folder).values():
        used.setdefault(row.get("source"), []).append(row.get("need"))
    out = []
    if downloads.is_dir():
        for f in downloads.iterdir():
            if f.suffix.lower() not in catalog.AUDIO_EXTENSIONS:
                continue
            try:
                st = f.stat()
            except OSError:                 # gone, or still being written by the browser
                continue
            if f.is_file() and st.st_size and now - st.st_mtime <= RECENT_DAYS * 86400:
                out.append({"path": DOWNLOADS_PREFIX + f.name, "name": f.name, "size": st.st_size,
                            "time": st.st_mtime, "usedFor": used.get(f.name, [])})
    out.sort(key=lambda r: -r["time"])
    return out[:SHOWN]


def download_file(path, downloads=None):
    """The file of a "Downloads/<name>" path, or None: only audio, only directly in that folder."""
    if not path.startswith(DOWNLOADS_PREFIX) or not path.lower().endswith(catalog.AUDIO_EXTENSIONS):
        return None
    top = Path(downloads or downloads_folder()).resolve()
    full = (top / path[len(DOWNLOADS_PREFIX):]).resolve()
    return full if full.parent == top and full.is_file() else None


def add(need_id, source, data, needs_dir=None, folder=None, how=""):
    """Save a WAV as a candidate of a need (`how`: what Clean up did to it); returns (need, clip path). Raises ValueError on a file the tool cannot read."""
    needs_dir, folder = Path(needs_dir or needs.NEEDS_DIR), Path(folder or imports_folder())
    if not needs.ID_PATTERN.match(need_id or ""):
        raise needs.NeedError(f"no need '{need_id}'")
    need, errors = needs.load(needs_dir / f"{need_id}.json")
    if need is None:
        raise needs.NeedError(f"no readable need '{need_id}': {'; '.join(errors)}")
    source = Path((source or "").replace("\\", "/")).name or "a file"
    base = "_".join(w.capitalize() for w in need_id.replace(".", "-").split("-"))
    area = folder / needs.slug(need["area"])
    area.mkdir(parents=True, exist_ok=True)
    n = 1
    while (area / f"{base}-{n}.wav").exists():
        n += 1
    full = area / f"{base}-{n}.wav"
    tmp = area / f"{base}-{n}.tmp"
    tmp.write_bytes(data)
    try:
        catalog.read_wav(tmp)
    except (ValueError, struct.error) as e:
        tmp.unlink()
        raise ValueError(f"{source}: {e}")
    tmp.replace(full)
    rel = full.relative_to(folder).as_posix()
    clip = f"{project.LIBRARY_PREFIX}{project.IMPORTED}/{rel}"
    try:
        need = needs.add_candidate(need_id, clip, f"brought in from {source}" + (f": {how}" if how else ""), needs_dir)
    except needs.NeedError:
        full.unlink()
        raise
    index = _index(folder)
    index[rel] = {"source": source, "need": need_id, "addedAt": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if how:
        index[rel]["how"] = how
    (folder / INDEX).write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return need, clip
