"""A minimal web player for renders/: list and listen.

    python -m spark_music serve --host 127.0.0.1 --port 8770

Standard library only. Serves the page, the render files (with HTTP Range so
audio can seek), and a small JSON API:

    GET  /api/renders          every render, newest first, with what made it

Pieces now come from the trained piano model (tools/generate_pieces.py writes
renders/<dir>/ with mix.wav, piece.mid, meta.json and sections.json). The old
stage/knob generator is retired, so the page has no "make one" form.
"""

from __future__ import annotations

import hashlib
import json
import sys
import re
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MIME = {".wav": "audio/wav", ".mid": "audio/midi", ".json": "application/json",
        ".txt": "text/plain; charset=utf-8"}
ERA_WORDS = {"baroque": "Baroque", "classical": "Classical", "romantic": "Romantic",
             "modern": "Early modern", "folk": "Folk / traditional"}


SHORT = {"fluid": "FluidR3 (old)", "upright_kw": "Kawai upright", "iowa_steinway": "Steinway B",
         "salamander": "Yamaha C5"}
DEFAULT_TAKE = "upright_kw"  # the player opens on this piano when a piece has it


def versioned(d: Path, rel: str, name: str) -> str:
    """A file URL that changes whenever the file does, so browsers can cache it forever."""
    return f"/files/{rel}/{name}?v={(d / name).stat().st_mtime_ns:x}"


def describe_render(d: Path, root: Path) -> dict | None:
    if not (d / "mix.wav").exists():
        return None
    meta = json.loads((d / "meta.json").read_text()) if (d / "meta.json").exists() else {}
    sections = json.loads((d / "sections.json").read_text()) if (d / "sections.json").exists() else []
    rel = d.relative_to(root).as_posix()
    mtime = (d / "mix.wav").stat().st_mtime
    cond = meta.get("conditioning", {})
    model = meta.get("model", {})
    sampling = meta.get("sampling", {})
    return {
        "id": rel,
        "title": meta.get("title") or rel,
        "created": meta.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(mtime)),
        "mtime": mtime,
        "order": meta.get("order", 0),
        "made_by": meta.get("made_by", "unknown"),
        "era": cond.get("era", ""),
        "era_name": ERA_WORDS.get(cond.get("era", ""), cond.get("era", "")),
        "composer": (cond.get("composer") or "").replace("_", " "),
        "seconds": meta.get("seconds", 0),
        "bars": meta.get("bars"),
        "summary": meta.get("summary", ""),
        "stats": meta.get("stats", {}),
        "model": f"{model.get('name', '?')} · {model.get('checkpoint', '?')}"
                 + (f" · step {model['step']}" if model.get("step") else "")
                 + (f" · val loss {model['val_loss']:.3f}" if model.get("val_loss") else ""),
        "sampling": ", ".join(f"{k} {v}" for k, v in sampling.items()),
        "note": meta.get("note", ""),
        "sections": sections,
        "takes": [{"label": t.get("label", t["bank"]), "short": SHORT.get(t["bank"], t["bank"]),
                   "url": versioned(d, rel, t["file"]), "default": t["bank"] == DEFAULT_TAKE}
                  for t in (meta.get("render", {}).get("takes") or []) if (d / t["file"]).exists()],
        "files": {
            "mix": versioned(d, rel, "mix.wav"),
            "midi": versioned(d, rel, "piece.mid") if (d / "piece.mid").exists() else None,
            "meta": versioned(d, rel, "meta.json") if (d / "meta.json").exists() else None,
        },
    }


def list_renders(root: Path) -> list[dict]:
    out = []
    if root.exists():
        for d in root.iterdir():
            if d.is_dir():
                try:
                    r = describe_render(d, root)
                except (OSError, ValueError, KeyError):
                    r = None
                if r:
                    out.append(r)
    # Newest day first; within a day, in the order the batch numbered them.
    return sorted(out, key=lambda r: (r["created"][:10], -r["order"], r["id"]), reverse=True)


# ------------------------------------------------------------------ http

def make_handler(root: Path):
    root = root.resolve()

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
                data = json.dumps(list_renders(root)).replace("</", "<\\/")
                extra = {}
                if f"sm_page={PAGE_VERSION}" not in (self.headers.get("Cookie") or ""):
                    # First visit since the player changed: drop anything this browser
                    # cached from older versions of the page.
                    extra = {"Clear-Site-Data": '"cache"',
                             "Set-Cookie": f"sm_page={PAGE_VERSION}; Path=/; Max-Age=31536000; SameSite=Lax"}
                self._send(200, PAGE.replace("/*INITIAL*/null", data).encode(), "text/html; charset=utf-8", extra)
            elif path == "/manifest.webmanifest":
                self._send(200, json.dumps(MANIFEST).encode(), "application/manifest+json",
                           {"Cache-Control": "no-cache"})
            elif path == "/sw.js":
                self._send(200, SW.encode(), "text/javascript; charset=utf-8", {"Cache-Control": "no-cache"})
            elif path in ("/icon-192.png", "/icon-512.png", "/apple-touch-icon.png", "/favicon.ico"):
                size = 512 if "512" in path else 192
                self._send(200, icon_png(size), "image/png", {"Cache-Control": "public, max-age=86400"})
            elif path == "/api/renders":
                self._json(list_renders(root))
            elif path.startswith("/files/"):
                self._file(path[len("/files/"):], versioned="v=" in query)
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            self._json({"error": "the stage/knob generator is retired; pieces come from the trained "
                                 "model (tools/generate_pieces.py)"}, 410)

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


# ------------------------------------------------------------------ PWA
# The player installs as an app (manifest + icon + service worker). The
# service worker never touches audio or the API: it only keeps the last page
# it saw, so an installed player still opens when the Spark is unreachable.

MANIFEST = {
    "name": "spark-music", "short_name": "spark-music", "start_url": "/", "scope": "/",
    "display": "standalone", "background_color": "#f7f6f3", "theme_color": "#3a5bd9",
    "description": "Pieces written by the spark-music model",
    "icons": [{"src": "/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any maskable"},
              {"src": "/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any maskable"}],
}

SW = r"""// spark-music service worker: offline fallback for the page only.
const CACHE = "sm-shell-v1";
self.addEventListener("install", () => self.skipWaiting());
self.addEventListener("activate", e => e.waitUntil(self.clients.claim()));
self.addEventListener("fetch", e => {
  if (e.request.mode !== "navigate") return;  // audio, API, icons: straight to the network
  e.respondWith(fetch(e.request).then(res => {
    const copy = res.clone();
    caches.open(CACHE).then(c => c.put("/", copy));
    return res;
  }).catch(() => caches.match("/")));
});
"""

_ICONS: dict[int, bytes] = {}


def icon_png(size: int) -> bytes:
    """A beamed pair of eighth notes on the accent colour, full-bleed (maskable)."""
    if size not in _ICONS:
        import io
        from PIL import Image, ImageDraw
        k = size / 512
        im = Image.new("RGB", (size, size), "#3a5bd9")
        d = ImageDraw.Draw(im)
        white = "#ffffff"
        for cx, cy in ((190, 340), (330, 310)):  # note heads (tilted ellipses approximated)
            d.ellipse([(cx - 48) * k, (cy - 34) * k, (cx + 48) * k, (cy + 34) * k], fill=white)
        d.rectangle([228 * k, 150 * k, 242 * k, 340 * k], fill=white)   # stems
        d.rectangle([368 * k, 120 * k, 382 * k, 310 * k], fill=white)
        d.polygon([(228 * k, 150 * k), (382 * k, 120 * k), (382 * k, 165 * k), (228 * k, 195 * k)], fill=white)  # beam
        buf = io.BytesIO()
        im.save(buf, "PNG")
        _ICONS[size] = buf.getvalue()
    return _ICONS[size]


def serve(root: Path, host: str = "127.0.0.1", port: int = 8770) -> None:
    root.mkdir(parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer((host, port), make_handler(root))
    print(f"spark-music player on http://{host}:{port}  (renders: {root.resolve()})")
    httpd.serve_forever()


# ------------------------------------------------------------------ page
# PAGE_VERSION (a hash of PAGE, defined after it) changes whenever the page does.

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>spark-music</title>
<link rel="manifest" href="/manifest.webmanifest">
<link rel="icon" href="/icon-192.png">
<link rel="apple-touch-icon" href="/apple-touch-icon.png">
<meta name="theme-color" content="#3a5bd9">
<style>
:root { --bg:#f7f6f3; --card:#fff; --ink:#1d1d1f; --mute:#6b6b70; --line:#e4e2dc; --accent:#3a5bd9;
  --baroque:#c9a86a; --classical:#8fb0d9; --romantic:#d98f8f; --modern:#9fc79a; --folk:#c2a3d6; --seg:#d9dde6; }
@media (prefers-color-scheme: dark) { :root { --bg:#141416; --card:#1e1e21; --ink:#ececef; --mute:#9a9aa2;
  --line:#2e2e33; --accent:#8ea6ff; --baroque:#8a6d33; --classical:#3f6a99; --romantic:#9a4a4a;
  --modern:#4f7e4a; --folk:#6f4f94; --seg:#34363d; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font:15px/1.45 system-ui, -apple-system, Segoe UI, sans-serif; }
main { max-width: 860px; margin: 0 auto; padding: 24px 16px 64px; }
h1 { font-size: 20px; margin: 0 0 2px; letter-spacing: -.01em; }
.sub { color: var(--mute); margin: 0 0 18px; font-size: 13px; }
.filters { display: flex; gap: 6px; flex-wrap: wrap; margin-bottom: 14px; }
.filters button { font: inherit; font-size: 13px; border: 1px solid var(--line); background: var(--card); color: var(--ink);
  border-radius: 999px; padding: 3px 11px; cursor: pointer; }
.filters button.on { background: var(--accent); border-color: var(--accent); color: #fff; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px; margin-bottom: 12px; }
.head { display: flex; justify-content: space-between; gap: 12px; align-items: baseline; flex-wrap: wrap; }
.title { font-weight: 600; }
.tag { font-size: 12px; padding: 1px 8px; border-radius: 999px; color: var(--ink); margin-right: 6px; display: inline-block; }
.tag.plain { border: 1px solid var(--line); color: var(--mute); }
.when { font-size: 12px; color: var(--mute); }
.tags { margin: 6px 0 2px; }
.facts { margin: 6px 0; font-size: 13px; }
.mute { color: var(--mute); font-size: 12px; }
.note { margin: 6px 0; font-size: 13px; color: var(--mute); font-style: italic; }
audio { width: 100%; margin-top: 8px; height: 36px; }
audio[hidden] { display: none; }
.timeline { display: flex; height: 22px; border-radius: 6px; overflow: hidden; margin-top: 8px; cursor: pointer; gap: 1px; }
.timeline div { background: var(--seg); font-size: 11px; line-height: 22px; padding: 0 4px; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; color: var(--mute); }
.timeline div.now { color: var(--ink); box-shadow: inset 0 -3px 0 var(--accent); }
.links { margin-top: 8px; font-size: 12px; }
.links a { color: var(--accent); margin-right: 10px; text-decoration: none; }
.empty { color: var(--mute); text-align: center; padding: 40px 0; }
.takes{display:flex;gap:6px;margin:8px 0 2px;flex-wrap:wrap}
.takes button { font: inherit; font-size: 12px; padding: 3px 10px; border-radius: 12px; cursor: pointer;
  border: 1px solid var(--line); background: var(--card); color: var(--ink); }
.takes button.on { background: var(--accent); border-color: var(--accent); color: #fff; }
</style></head><body><main>
<h1>spark-music</h1>
<p class="sub">Solo piano pieces written by a small transformer trained only on public-domain scores
(PDMX, composers who died before 1931, plus traditional tunes). Tags say what the model was asked for, not who wrote it:
every piece here is new music by the model.</p>
<div class="filters" id="filters"></div>
<div id="list"><div class="empty">Loading…</div></div>
</main>
<script>
const $ = s => document.querySelector(s);
let all = [], era = "", known = "";
const esc = s => String(s == null ? "" : s).replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const mmss = t => `${Math.floor(t/60)}:${String(Math.round(t%60)).padStart(2,"0")}`;

function card(r) {
  const tl = r.sections.map(x => `<div data-t="${x.start_sec}" title="bars ${x.from}–${x.to} · ${mmss(x.start_sec)}"
      style="flex:${Math.max(x.end_sec - x.start_sec, 0.5)}">${x.from}–${x.to}</div>`).join("");
  const d = r.takes.findIndex(t => t.default), on = d >= 0 ? d : Math.max(0, r.takes.length - 1);
  const tags = (r.era ? `<span class="tag" style="background:var(--${esc(r.era)})">${esc(r.era_name)}</span>` : "")
    + (r.composer ? `<span class="tag plain">in the manner of ${esc(r.composer)}</span>` : "")
    + `<span class="tag plain">${esc(r.made_by === "model" ? "model" : r.made_by)}</span>`;
  return `<div class="card" data-id="${esc(r.id)}">
    <div class="head"><div class="title">${esc(r.title)}</div>
      <div class="when">${mmss(r.seconds)}${r.bars ? ` · ${r.bars} bars` : ""}</div></div>
    <div class="tags">${tags}</div>
    ${r.summary ? `<div class="facts">${esc(r.summary)}</div>` : ""}
    ${r.note ? `<div class="note">${esc(r.note)}</div>` : ""}
    ${r.takes.length > 1 ? `<div class="takes">${r.takes.map((t, i) =>
      `<button data-i="${i}" title="${esc(t.label)}" class="${i === on ? "on" : ""}">${esc(t.short)}</button>`).join("")}</div>` : ""}
    ${(r.takes.length ? r.takes : [{url: r.files.mix}]).map((t, i) =>
      `<audio controls preload="none" src="${esc(t.url)}"${i === on ? "" : " hidden"}></audio>`).join("")}
    ${tl ? `<div class="timeline">${tl}</div>` : ""}
    <div class="mute" style="margin-top:6px">${esc(r.model)}${r.sampling ? " · " + esc(r.sampling) : ""}</div>
    <div class="links">${r.files.midi ? `<a href="${esc(r.files.midi)}">MIDI</a>` : ""}${r.files.meta ? `<a href="${esc(r.files.meta)}" target="_blank">meta.json</a>` : ""}</div>
  </div>`;
}

function wire(el) {
  const players = [...el.querySelectorAll("audio")], tl = el.querySelector(".timeline");
  let audio = players.find(a => !a.hidden) || players[0];
  const segs = tl ? [...tl.children] : [];
  players.forEach(p => {
    // Playing anything stops every other player on the page.
    p.onplay = () => document.querySelectorAll("audio").forEach(a => a !== p && a.pause());
    p.ontimeupdate = () => { if (p !== audio) return; const t = p.currentTime;
      segs.forEach(d => { const s = +d.dataset.t, n = d.nextElementSibling;
        d.classList.toggle("now", t >= s && (!n || t < +n.dataset.t)); }); };
  });
  const takes = el.querySelector(".takes");
  if (takes) takes.onclick = e => {
    const b = e.target.closest("button"); if (!b) return;
    const next = players[+b.dataset.i]; if (!next || next === audio) return;
    const t = audio.currentTime, playing = !audio.paused;
    audio.pause();
    takes.querySelectorAll("button").forEach(x => x.classList.toggle("on", x === b));
    audio.hidden = true; next.hidden = false; audio = next;
    if (t > 0) { try { next.currentTime = t; } catch (_) {} }
    if (playing) next.play().catch(() => {});
  };
  if (tl) tl.onclick = e => { const d = e.target.closest("[data-t]"); if (!d) return;
    audio.currentTime = +d.dataset.t; audio.play().catch(() => {}); };
}

function draw() {
  const eras = [...new Map(all.filter(r => r.era).map(r => [r.era, r.era_name])).entries()];
  $("#filters").innerHTML = eras.length > 1 ? [["", "All"], ...eras].map(([k, n]) =>
    `<button data-e="${esc(k)}" class="${k === era ? "on" : ""}">${esc(n)}</button>`).join("") : "";
  const rs = all.filter(r => !era || r.era === era);
  $("#list").innerHTML = rs.length ? rs.map(card).join("") : `<div class="empty">No pieces yet.</div>`;
  document.querySelectorAll(".card").forEach(wire);
}
$("#filters").onclick = e => { const b = e.target.closest("button"); if (!b) return;
  if ([...document.querySelectorAll("audio")].some(a => !a.paused)) return;
  era = b.dataset.e; draw(); };

function oops(msg) {
  // Show the error above the list without wiping pieces that did draw.
  let box = document.getElementById("oops");
  if (!box) { box = document.createElement("div"); box.id = "oops"; box.className = "empty";
    $("#list").before(box); }
  box.innerHTML = `The player hit an error: <code>${esc(msg)}</code>`;
}
// Only errors from this page: browser extensions inject scripts that can throw too.
window.addEventListener("error", e => { if (e.filename && e.filename.split("#")[0] === location.href.split("#")[0])
  oops(`${e.message} (line ${e.lineno}:${e.colno})`); });
window.addEventListener("unhandledrejection", e => { const st = String(e.reason && (e.reason.stack || e.reason));
  if (!/extension:\/\//.test(st)) oops("unhandled: " + st); });

function show(rs) {
  const sig = rs.map(r => r.id).join("|");
  if (sig === known) return;
  if ([...document.querySelectorAll("audio")].some(a => !a.paused)) return;  // try again next refresh
  known = sig; all = rs; draw();
}

async function load() {
  // Refresh in the background; if the browser blocks it, keep what the page came with.
  let rs;
  try {
    const res = await fetch("/api/renders", {cache: "no-store"});
    if (!res.ok) return;
    rs = await res.json();
  } catch (e) { console.warn("piece list refresh failed:", e); return; }
  return show(rs);
}
if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(e => console.warn("service worker:", e));
const INITIAL = /*INITIAL*/null;
if (INITIAL) show(INITIAL); else load();
setInterval(load, 15000);
</script></body></html>
"""


PAGE_VERSION = hashlib.sha1(PAGE.encode()).hexdigest()[:10]
