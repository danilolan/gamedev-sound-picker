"""The Sound Picker (F-29 task 29-3): a local page to hear every clip fast and pick the clips of each sound need.

Start: start.cmd (or python server.py) and open http://localhost on the project's sound.port
Standard library only. Serves ui/, the clips under Assets/ (with byte ranges, for seeking), the catalog and the needs;
writes only a need's pick (needs.set_pick), the needs the owner adds (needs.new_need) and the sounds the owner brings in
(imports.add).
"""
import json
import mimetypes
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import catalog  # noqa: E402
import types_of_sound  # noqa: E402
import imports  # noqa: E402
import loops  # noqa: E402
import needs  # noqa: E402
import project  # noqa: E402

PORT = project.PORT
UI = ROOT / "ui"
LOCK = threading.Lock()
STATE = {"catalog": None, "needs_dir": needs.NEEDS_DIR, "repo": catalog.REPO, "cache": catalog.CACHE}

# the catalog fields the page needs (the full rows stay on disk)
CLIP_FIELDS = ("path", "name", "pack", "folder", "family", "familySize", "seconds", "shape", "loudDb", "peakDb",
               "onsets", "env", "used", "usedBy", "copyOf", "channels", "bits", "rate")


def get_catalog(rebuild=False):
    with LOCK:
        if rebuild or STATE["catalog"] is None:
            STATE["catalog"] = catalog.build(STATE["repo"], STATE["cache"], log=lambda m: print(m, flush=True))
        return STATE["catalog"]


def audio_file(path):
    """The file of a clip path under Assets/ or a library, or None (never a path outside it or a non-audio file)."""
    if not path or not path.lower().endswith(catalog.AUDIO_EXTENSIONS):
        return None
    library = project.library_root(path)
    if library:
        top, full = library[0].resolve(), project.resolve(STATE["repo"], path).resolve()
    elif path.startswith("Assets/"):
        top, full = (STATE["repo"] / "Assets").resolve(), (STATE["repo"] / path).resolve()
    else:
        return None
    if top not in full.parents or not full.is_file():
        return None
    return full


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _json(self, value, code=200):
        body = json.dumps(value, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _file(self, full, cache=False):
        size = full.stat().st_size
        start, end = 0, size - 1
        header = self.headers.get("Range")
        if header and header.startswith("bytes="):
            a, _, b = header[6:].split(",")[0].partition("-")
            if a:
                start, end = int(a), int(b) if b else size - 1
            elif b:
                start = max(0, size - int(b))
            end = min(end, size - 1)
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
        length = end - start + 1
        self.send_response(206 if header else 200)
        self.send_header("Content-Type", mimetypes.guess_type(full.name)[0] or "application/octet-stream")
        self.send_header("Content-Length", str(length))
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Cache-Control", "max-age=3600" if cache else "no-cache")
        if header:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        with open(full, "rb") as f:
            f.seek(start)
            left = length
            while left > 0:
                chunk = f.read(min(1 << 20, left))
                if not chunk:
                    break
                self.wfile.write(chunk)
                left -= len(chunk)

    def do_GET(self):
        try:
            url = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/api/catalog":
                cat = get_catalog()
                clips = [dict({k: r[k] for k in CLIP_FIELDS if k in r}, listed=catalog.listed(r), type=types_of_sound.type_of(r))
                         for r in cat["clips"] if "error" not in r]
                return self._json({"builtAt": cat.get("builtAt"), "clips": clips})
            if url.path == "/api/search":
                rows = catalog.search(
                    get_catalog(), q.get("q", ""),
                    float(q["min"]) if q.get("min") else None, float(q["max"]) if q.get("max") else None,
                    q.get("shape") or None, None, q.get("unused") == "1", q.get("families") == "1",
                    int(q.get("limit", "0")), q.get("folder") or None)
                return self._json([r["path"] for r in rows])
            if url.path == "/api/loop/name":
                return self._json({"name": loops.next_loop_name(q.get("base", ""), STATE["repo"])})
            if url.path in ("/api/loop/suggest", "/api/loop/render"):
                rel = unquote(q.get("path", ""))
                full = audio_file(rel)
                if full is None:
                    return self._json({"error": "not a clip under Assets/"}, 404)
                if url.path == "/api/loop/suggest":
                    return self._json(loops.suggest(full, float(q["min"]) if q.get("min") else None,
                                                    float(q["max"]) if q.get("max") else None))
                loop, points = loops.make_loop(loops.Wav.read(full), float(q["start"]), float(q["end"]),
                                               float(q.get("xfade", loops.DEFAULT_XFADE)))
                body = loop.to_bytes()
                seam = loops.seam_at(full, points["start"], points["end"])
                points["canStart"] = loops.can_start(points)
                self.send_response(200)
                self.send_header("Content-Type", "audio/wav")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Loop", json.dumps({**points, "seam": seam}))
                self.end_headers()
                self.wfile.write(body)
                return
            if url.path == "/api/needs":
                return self._json(needs.load_all(STATE["needs_dir"]))
            if url.path == "/api/downloads":
                return self._json(imports.recent())
            if url.path == "/audio":
                rel = q.get("path", "")
                full = imports.download_file(rel) or audio_file(unquote(rel))
                if full is None:
                    return self._json({"error": "not a clip under Assets/"}, 404)
                return self._file(full, cache=True)
            rel = "index.html" if url.path in ("/", "") else url.path.lstrip("/")
            full = (UI / rel).resolve()
            if UI.resolve() in full.parents and full.is_file():
                return self._file(full)
            self._json({"error": "not found"}, 404)
        except (BrokenPipeError, ConnectionResetError):
            pass
        except (KeyError, ValueError) as e:     # a missing or impossible parameter (loop points), a clip not loopable
            self._json({"error": str(e)}, 400)
        except Exception as e:  # the page shows the message
            traceback.print_exc()
            self._json({"error": str(e)}, 500)

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            url = urlparse(self.path)
            if url.path == "/api/import":
                # another site cannot send audio/wav here without asking first, and this server never says yes
                if self.headers.get("Content-Type") != "audio/wav" or not 0 < length <= imports.MAX_BYTES:
                    self.close_connection = True
                    return self._json({"error": "send one WAV file, up to 200 MB"}, 400)
                data = self.rfile.read(length)
                q = {k: v[0] for k, v in parse_qs(url.query).items()}
                cat = get_catalog()
                with LOCK:
                    need, clip = imports.add(q.get("need", ""), q.get("source", ""), data, STATE["needs_dir"],
                                             how=q.get("how", "")[:300])
                    catalog.add(cat, clip, STATE["repo"], STATE["cache"])
                return self._json({"need": need, "clip": clip})
            body = json.loads(self.rfile.read(length) or b"{}")
            path = urlparse(self.path).path
            if path == "/api/pick":
                for clip in body.get("clips", []) + body.get("startClips", []):
                    if audio_file(clip) is None:
                        return self._json({"error": f"not a clip here: {clip}"}, 400)
                need = needs.set_pick(body["id"], body.get("clips", []), body.get("volumeDb", 0.0),
                                      body.get("loop", False), body.get("note", ""), STATE["needs_dir"],
                                      start_clips=body.get("startClips", []))
                return self._json(need)
            if path == "/api/need":
                need = needs.new_need(body.get("title", ""), body.get("area", ""), body.get("kind", "action"),
                                      body.get("note", ""), STATE["needs_dir"])
                return self._json(need)
            if path == "/api/loop/save":
                if audio_file(body.get("path", "")) is None:
                    return self._json({"error": "not a clip under Assets/"}, 400)
                try:
                    recipe = loops.save(body["path"], float(body["start"]), float(body["end"]),
                                        float(body.get("xfade", loops.DEFAULT_XFADE)), body.get("name", ""),
                                        bool(body.get("overwrite")), STATE["repo"],
                                        with_start=bool(body.get("withStart")))
                except FileExistsError as e:
                    return self._json({"error": str(e), "exists": True}, 409)
                get_catalog(rebuild=True)          # the new loop shows in the library at once
                return self._json(recipe)
            if path == "/api/rebuild":
                cat = get_catalog(rebuild=True)
                return self._json({"clips": len(cat["clips"]), "builtAt": cat.get("builtAt")})
            self._json({"error": "not found"}, 404)
        except needs.NeedError as e:
            self._json({"error": str(e)}, 400)
        except (KeyError, ValueError) as e:
            self._json({"error": f"bad request: {e}"}, 400)
        except Exception as e:
            traceback.print_exc()
            self._json({"error": str(e)}, 500)


def serve(port=PORT, open_browser=True):
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    get_catalog()
    url = f"http://localhost:{port}"
    print(f"Sound Picker on {url} (Ctrl+C stops it)", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    serve(open_browser="--no-browser" not in sys.argv)
