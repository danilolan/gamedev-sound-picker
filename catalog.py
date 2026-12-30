"""The clip catalog (F-29 task 29-2): every audio clip under Assets/ with what a chat needs to choose candidates
without listening (Claude cannot), and what the Sound Picker page lists.

    python catalog.py build                  # scan Assets/, analyse new or changed clips
    python catalog.py search eat -bell --max 1.5
    python catalog.py stats

Per clip: pack, folders, name tokens, family (Name-001..006 are one family), length, channels, rate, loudness (peak,
RMS, the loudness of its sounding part), a coarse envelope (lead silence, attack, tail, onsets, steady or not) and a
shape guess (one-shot, loop, long), and whether the game uses it: the SoundEvent assets that reference it, or for a
pack clip the copy in Art/Audio that is used. The cache (.cache/catalog.json, not versioned) is rebuilt only for files
whose size or time changed.

Standard library only. The samples are read thinned out (about 2,000 per second, the top 16 bits): enough for levels
and envelopes, fast on the 2 GB of packs.
"""
import argparse
import hashlib
import json
import math
import os
import re
import struct
import sys
import time
from array import array
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from project import LIBRARIES, LIBRARY_PREFIX, PROJECT, resolve
import project
import types_of_sound

REPO = PROJECT                # the game project (project.py)
CACHE = Path(__file__).resolve().parent / ".cache" / "catalog.json"
VERSION = 1                   # bump when the analysis changes: every clip is analysed again
AUDIO_EXTENSIONS = (".wav", ".ogg", ".mp3")
GAME_AUDIO = project.GAME_AUDIO
MADE_AUDIO = project.MADE_AUDIO        # the loop maker's clips: new sounds, so listed
CONFIG = project.USAGE_ROOT
USAGE_PATTERNS = ("*.asset", "*.prefab", "*.unity")

POINTS_PER_SECOND = 2000      # the thinned signal analysed
BLOCK_SECONDS = 0.02          # the envelope's step
FLOOR_DB = -90.0
ENVELOPE_POINTS = 24          # the envelope stored per clip (max of each slice, dB)
SOUNDING_DB = 40.0            # a block within this of the loudest block is sounding
LOOP_MIN_SECONDS = 2.5
LONG_SECONDS = 6.0
STEADY_WINDOW_SECONDS = 0.5
ONSET_DB = 10.0


# ---------------------------------------------------------------- reading

def read_wav(path):
    """(info, channels of the thinned signal as float lists in -1..1). info: rate, channels, bits, format, seconds."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise ValueError("not a RIFF WAVE file")
    fmt = None
    samples = None
    i = 12
    while i + 8 <= len(data):
        cid = data[i:i + 4]
        size = struct.unpack_from("<I", data, i + 4)[0]
        body = i + 8
        if cid == b"fmt ":
            tag, channels, rate = struct.unpack_from("<HHI", data, body)
            bits = struct.unpack_from("<H", data, body + 14)[0]
            if tag == 0xFFFE and size >= 26:
                tag = struct.unpack_from("<H", data, body + 24)[0]  # the sub-format's first two bytes
            fmt = (tag, channels, rate, bits)
        elif cid == b"data":
            samples = memoryview(data)[body:min(body + size, len(data))]
        i = body + size + (size & 1)
    if fmt is None or samples is None:
        raise ValueError("no fmt or data chunk")
    tag, channels, rate, bits = fmt
    width = bits // 8
    if tag not in (1, 3) or width < 1 or channels < 1:
        raise ValueError(f"unsupported format {tag}, {bits} bits")
    frame = width * channels
    frames = len(samples) // frame
    step = max(1, rate // POINTS_PER_SECOND)
    stride = frame * step
    out = []
    for ch in range(min(channels, 2)):
        start = ch * width
        if tag == 3 and width == 4:
            # the four bytes of each picked sample gathered back into 32-bit floats
            raw = samples[:frames * frame]
            columns = [raw[start + k::stride].tobytes() for k in range(4)]
            n = min(len(c) for c in columns)
            picked = bytearray(4 * n)
            for k in range(4):
                picked[k::4] = columns[k][:n]
            values = array("f", bytes(picked)).tolist()
        elif tag == 1 and width == 1:
            values = [(b - 128) / 128.0 for b in samples[start:frames * frame:stride].tobytes()]
        elif tag == 1:
            # the top two bytes of each picked sample as a signed 16-bit value
            raw = samples[:frames * frame]
            hi = raw[start + width - 1::stride].tobytes()
            lo = raw[start + width - 2::stride].tobytes()
            n = min(len(hi), len(lo))
            pair = bytearray(2 * n)
            pair[0::2] = lo[:n]
            pair[1::2] = hi[:n]
            values = [v / 32768.0 for v in array("h", bytes(pair))]
        else:
            raise ValueError(f"unsupported format {tag}, {bits} bits")
        out.append(values)
    info = {"rate": rate, "channels": channels, "bits": bits, "format": "float" if tag == 3 else "pcm",
            "seconds": round(frames / rate, 3)}
    return info, out, rate / step


def _db(x):
    return max(FLOOR_DB, 20.0 * math.log10(x)) if x > 0 else FLOOR_DB


def analyse(channels, points_per_second):
    """The loudness and envelope of a thinned signal (see the module text)."""
    n = min(len(c) for c in channels) if channels else 0
    if n == 0:
        return {"peakDb": FLOOR_DB, "rmsDb": FLOOR_DB, "loudDb": FLOOR_DB, "leadS": 0.0, "attackS": 0.0, "tailS": 0.0,
                "onsets": 0, "steady": False, "env": [int(FLOOR_DB)] * ENVELOPE_POINTS}
    block = max(1, int(points_per_second * BLOCK_SECONDS))
    peak = 0.0
    total = 0.0
    energies = []
    for start in range(0, n, block):
        end = min(n, start + block)
        e = 0.0
        for c in channels:
            for v in c[start:end]:
                e += v * v
            m = max(c[start:end], key=abs)
            if abs(m) > peak:
                peak = abs(m)
        total += e
        energies.append(e / ((end - start) * len(channels)))
    blocks = [_db(math.sqrt(e)) for e in energies]
    rms_db = _db(math.sqrt(total / (n * len(channels))))
    top = max(blocks)
    sounding = [b for b in blocks if b >= top - SOUNDING_DB]
    loud_db = _db(math.sqrt(sum(10 ** (b / 10.0) for b in sounding) / len(sounding)))

    first = next(i for i, b in enumerate(blocks) if b >= top - SOUNDING_DB)
    last = max(i for i, b in enumerate(blocks) if b >= top - SOUNDING_DB)
    loudest = blocks.index(top)
    reach = next(i for i, b in enumerate(blocks) if b >= top - 6.0)

    # onsets: rises of ONSET_DB from the quietest point since the last one, which re-arms only once the level fell
    # ONSET_DB under its peak (so one hit's ragged tail is not counted again)
    onsets = 0
    armed, low, high = True, FLOOR_DB, FLOOR_DB
    for b in blocks:
        if armed:
            low = min(low, b)
            if b >= top - 25.0 and b - low >= ONSET_DB:
                onsets += 1
                armed, high = False, b
        else:
            high = max(high, b)
            if b <= high - ONSET_DB:
                armed, low = True, b

    # steady: the level over half-second windows hardly moves and neither end fades (a bed, a loop, a long rub);
    # a crackling fire is steady at this scale, a hit or a phrase is not
    steady = False
    per = max(1, int(STEADY_WINDOW_SECONDS / BLOCK_SECONDS))
    windows = [_db(math.sqrt(sum(energies[i:i + per]) / len(energies[i:i + per])))
               for i in range(0, len(energies) - per + 1, per)]
    if len(windows) >= 4:
        mean = sum(windows) / len(windows)
        spread = math.sqrt(sum((w - mean) ** 2 for w in windows) / len(windows))
        steady = spread < 3.0 and abs(windows[0] - mean) < 6.0 and abs(windows[-1] - mean) < 6.0

    env = []
    for k in range(ENVELOPE_POINTS):
        lo = k * len(blocks) // ENVELOPE_POINTS
        hi = max(lo + 1, (k + 1) * len(blocks) // ENVELOPE_POINTS)
        env.append(int(round(max(blocks[lo:hi]))) if lo < len(blocks) else int(FLOOR_DB))
    return {
        "peakDb": round(_db(peak), 1),
        "rmsDb": round(rms_db, 1),
        "loudDb": round(loud_db, 1),
        "leadS": round(first * BLOCK_SECONDS, 2),
        "attackS": round(max(0, reach - first) * BLOCK_SECONDS, 2),
        "tailS": round(max(0, last - loudest) * BLOCK_SECONDS, 2),
        "onsets": onsets,
        "steady": steady,
        "env": env,
    }


# ---------------------------------------------------------------- names

_FAMILY = re.compile(r"^(.*?)[\s_\-]*\(?\d{1,3}\)?$")
_CAMEL = re.compile(r"(?<=[a-z])(?=[A-Z])")
_WORD = re.compile(r"[a-z]+|\d+")


def family_base(stem):
    """'Door_Close-003' -> 'Door_Close', 'Food Eat 01' -> 'Food Eat'; a name without a number is its own base."""
    m = _FAMILY.match(stem)
    base = m.group(1) if m and m.group(1) else stem
    return base.rstrip(" _-") or stem


def tokens(text):
    """Lower-case words of a name or a folder ('FrozenMeat_Cutting-002' -> frozen, meat, cutting)."""
    return [w for w in _WORD.findall(_CAMEL.sub(" ", text).lower()) if not w.isdigit()]


def shape_of(name_tokens, seconds, features):
    if "loop" in name_tokens or "loops" in name_tokens or (features["steady"] and seconds >= LOOP_MIN_SECONDS):
        return "loop"
    return "long" if seconds >= LONG_SECONDS else "one-shot"


# ---------------------------------------------------------------- building

def scan(root):
    """{clip path: (size, mtime_ns)} of every audio file under root/Assets and, for the real project, the libraries."""
    found = {}
    places = [(Path(root) / "Assets", "Assets/")]
    if Path(root) == PROJECT:
        places += [(folder, f"{LIBRARY_PREFIX}{name}/") for name, folder in LIBRARIES.items()]
    for top, prefix in places:
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames[:] = [d for d in dirnames if not d.startswith(".")]
            for name in filenames:
                if name.lower().endswith(AUDIO_EXTENSIONS):
                    full = Path(dirpath) / name
                    st = full.stat()
                    found[prefix + full.relative_to(top).as_posix()] = (st.st_size, st.st_mtime_ns)
    return found


def _guid(meta_path):
    try:
        with open(meta_path, encoding="utf-8", errors="replace") as f:
            for line in f:
                if line.startswith("guid:"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return None


def describe(root, path):
    """One clip's catalog row (analysis included). Never raises: an unreadable clip gets an 'error'."""
    full = resolve(root, path)
    parts = path.split("/")
    folders = parts[1:-1]     # a library clip keeps the library's name as its first folder
    stem = Path(parts[-1]).stem
    row = {
        "path": path,
        "name": stem,
        "pack": folders[0] if folders else "",
        "folder": "/".join(folders),
        "family": "/".join(folders + [family_base(stem)]),
        "tokens": sorted(set(tokens(stem))),
        "folderTokens": sorted(set(t for f in folders for t in tokens(f))),
        "guid": _guid(str(full) + ".meta"),
    }
    if path.lower().endswith(".wav"):
        try:
            info, channels, pps = read_wav(full)
            row.update(info)
            row.update(analyse(channels, pps))
            row["shape"] = shape_of(row["tokens"], info["seconds"], row)
        except (OSError, ValueError, struct.error) as e:
            row["error"] = str(e)
    else:
        row["error"] = "not analysed (only WAV is read)"
    return row


def _describe_args(args):
    return describe(*args)


def used_clips(root):
    """{clip guid: [config asset paths referencing it]} from every .asset under Config/."""
    refs = {}
    pattern = re.compile(r"fileID: 8300000, guid: ([0-9a-f]{32})")
    config = Path(root) / CONFIG
    for asset in (a for pattern_ in USAGE_PATTERNS for a in config.rglob(pattern_)):
        try:
            text = asset.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for guid in set(pattern.findall(text)):
            refs.setdefault(guid, []).append(asset.relative_to(root).as_posix())
    return refs


def mark_repeats(root, rows):
    """A library clip with the same bytes as another gets "repeatOf": the page and the search show only the first."""
    by_size = {}
    for r in rows:
        r.pop("repeatOf", None)
        if r["path"].startswith(LIBRARY_PREFIX) and r.get("size"):
            by_size.setdefault(r["size"], []).append(r)
    for same in by_size.values():
        if len(same) < 2:
            continue
        seen = {}
        for r in sorted(same, key=lambda r: (not r["used"], len(r["path"]), r["path"].lower())):
            try:
                digest = hashlib.md5(resolve(root, r["path"]).read_bytes()).digest()
            except OSError:
                continue
            first = seen.setdefault(digest, r["path"])
            if first != r["path"]:
                r["repeatOf"] = first


def link(rows, refs):
    """Usage and families across the whole catalog: usedBy, copyOf / copies, familySize."""
    game_by_name = {}
    for r in rows:
        r["usedBy"] = sorted(refs.get(r.get("guid"), []))
        if r["path"].startswith(GAME_AUDIO):
            game_by_name.setdefault((r["name"].lower(), r.get("seconds")), []).append(r)
    for r in rows:
        r.pop("copyOf", None)
        r.pop("copies", None)
    for r in rows:
        if r["path"].startswith(GAME_AUDIO):
            continue
        copies = game_by_name.get((r["name"].lower(), r.get("seconds")), [])
        if copies:
            r["copies"] = [c["path"] for c in copies]
            for c in copies:
                c["copyOf"] = r["path"]
    sizes = {}
    for r in rows:
        sizes[r["family"]] = sizes.get(r["family"], 0) + 1
    by_path = {r["path"]: r for r in rows}
    for r in rows:
        r["familySize"] = sizes[r["family"]]
        r["used"] = bool(r["usedBy"]) or any(by_path[c]["usedBy"] for c in r.get("copies", []))
    return rows


def add(catalog, path, root=REPO, cache=CACHE):
    """Put one new clip in the catalog without scanning everything again; returns its row."""
    row = describe(root, path)
    st = resolve(root, path).stat()
    row.update(size=st.st_size, mtime=st.st_mtime_ns, usedBy=[], used=False)
    rows = [r for r in catalog["clips"] if r["path"] != path] + [row]
    family = [r for r in rows if r["family"] == row["family"]]
    for r in family:
        r["familySize"] = len(family)
    catalog["clips"] = sorted(rows, key=lambda r: r["path"].lower())
    write(catalog, cache)
    return row


def write(catalog, cache=CACHE):
    Path(cache).parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(str(cache) + ".tmp")
    tmp.write_text(json.dumps(catalog, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, cache)


def load(cache=CACHE):
    try:
        data = json.loads(Path(cache).read_text(encoding="utf-8"))
        if data.get("version") == VERSION:
            return data
    except (OSError, ValueError):
        pass
    return {"version": VERSION, "clips": []}


def build(root=REPO, cache=CACHE, workers=None, log=print):
    """Scan, analyse what is new or changed, link usage, write the cache; returns the catalog."""
    start = time.time()
    old = {c["path"]: c for c in load(cache)["clips"]}
    found = scan(root)
    keep, todo = [], []
    for path, (size, mtime) in found.items():
        prev = old.get(path)
        if prev and prev.get("size") == size and prev.get("mtime") == mtime and "error" not in prev:
            keep.append(prev)
        else:
            todo.append(path)
    log(f"{len(found)} clips: {len(keep)} cached, {len(todo)} to analyse")
    fresh = []
    if len(todo) > 40 and (workers is None or workers > 1):
        with ProcessPoolExecutor(max_workers=workers) as pool:
            for i, row in enumerate(pool.map(_describe_args, [(str(root), p) for p in todo], chunksize=8)):
                fresh.append(row)
                if (i + 1) % 250 == 0:
                    log(f"  {i + 1}/{len(todo)}")
    else:
        fresh = [describe(root, p) for p in todo]
    for row in fresh:
        row["size"], row["mtime"] = found[row["path"]]
    rows = sorted(keep + fresh, key=lambda r: r["path"].lower())
    link(rows, used_clips(root))
    mark_repeats(root, rows)
    catalog = {"version": VERSION, "builtAt": time.strftime("%Y-%m-%dT%H:%M:%S"), "clips": rows}
    write(catalog, cache)
    errors = sum(1 for r in rows if "error" in r)
    log(f"catalog written: {len(rows)} clips, {errors} unreadable, {time.time() - start:.1f} s")
    return catalog


# ---------------------------------------------------------------- searching

def parse_query(query):
    """'eat -bell "door close"' -> ([['eat'], ['door', 'close']], ['bell']): words AND'ed, a quoted phrase is words in a row."""
    want, avoid = [], []
    for m in re.finditer(r'(-?)"([^"]+)"|(-?)(\S+)', query):
        neg = m.group(1) or m.group(3)
        text = m.group(2) or m.group(4)
        words = tokens(text)
        if not words:
            continue
        (avoid.extend(words) if neg else want.append(words))
    return want, avoid


def _has(token_list, word):
    return any(t.startswith(word) for t in token_list)


def listed(r):
    """Whether the library lists a clip. The game's audio folder holds the clips already copied in from the packs (still
    catalogued, for usage and copies): only the loops made there are new sounds to choose."""
    if "repeatOf" in r:
        return False
    return not r["path"].startswith(GAME_AUDIO) or r["path"].startswith(MADE_AUDIO)


def search(catalog, query="", min_s=None, max_s=None, shape=None, pack=None, unused=False, families=False, limit=40,
           folder=None):
    """Clips matching the query, best first. A word matches a token it starts ('cut' finds 'cutting'); name matches
    weigh more than folder matches. families=True keeps one row per family (its first clip); folder: a folder and
    everything under it ('Cooking Game Sound Pack/Door Sound Pack'). The game's copies are never found (listed)."""
    want, avoid = parse_query(query)
    results = []
    for r in catalog["clips"]:
        if "error" in r or not listed(r):
            continue
        sec = r.get("seconds", 0)
        if (min_s is not None and sec < min_s) or (max_s is not None and sec > max_s):
            continue
        if shape and r.get("shape") != shape:
            continue
        if pack and pack.lower() not in r["pack"].lower():
            continue
        if folder:
            of = types_of_sound.type_of(r) if folder.startswith("type:") else r["folder"]
            wanted = folder.removeprefix("type:")
        if folder and not (of == wanted or of.startswith(wanted + "/")):
            continue
        if unused and r.get("used"):
            continue
        name, folder_words = r["tokens"], r["folderTokens"]
        if any(_has(name, w) or _has(folder_words, w) for w in avoid):
            continue
        score = 0
        ok = True
        for group in want:
            if all(_has(name, w) for w in group):
                phrase = " ".join(group)
                score += 3 + (2 if phrase in " ".join(tokens(r["name"])) else 0)
            elif all(_has(name, w) or _has(folder_words, w) for w in group):
                score += 1
            else:
                ok = False
                break
        if ok:
            results.append(((-score, r["path"].startswith("Assets/")), r["path"].lower(), r))
    results.sort(key=lambda x: (x[0], x[1]))
    rows = [r for _, _, r in results]
    if families:
        seen, one = set(), []
        for r in rows:
            if r["family"] not in seen:
                seen.add(r["family"])
                one.append(r)
        rows = one
    return rows[:limit] if limit else rows


def line(r):
    use = "used" if r.get("used") else ""
    fam = f"x{r['familySize']}" if r.get("familySize", 1) > 1 else ""
    return (f"{r.get('seconds', 0):6.2f}s {r.get('shape', '?'):8} {r.get('loudDb', 0):6.1f}dB "
            f"on{r.get('onsets', 0):<3} {fam:4} {use:4} {r['path']}")


def main(argv=None):
    parser = argparse.ArgumentParser(description="The clip catalog of the Sound Picker (F-29).")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build", help="scan Assets/ and update the cache")
    b.add_argument("--workers", type=int, default=None)
    s = sub.add_parser("search", help="find clips: words AND'ed, -word excludes, \"a phrase\"")
    s.add_argument("query", nargs="*")
    s.add_argument("--min", type=float, dest="min_s")
    s.add_argument("--max", type=float, dest="max_s")
    s.add_argument("--shape", choices=("one-shot", "loop", "long"))
    s.add_argument("--pack")
    s.add_argument("--unused", action="store_true", help="only clips the game does not use yet")
    s.add_argument("--families", action="store_true", help="one row per family")
    s.add_argument("--limit", type=int, default=40)
    s.add_argument("--json", action="store_true", help="full rows as JSON")
    sub.add_parser("stats", help="counts per pack and shape")
    args = parser.parse_args(argv)

    if args.command == "build":
        build(workers=args.workers)
        return 0
    catalog = load()
    if not catalog["clips"]:
        print("no catalog yet: run 'python catalog.py build'")
        return 1
    if args.command == "search":
        rows = search(catalog, " ".join(args.query), args.min_s, args.max_s, args.shape, args.pack, args.unused,
                      args.families, args.limit)
        if args.json:
            print(json.dumps(rows, indent=1))
        else:
            print("  length shape     loudness onsets fam  game path")
            for r in rows:
                print(line(r))
            print(f"{len(rows)} shown")
        return 0
    counts = {}
    for r in catalog["clips"]:
        key = (r["pack"], r.get("shape", "error"))
        counts[key] = counts.get(key, 0) + 1
    for (pack, shape), n in sorted(counts.items()):
        print(f"{n:6}  {pack:40} {shape}")
    print(f"{len(catalog['clips'])} clips, built {catalog.get('builtAt')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
