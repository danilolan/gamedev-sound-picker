"""The loop maker (F-29): turn a clip that does not loop into one that does, without a click or a jump at the seam.

    python loops.py suggest "Assets/.../Sizzle 1-1.wav"
    python loops.py save "Assets/.../Sizzle 1-1.wav" --start 0.8 --end 3.6 --xfade 0.4 --name PanSizzle

1. The crossfade loop: the region [start, end) is kept and its last `xfade` seconds are blended (equal power) with the
   `xfade` seconds just before `start`, so the end of the file flows into its own beginning; the wrap is continuous
   sample for sample. With too little sound before `start`, the first `xfade` seconds are blended with the sound just
   after `end` instead.
2. The loop points: suggest() searches the clip, after its attack and before its fade, for two places that sound
   alike (level, brightness) at the right distance; for a sound of strokes it cuts just before a stroke, a whole number
   of strokes apart. Every loop gets a seam grade (good, fair, poor) from the jump in level and brightness at the wrap.
3. Strokes with silence between them should not be a file loop: the advice says to play variations instead (a
   WorkSounds Work row with an interval).

A made loop is written into the game's Art/Audio/Loops/Made/ (Unity streams Loops/ as loops) and its recipe (source,
points, crossfade) into the game's Docs/Audio/Loops/, so it can be made again. Standard library only.
"""
import argparse
import json
import math
import re
import struct
import sys
import time
from array import array
from pathlib import Path

import catalog
from project import PROJECT, resolve
import project as settings

MADE_DIR = settings.MADE_AUDIO.rstrip("/")   # in the game; its recipes in sound.loopRecipes

BLOCK = 0.02                  # the analysis step (s), as the catalog's envelope
SEARCH_SECONDS = 30.0         # only this much of a long clip is searched for loop points
MAX_CANDIDATES = 260          # start and end candidates each, at most
DEFAULT_XFADE = 0.35          # s
MIN_LOOP = 1.0                # s, the shortest loop suggested
LONG_ENOUGH = 4.0             # s: the default shortest loop is half the usable sound, up to this
LENGTH_WEIGHT = 0.2           # dB of seam traded for each second more of loop
MIN_START = 0.05              # s: the shortest start clip saved with a loop
NEAR = 8                      # blocks compared on each side of a cut (160 ms)
ZERO_SNAP = 0.004             # s: a cut moves to the nearest zero crossing within this
GOOD, FAIR = (2.5, 1.5), (4.0, 3.0)   # (level dB, brightness dB): mean block-by-block difference at the seam


# ---------------------------------------------------------------- full-resolution WAV

class Wav:
    """A PCM WAV in memory: its format and the raw sample bytes (frames interleaved)."""

    def __init__(self, rate, channels, bits, data):
        self.rate, self.channels, self.bits, self.data = rate, channels, bits, data
        self.width = bits // 8
        self.frame = self.width * channels
        self.frames = len(data) // self.frame

    @staticmethod
    def read(path):
        raw = Path(path).read_bytes()
        if raw[:4] != b"RIFF" or raw[8:12] != b"WAVE":
            raise ValueError("not a RIFF WAVE file")
        fmt = data = None
        i = 12
        while i + 8 <= len(raw):
            cid, size = raw[i:i + 4], struct.unpack_from("<I", raw, i + 4)[0]
            body = i + 8
            if cid == b"fmt ":
                tag, channels, rate = struct.unpack_from("<HHI", raw, body)
                bits = struct.unpack_from("<H", raw, body + 14)[0]
                if tag == 0xFFFE and size >= 26:
                    tag = struct.unpack_from("<H", raw, body + 24)[0]
                fmt = (tag, channels, rate, bits)
            elif cid == b"data":
                data = raw[body:min(body + size, len(raw))]
            i = body + size + (size & 1)
        if fmt is None or data is None:
            raise ValueError("no fmt or data chunk")
        tag, channels, rate, bits = fmt
        if tag != 1 or bits not in (16, 24):
            raise ValueError(f"only 16 or 24-bit PCM can be looped (this is format {tag}, {bits} bits)")
        return Wav(rate, channels, bits, data)

    def to_bytes(self):
        fmt = struct.pack("<HHIIHH", 1, self.channels, self.rate, self.rate * self.frame, self.frame, self.bits)
        body = b"WAVE" + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", len(self.data)) + self.data
        if len(self.data) & 1:
            body += b"\0"
        return b"RIFF" + struct.pack("<I", len(body)) + body

    def decode(self, start, count):
        """Frames [start, start+count) as one float list per channel, -1..1."""
        raw = self.data[start * self.frame:(start + count) * self.frame]
        scale = float(1 << (self.bits - 1))
        if self.bits == 16:
            values = array("h", raw)
        else:
            values = [int.from_bytes(raw[k:k + 3], "little", signed=True) for k in range(0, len(raw), 3)]
        return [[v / scale for v in values[c::self.channels]] for c in range(self.channels)]

    def encode(self, channels):
        """Interleaved bytes of float channels (clipped to full scale, rounded)."""
        top = (1 << (self.bits - 1)) - 1
        out = bytearray()
        n = len(channels[0])
        for i in range(n):
            for ch in channels:
                v = max(-top - 1, min(top, int(round(ch[i] * (top + 1)))))
                out += v.to_bytes(self.width, "little", signed=True)
        return bytes(out)

    def slice(self, start, end):
        return self.data[start * self.frame:end * self.frame]


# ---------------------------------------------------------------- the crossfade loop

def zero_crossing(wav, at, reach):
    """The frame nearest `at` (within `reach` frames) where the first channel crosses zero; `at` when there is none."""
    lo, hi = max(1, at - reach), min(wav.frames - 1, at + reach)
    if hi <= lo:
        return at
    ch = wav.decode(lo - 1, hi - lo + 1)[0]
    best = None
    for k in range(1, len(ch)):
        if (ch[k - 1] <= 0 < ch[k]) or (ch[k - 1] >= 0 > ch[k]):
            f = lo - 1 + k
            if best is None or abs(f - at) < abs(best - at):
                best = f
    return at if best is None else best


def make_loop(wav, start_s, end_s, xfade_s=DEFAULT_XFADE, snap=True):
    """(the loop as a Wav, {start, end, xfade, side}): see the module text. Raises ValueError for impossible points."""
    start = int(round(start_s * wav.rate))
    end = int(round(end_s * wav.rate))
    if snap:
        reach = int(ZERO_SNAP * wav.rate)
        start, end = zero_crossing(wav, start, reach), zero_crossing(wav, end, reach)
    start, end = max(0, start), min(wav.frames, end)
    length = end - start
    if length < int(0.2 * wav.rate):
        raise ValueError("the loop is shorter than 0.2 s")
    xfade = min(int(round(xfade_s * wav.rate)), length // 2)
    if start >= xfade:
        side = "before"                  # the tail blends into the sound just before the start
    elif wav.frames - end >= xfade:
        side = "after"                   # the head blends with the sound just after the end
    else:
        xfade = min(xfade, max(start, wav.frames - end))
        side = "before" if start >= wav.frames - end else "after"
    body = bytearray(wav.slice(start, end))
    if xfade > 0:
        if side == "before":
            a = wav.decode(end - xfade, xfade)        # fades out: the region's own last part
            b = wav.decode(start - xfade, xfade)      # fades in: what leads into the start
            at = length - xfade
        else:
            a = wav.decode(end, xfade)                # fades out: what follows the end
            b = wav.decode(start, xfade)              # fades in: the region's own first part
            at = 0
        mixed = []
        for ca, cb in zip(a, b):
            ch = []
            for i in range(xfade):
                t = i / (xfade - 1) if xfade > 1 else 1.0     # exactly 0 and 1 at the ends: no step at either edge
                ch.append(ca[i] * math.cos(t * math.pi / 2) + cb[i] * math.sin(t * math.pi / 2))
            mixed.append(ch)
        piece = wav.encode(mixed)
        body[at * wav.frame:(at + xfade) * wav.frame] = piece
    loop = Wav(wav.rate, wav.channels, wav.bits, bytes(body))
    return loop, {"start": round(start / wav.rate, 4), "end": round(end / wav.rate, 4), "startFrame": start, "endFrame": end,
                  "xfade": round(xfade / wav.rate, 4), "side": side}


# ---------------------------------------------------------------- analysis: level and brightness per block

def blocks_of(path):
    """Per BLOCK: level (dB) and brightness (dB of the first difference over the level), from the thinned signal."""
    info, channels, pps = catalog.read_wav(path)
    per = max(1, int(pps * BLOCK))
    n = min(len(c) for c in channels)
    level, bright = [], []
    for s in range(0, n - per + 1, per):
        e = d = 0.0
        for c in channels:
            seg = c[s:s + per]
            prev = c[s - 1] if s > 0 else seg[0]
            for v in seg:
                e += v * v
                d += (v - prev) ** 2
                prev = v
        e /= per * len(channels)
        d /= per * len(channels)
        lv = 10 * math.log10(e) if e > 1e-12 else -120.0
        level.append(lv)
        bright.append((10 * math.log10(d) if d > 1e-12 else -120.0) - lv)
    return info, level, bright


def _mean(xs):
    return sum(xs) / len(xs) if xs else 0.0


def _seam(level, bright, s, e):
    """How unlike (dB, block by block) the sound leading into the end is to the sound leading into the start: what the
    crossfade blends. Compared as a profile, not as averages, so a rhythm out of step at the seam counts. With no
    room before the start, the sound after each is compared (the crossfade's other side)."""
    k = min(NEAR, s, e)
    if k >= NEAR // 2:
        pairs = [(e - j, s - j) for j in range(1, k + 1)]
    else:
        k = min(NEAR, len(level) - e)
        pairs = [(e + j, s + j) for j in range(k)]
    if not pairs:
        return 99.0, 99.0
    return (_mean([abs(level[a] - level[b]) for a, b in pairs]),
            _mean([abs(bright[a] - bright[b]) for a, b in pairs]))


def grade(level_jump, bright_jump):
    if level_jump <= GOOD[0] and bright_jump <= GOOD[1]:
        return "good"
    if level_jump <= FAIR[0] and bright_jump <= FAIR[1]:
        return "fair"
    return "poor"


def onsets_of(level, top):
    """Block indexes where a stroke begins: a 10 dB rise from the quietest point since the last stroke."""
    out, armed, low, high = [], True, -120.0, -120.0
    for i, b in enumerate(level):
        if armed:
            low = min(low, b)
            if b >= top - 25 and b - low >= 10:
                out.append(i)
                armed, high = False, b
        else:
            high = max(high, b)
            if b <= high - 10:
                armed, low = True, b
    return out


def seam_at(path, start_s, end_s, analysis=None):
    """The seam grade of loop points on a clip: {grade, levelJump, brightJump}."""
    _, level, bright = analysis or blocks_of(path)
    lj, bj = _seam(level, bright, int(round(start_s / BLOCK)), int(round(end_s / BLOCK)))
    return {"grade": grade(lj, bj), "levelJump": round(lj, 1), "brightJump": round(bj, 1)}


# ---------------------------------------------------------------- suggesting loop points

def suggest(path, min_s=None, max_s=None, count=3):
    """The best loop points of a clip: {candidates: [{start, end, xfade, grade, levelJump, brightJump}], strokes,
    advice, usable: [from, to]}. Times in seconds."""
    info, level, bright = blocks_of(path)
    n = len(level)
    if n < 20:
        return {"candidates": [], "strokes": 0, "usable": [0, info["seconds"]],
                "advice": "Too short to loop (under 0.4 s): play it as variations instead."}
    top = max(level)
    sounding = [i for i, b in enumerate(level) if b >= top - 30]
    first, last = sounding[0], sounding[-1]
    middle = sorted(level[first:last + 1])
    median = middle[len(middle) // 2]
    # past the attack: from where the level first settles near its median; before the fade: the last block near it
    settle = next((i for i in range(first, last + 1) if abs(level[i] - median) <= 4 and i - first >= 5), first)
    fade = next((i for i in range(last, settle, -1) if level[i] >= median - 6), last)
    fade = min(fade, settle + int(SEARCH_SECONDS / BLOCK))
    usable = (settle, fade)

    strokes = onsets_of(level, top)
    strokes_in = [i for i in strokes if settle <= i <= fade]
    quiet = sum(1 for i in range(settle, fade + 1) if level[i] < median - 15) / max(1, fade - settle + 1)
    intervals = [b - a for a, b in zip(strokes_in, strokes_in[1:])]
    regular = False
    if len(intervals) >= 2:
        m = _mean(intervals)
        regular = math.sqrt(_mean([(x - m) ** 2 for x in intervals])) / m < 0.35
    advice = ""
    if len(strokes_in) >= 3 and quiet > 0.3:
        advice = ("Separate strokes with silence between them: better as variations (a WorkSounds Work row with an "
                  "interval, or a SoundEvent with several clips) than as a file loop.")

    # by default at least half of what can loop (up to 4 s): a longer loop repeats less
    default_min = min(LONG_ENOUGH, max(MIN_LOOP, 0.5 * (fade - settle) * BLOCK))
    min_b = max(int((min_s or default_min) / BLOCK), 2 * NEAR)
    max_b = int(max_s / BLOCK) if max_s else n
    if len(strokes_in) >= 3 and regular:
        cands = [max(0, i - 2) for i in strokes_in]   # cut 40 ms before a stroke: whole strokes in the loop
    else:
        step = max(1, (fade - settle) // MAX_CANDIDATES)
        cands = list(range(settle, fade + 1, step))
    pairs = []
    for a in cands:
        for b in cands:
            if not (min_b <= b - a <= max_b):
                continue
            lj, bj = _seam(level, bright, a, b)
            length = b - a
            # the seam first; then, between equal seams, the longer loop (it repeats less)
            pairs.append((lj + 0.7 * bj - LENGTH_WEIGHT * length * BLOCK, a, b, lj, bj))
    pairs.sort()
    chosen = []
    for _, a, b, lj, bj in pairs:
        if any(abs(a - c[0]) < 10 and abs(b - c[1]) < 10 for c in chosen):
            continue
        chosen.append((a, b, lj, bj))
        if len(chosen) == count:
            break
    xfade = DEFAULT_XFADE
    candidates = [{"start": round(a * BLOCK, 3), "end": round(b * BLOCK, 3),
                   "xfade": round(min(xfade, (b - a) * BLOCK / 2), 3),
                   "grade": grade(lj, bj), "levelJump": round(lj, 1), "brightJump": round(bj, 1)}
                  for a, b, lj, bj in chosen]
    if not candidates and not advice:
        advice = "No part of it is long and even enough to loop."
    return {"candidates": candidates, "strokes": len(strokes_in), "regular": regular, "advice": advice,
            "usable": [round(settle * BLOCK, 3), round(fade * BLOCK, 3)], "seconds": info["seconds"]}


# ---------------------------------------------------------------- saving

_LOOP_SUFFIX = re.compile(r"_Loop(-\d+)?$")


def loop_name(text):
    """A made loop's file name: letters, digits, '_' and a '-<n>' variation number, always ending '_Loop' or '_Loop-<n>'."""
    name = re.sub(r"[^A-Za-z0-9-]+", "_", text or "").strip("_-")
    return name if _LOOP_SUFFIX.search(name) else (name + "_Loop" if name else "")


def next_loop_name(base, project=PROJECT):
    """The first free '<Base>_Loop-<n>' (n from 1): the loops of one sound are numbered variations, one family, so the
    game's SoundEvent picks among them (RandomNoRepeat) and the Picker adds them all with F."""
    stem = _LOOP_SUFFIX.sub("", loop_name(base)) or "Made"
    n = 1
    while (Path(project) / MADE_DIR / f"{stem}_Loop-{n}.wav").exists():
        n += 1
    return f"{stem}_Loop-{n}"


def start_name(loop_file_name):
    """The start clip paired with a loop: X_Loop-2 -> X_Start-2, X_Loop -> X_Start."""
    return _LOOP_SUFFIX.sub(lambda m: "_Start" + (m.group(1) or ""), loop_file_name)


def can_start(points):
    """A made loop has a start when there is sound before it and the loop's first sample is the source's at `start` (the
    crossfade blended its end, side 'before'): the start then ends exactly where the loop begins."""
    return points["side"] == "before" and points["start"] >= MIN_START


def _write(path, wav):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".wav.tmp")
    tmp.write_bytes(wav.to_bytes())
    tmp.replace(path)


def save(path, start_s, end_s, xfade_s, name, overwrite=False, project=PROJECT, now=None, with_start=False):
    """Write the loop into the game (MADE_DIR) and its recipe (Docs/Audio/Loops/); returns the recipe. with_start also
    writes the source up to the loop's start as <Name>_Start[-n].wav: the game plays it once, then the loop (SoundEvent
    startClips), with no seam since the start ends on the frame before the loop's first."""
    file_name = loop_name(name)
    if not file_name:
        raise ValueError("a loop needs a name")
    target = Path(project) / MADE_DIR / f"{file_name}.wav"
    start_target = Path(project) / MADE_DIR / f"{start_name(file_name)}.wav"
    recipes = settings.RECIPES_DIR if Path(project) == PROJECT else Path(project) / settings.SOUND["loopRecipes"]
    recipe_path = recipes / f"{file_name}.json"
    if target.exists() and not overwrite:
        raise FileExistsError(f"{MADE_DIR}/{file_name}.wav exists")
    if with_start and start_target.exists() and not overwrite:
        raise FileExistsError(f"{MADE_DIR}/{start_target.name} exists")
    wav = Wav.read(resolve(project, path))
    loop, points = make_loop(wav, start_s, end_s, xfade_s)
    if with_start and not can_start(points):
        raise ValueError(f"no start for this loop: it needs {MIN_START} s of sound before it, ahead of the crossfade")
    seam = seam_at(resolve(project, path), points["start"], points["end"])
    _write(target, loop)
    start = None
    if with_start:
        frames = points["startFrame"]                  # exact: the seconds are rounded
        _write(start_target, Wav(wav.rate, wav.channels, wav.bits, wav.slice(0, frames)))
        start = f"{MADE_DIR}/{start_target.name}"
    recipe = {"loop": f"{MADE_DIR}/{file_name}.wav", "startClip": start, "source": path, **points,
              "seconds": round(loop.frames / loop.rate, 3), "seam": seam,
              "madeAt": (now or time.strftime("%Y-%m-%dT%H:%M:%S"))}
    recipe_path.parent.mkdir(parents=True, exist_ok=True)
    recipe_path.write_text(json.dumps(recipe, indent=2) + "\n", encoding="utf-8")
    return recipe


def main(argv=None):
    parser = argparse.ArgumentParser(description="Make a clip loop (F-29).")
    sub = parser.add_subparsers(dest="command", required=True)
    s = sub.add_parser("suggest", help="the best loop points of a clip")
    s.add_argument("path")
    s.add_argument("--min", type=float, dest="min_s")
    s.add_argument("--max", type=float, dest="max_s")
    v = sub.add_parser("save", help="make the loop and write it into the game")
    v.add_argument("path")
    v.add_argument("--start", type=float, required=True)
    v.add_argument("--end", type=float, required=True)
    v.add_argument("--xfade", type=float, default=DEFAULT_XFADE)
    v.add_argument("--name", required=True)
    v.add_argument("--overwrite", action="store_true")
    v.add_argument("--with-start", action="store_true", help="also save the clip before the loop, played once first")
    args = parser.parse_args(argv)
    if args.command == "suggest":
        print(json.dumps(suggest(resolve(PROJECT, args.path), args.min_s, args.max_s), indent=1))
    else:
        print(json.dumps(save(args.path, args.start, args.end, args.xfade, args.name, args.overwrite,
                              with_start=args.with_start), indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
