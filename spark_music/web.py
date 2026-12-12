"""A small web player for renders/: listen, rate, take notes. Installable as a PWA.

    python -m spark_music serve --host 127.0.0.1 --port 8770

Standard library only. Serves the page (spark_music/player/), the render files
(with HTTP Range so audio can seek), the PWA files (manifest, service worker,
icons) and a small JSON API:

    GET  /api/renders          every render, newest first, with what made it and its opinion
    POST /api/events           {"session", "events": [...]} -> appended to the taste log
    GET  /api/studio           studio options (eras, composers, keys, roles) and recent drafts
    GET  /api/studio/draft?id=
    POST /api/studio/<action>  new, candidates, choose, edit, preview, save (spark_music/studio.py)
    GET  /api/discover[?id=]   a Discover piece, or the recent ones
    POST /api/discover/<action> new, options, place, copy, clear, save (spark_music/discover.py)

Pieces come from the trained piano model (tools/generate_pieces.py writes
renders/<dir>/ with mix.wav, piece.mid, meta.json and sections.json). Ratings,
notes and playback go to the append-only taste event log (spark_music/taste.py,
data/taste/events.jsonl; see docs/taste-data.md). A piece's current rating and
note are folded from that log.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .studio import Studio
from .taste import SESSION_RE, TasteLog

MIME = {".wav": "audio/wav", ".mid": "audio/midi", ".json": "application/json",
        ".txt": "text/plain; charset=utf-8", ".png": "image/png", ".svg": "image/svg+xml",
        ".webmanifest": "application/manifest+json", ".js": "text/javascript; charset=utf-8"}
ERA_WORDS = {"baroque": "Baroque", "classical": "Classical", "romantic": "Romantic",
             "modern": "Early modern", "folk": "Folk / traditional"}

SHORT = {"fluid": "FluidR3 (old)", "upright_kw": "Kawai upright", "iowa_steinway": "Steinway B",
         "salamander": "Yamaha C5"}
DEFAULT_TAKE = "upright_kw"  # the player opens on this piano when a piece has it

PLAYER = Path(__file__).with_name("player")


def versioned(d: Path, rel: str, name: str) -> str:
    """A file URL that changes whenever the file does, so browsers can cache it forever."""
    return f"/files/{rel}/{name}?v={(d / name).stat().st_mtime_ns:x}"


# ------------------------------------------------------------------ keys

PITCH = {"C": 0, "C#": 1, "Db": 1, "D": 2, "D#": 3, "Eb": 3, "E": 4, "F": 5, "F#": 6, "Gb": 6,
         "G": 7, "G#": 8, "Ab": 8, "A": 9, "A#": 10, "Bb": 10, "B": 11, "Cb": 11}


def key_set(name: str) -> int | None:
    """The pitch classes of a key's scale as a 12-bit mask ("E major", "C# minor")."""
    m = re.fullmatch(r"\s*([A-G][#b]?)\s+(major|minor)\s*", name or "")
    if not m or m.group(1) not in PITCH:
        return None
    tonic = PITCH[m.group(1)]
    if m.group(2) == "minor":
        tonic = (tonic + 3) % 12  # natural minor shares its notes with the relative major
    return sum(1 << ((tonic + s) % 12) for s in (0, 2, 4, 5, 7, 9, 11))


def key_check(written: str, stats: dict) -> dict | None:
    """Flag a piece whose notes fit a different scale than the key it was written in.

    Relative keys (E major / C# minor) use the same notes, so they don't count."""
    best = stats.get("best_key") or ""
    a, b = key_set(written), key_set(best)
    if a is None or b is None or a == b:
        return None
    return {"written": written, "fits": best, "share": stats.get("scale_consistency")}


# ------------------------------------------------------------------ pieces

def batch_of(meta: dict) -> dict:
    """Which batch a piece belongs to: meta["batch"], else "Batch N" at the start of its note."""
    model = (meta.get("model") or {}).get("name", "?")
    b = meta.get("batch")
    if b is None:
        m = re.match(r"\s*Batch\s+(\d+)", meta.get("note") or "", re.I)
        b = int(m.group(1)) if m else None
    day = (meta.get("created") or "")[:10]
    label = f"Batch {b}" if b is not None else day or "Unbatched"
    return {"key": f"{model}|{b if b is not None else day}", "label": label, "model": model}


def lineup_of(meta: dict) -> str:
    """What plays the piece, in words: "Solo piano", or the ensemble name from its title."""
    lineup = (meta.get("conditioning") or {}).get("lineup") or ["piano"]
    if lineup == ["piano"]:
        return "Solo piano"
    parts = (meta.get("title") or "").split(" · ")
    return parts[1] if len(parts) >= 3 else ", ".join(lineup).capitalize()


def describe_render(d: Path, root: Path, opinions: dict | None = None) -> dict | None:
    if not (d / "mix.wav").exists():
        return None
    meta = json.loads((d / "meta.json").read_text()) if (d / "meta.json").exists() else {}
    sections = json.loads((d / "sections.json").read_text()) if (d / "sections.json").exists() else []
    rel = d.relative_to(root).as_posix()
    mtime = (d / "mix.wav").stat().st_mtime
    cond = meta.get("conditioning", {})
    model = meta.get("model", {})
    sampling = meta.get("sampling", {})
    stats = meta.get("stats", {}) or {}
    summary = meta.get("summary", "")
    written = summary.split(" · ")[0] if summary else ""
    created = meta.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(mtime))
    return {
        "id": rel,
        "title": meta.get("title") or rel,
        "created": created,
        "mtime": mtime,
        "order": meta.get("order", 0),
        "made_by": meta.get("made_by", "unknown"),
        "batch": batch_of({**meta, "created": created}),
        "era": cond.get("era", ""),
        "era_name": ERA_WORDS.get(cond.get("era", ""), cond.get("era", "")),
        "composer": (cond.get("composer") or "").replace("_", " "),
        "lineup": lineup_of(meta),
        "solo": lineup_of(meta) == "Solo piano",
        "seconds": meta.get("seconds", 0),
        "bars": meta.get("bars"),
        "summary": summary,
        "stats": stats,
        "key_check": key_check(written, stats),
        "model": f"{model.get('name', '?')} · {model.get('checkpoint', '?')}"
                 + (f" · step {model['step']}" if model.get("step") else "")
                 + (f" · val loss {model['val_loss']:.3f}" if model.get("val_loss") else ""),
        "sampling": ", ".join(f"{k} {v}" for k, v in sampling.items()),
        "note": meta.get("note", ""),
        "opinion": {"rating": 0, "note": "", "updated": None, **((opinions or {}).get(rel) or {})},
        "sections": sections,
        "takes": [{"bank": t["bank"], "label": t.get("label", t["bank"]),
                   "short": SHORT.get(t["bank"], t["bank"]),
                   "url": versioned(d, rel, t["file"]), "default": t["bank"] == DEFAULT_TAKE}
                  for t in (meta.get("render", {}).get("takes") or []) if (d / t["file"]).exists()],
        "files": {
            "mix": versioned(d, rel, "mix.wav"),
            "midi": versioned(d, rel, "piece.mid") if (d / "piece.mid").exists() else None,
            "meta": versioned(d, rel, "meta.json") if (d / "meta.json").exists() else None,
        },
    }


def list_renders(root: Path, taste: TasteLog | None = None) -> list[dict]:
    out = []
    opinions = taste.opinions() if taste else {}
    if root.exists():
        for d in root.iterdir():
            if d.is_dir():
                try:
                    r = describe_render(d, root, opinions)
                except (OSError, ValueError, KeyError):
                    r = None
                if r:
                    out.append(r)
    # Newest day first; within a day, in the order the batch numbered them.
    return sorted(out, key=lambda r: (r["created"][:10], -r["order"], r["id"]), reverse=True)


# ------------------------------------------------------------------ page + PWA files

def _load_player() -> tuple[str, str, dict[str, bytes]]:
    page = (PLAYER / "index.html").read_text()
    statics = {p.name: p.read_bytes() for p in PLAYER.iterdir()
               if p.is_file() and p.name not in ("index.html", "sw.js")}
    version = hashlib.sha1(page.encode() + b"".join(statics[k] for k in sorted(statics))
                           + (PLAYER / "sw.js").read_bytes()).hexdigest()[:10]
    page = page.replace("__VERSION__", version)
    statics["sw.js"] = (PLAYER / "sw.js").read_text().replace("__VERSION__", version).encode()
    return page, version, statics


PAGE, PAGE_VERSION, STATIC = _load_player()


# ------------------------------------------------------------------ http

STUDIO_ACTIONS = ("new", "candidates", "choose", "edit", "preview", "save")
DISCOVER_ACTIONS = ("new", "options", "place", "copy", "clear", "save")


def make_handler(root: Path, taste: TasteLog, studio: Studio | None = None):
    from .listening_check import Checks
    root = root.resolve()
    from .discover import Discover
    studio = studio or Studio(root, taste)
    checks = Checks(root, taste)
    discover = Discover(root, taste, studio)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            rng = self.headers.get("Range", "") if hasattr(self, "headers") and self.headers else ""
            sys.stderr.write(f"{self.address_string()} {time.strftime('%H:%M:%S')} {fmt % args}"
                             f"{' ' + rng if rng else ''}\n")
            sys.stderr.flush()

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            extra = dict(extra or {})
            self.send_header("Cache-Control", extra.pop("Cache-Control", "no-store"))
            for k, v in extra.items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                try:
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass  # the browser stopped this download (seek, switch, pause)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj).encode(), "application/json")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path, _, query = self.path.partition("?")
            if path in ("/", "/index.html"):
                # The piece list goes into the page itself, so the page works even where
                # a browser or extension blocks its follow-up fetch to a tailnet address.
                data = json.dumps(list_renders(root, taste)).replace("</", "<\\/")
                extra = {}
                if f"sm_page={PAGE_VERSION}" not in (self.headers.get("Cookie") or ""):
                    # First visit since the player changed: drop anything this browser
                    # cached from older versions of the page.
                    extra = {"Clear-Site-Data": '"cache"',
                             "Set-Cookie": f"sm_page={PAGE_VERSION}; Path=/; Max-Age=31536000; SameSite=Lax"}
                self._send(200, PAGE.replace("/*INITIAL*/null", data).encode(), "text/html; charset=utf-8", extra)
            elif path == "/api/renders":
                self._json(list_renders(root, taste))
            elif path == "/api/studio":
                self._json({"options": studio.options(), "drafts": studio.drafts()})
            elif path == "/api/check":
                from urllib.parse import parse_qs
                try:
                    self._json(checks.view((parse_qs(query).get("set") or [None])[0]))
                except ValueError as e:
                    self._json({"error": str(e)}, 404)
            elif path == "/api/discover":
                from urllib.parse import parse_qs
                pid = (parse_qs(query).get("id") or [None])[0]
                try:
                    self._json(discover.view(discover.load(pid)) if pid else {"pieces": discover.pieces()})
                except ValueError as e:
                    self._json({"error": str(e)}, 404)
            elif path == "/api/studio/draft":
                from urllib.parse import parse_qs
                try:
                    self._json(studio.view(studio.load((parse_qs(query).get("id") or [""])[0])))
                except ValueError as e:
                    self._json({"error": str(e)}, 404)
            elif path.startswith("/files/"):
                self._file(path[len("/files/"):], versioned="v=" in query)
            elif path == "/favicon.ico":
                self._send(200, STATIC["icon-192.png"], "image/png", {"Cache-Control": "public, max-age=86400"})
            elif path.lstrip("/") in STATIC:
                name = path.lstrip("/")
                # The service worker must revalidate so a new player version reaches phones.
                cache = {"Cache-Control": "no-cache"} if name == "sw.js" else \
                        {"Cache-Control": "public, max-age=86400"}
                self._send(200, STATIC[name], MIME.get(Path(name).suffix, "application/octet-stream"), cache)
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            path = self.path.partition("?")[0]
            if path == "/api/opinion":
                return self._json({"error": "ratings and notes now go to POST /api/events "
                                            "(the taste event log); reload the player"}, 410)
            if path.startswith("/api/studio/") and path.rsplit("/", 1)[1] in STUDIO_ACTIONS:
                return self._studio(path.rsplit("/", 1)[1])
            if path.startswith("/api/discover/") and path.rsplit("/", 1)[1] in DISCOVER_ACTIONS:
                return self._discover(path.rsplit("/", 1)[1])
            if path == "/api/check/answer":
                try:
                    n = int(self.headers.get("Content-Length") or 0)
                    if n > 4_000:
                        raise ValueError("too large")
                    body = json.loads(self.rfile.read(n) or b"{}")
                    session = body.get("session") if isinstance(body, dict) else None
                    if not isinstance(session, str) or not SESSION_RE.match(session):
                        raise ValueError("session must be a short id")
                    return self._json(checks.answer(body, session))
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
            if path != "/api/events":
                return self._json({"error": "not found"}, 404)
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 256_000:
                    raise ValueError("too large")
                # sendBeacon posts text/plain, so the body is parsed whatever its type.
                events = taste.validate(json.loads(self.rfile.read(n) or b"{}"), root, PAGE_VERSION)
                taste.append(events)
            except ValueError as e:  # includes bad JSON
                return self._json({"error": str(e)}, 400)
            except OSError as e:
                return self._json({"error": f"could not save: {e}"}, 500)
            pieces = {e["piece"] for e in events if "piece" in e}
            self._json({"saved": len(events), "opinions": {p: taste.opinion(p) for p in pieces}})

        def _studio(self, action: str):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 16_000:
                    raise ValueError("too large")
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected an object")
                session = body.get("session")
                if not isinstance(session, str) or not SESSION_RE.match(session):
                    raise ValueError("session must be a short id")
                did = body.get("draft")
                if action == "new":
                    out = studio.view(studio.new(body.get("settings") or {}))
                elif action == "candidates":
                    out = studio.candidates(did, session, body.get("extra"))
                elif action == "choose":
                    out = studio.choose(did, body.get("pick"), session, body.get("heard"))
                elif action == "edit":
                    out = studio.edit(did, body.get("action"), session, body.get("bar"))
                elif action == "preview":
                    out = studio.preview(did)
                else:
                    out = studio.save(did, session)
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            except RuntimeError as e:  # the model can't run (no checkpoint, GPU busy)
                return self._json({"error": str(e)}, 503)
            self._json(out)

        def _discover(self, action: str):
            try:
                n = int(self.headers.get("Content-Length") or 0)
                if n > 4_000:
                    raise ValueError("too large")
                body = json.loads(self.rfile.read(n) or b"{}")
                if not isinstance(body, dict):
                    raise ValueError("expected an object")
                session = body.get("session")
                if not isinstance(session, str) or not SESSION_RE.match(session):
                    raise ValueError("session must be a short id")
                pid = body.get("id")
                if action == "new":
                    out = discover.new(session)
                elif action == "options":
                    out = discover.options(pid, body.get("col"), session, bool(body.get("fresh")))
                elif action == "place":
                    out = discover.place(pid, body.get("col"), body.get("round"), body.get("pick"), session,
                                         body.get("heard"), body.get("to"))
                elif action == "copy":
                    out = discover.copy(pid, body.get("from"), body.get("to"), session)
                elif action == "clear":
                    out = discover.clear(pid, body.get("col"), session)
                else:
                    out = discover.save(pid, session)
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
            except RuntimeError as e:
                return self._json({"error": str(e)}, 503)
            self._json(out)

        def _file(self, rel: str, versioned: bool = False):
            from urllib.parse import unquote
            f = (root / unquote(rel)).resolve()
            if root not in f.parents or not f.is_file():
                return self._send(404, b"not found", "text/plain")
            size = f.stat().st_size
            cache = {"Cache-Control": "public, max-age=31536000, immutable"} if versioned else {}
            ctype = MIME.get(f.suffix, "application/octet-stream")
            rng = re.match(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            if rng and (rng.group(1) or rng.group(2)):
                if rng.group(1):
                    start = int(rng.group(1))
                    end = min(int(rng.group(2)) if rng.group(2) else size - 1, size - 1)
                else:
                    start, end = max(size - int(rng.group(2)), 0), size - 1
                if start > end:
                    return self._send(416, b"", ctype, {"Content-Range": f"bytes */{size}"})
                with open(f, "rb") as fh:
                    fh.seek(start)
                    body = fh.read(end - start + 1)
                return self._send(206, body, ctype, {"Content-Range": f"bytes {start}-{end}/{size}",
                                                     "Accept-Ranges": "bytes", **cache})
            self._send(200, f.read_bytes(), ctype, {"Accept-Ranges": "bytes", **cache})

    return Handler


def serve(root: Path, host: str = "127.0.0.1", port: int = 8770, taste_dir: Path = Path("data/taste"),
          studio_ckpt: str = "data/raw/models/v3_1-50m/best.pt") -> None:
    root.mkdir(parents=True, exist_ok=True)
    taste = TasteLog(taste_dir)
    httpd = ThreadingHTTPServer((host, port), make_handler(root, taste, Studio(root, taste, studio_ckpt)))
    print(f"spark-music player on http://{host}:{port}  (renders: {root.resolve()}, "
          f"taste log: {taste.path.resolve()}, page {PAGE_VERSION})")
    httpd.serve_forever()
