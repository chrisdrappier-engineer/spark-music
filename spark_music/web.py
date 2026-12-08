"""A minimal web player for renders/: list, listen, and make new clips.

    python -m spark_music serve --host 127.0.0.1 --port 8770

Standard library only. Serves the page, the render files (with HTTP Range so
audio can seek), and a small JSON API:

    GET  /api/renders          every render, newest first, with a description
    POST /api/generate         {"mode": "stage"|"describe", "stage", "text", "seed"}
    GET  /api/jobs             renders in progress or failed
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .settings import Settings

STAGE_NAMES = {1: "Avant-garde", 2: "Scene", 3: "Industry", 4: "Traditionalist"}
VOICE_WORDS = {
    "fm": "FM synth", "pluck": "plucked string", "clarinet": "clarinet", "flute": "flute",
    "bowed": "bowed string", "pad": "pad", "epiano": "electric piano", "organ": "organ",
    "sub": "sub", "acid": "acid",
    "clean_guitar": "clean guitar", "acoustic_guitar": "acoustic guitar",
    "power_guitar": "power guitar", "overdrive": "overdriven guitar", "sax": "alto sax",
    "tenor_sax": "tenor sax", "muted_trumpet": "muted trumpet", "horn": "French horn",
    "horns": "brass section", "strings": "string section", "hammond": "Hammond organ",
    "electric": "electric", "picked": "picked", "upright": "upright", "fretless": "fretless",
}
MIME = {".wav": "audio/wav", ".mid": "audio/midi", ".json": "application/json",
        ".txt": "text/plain; charset=utf-8"}


# ------------------------------------------------------------------ describing a render

def _feel(s: dict) -> list[str]:
    words = []
    if s.get("compression", 0) >= 0.7:
        words.append("compressed")
    if s.get("grit", 0) >= 0.45:
        words.append("gritty")
    if s.get("swing", 0) >= 0.25:
        words.append("swung")
    if s.get("syncopation", 0) >= 0.6:
        words.append("syncopated")
    if s.get("tempo_drift", 0) >= 0.3:
        words.append("loose tempo")
    if s.get("microtonal_drift_cents", 0) >= 10:
        words.append("out of tune")
    if s.get("reverb", 0) >= 0.5:
        words.append("roomy")
    elif s.get("reverb", 1) <= 0.2:
        words.append("dry")
    if s.get("melody_wander", 0) >= 0.7:
        words.append("wandering melody")
    if s.get("repetition", 0) >= 0.75:
        words.append("hooky")
    return words


def _sections(d: Path, s: dict) -> list[dict]:
    f = d / "sections.json"
    if f.exists():
        return json.loads(f.read_text())
    f = d / "sections.txt"
    out = []
    if f.exists():
        for line in f.read_text().splitlines():
            m = re.match(r"bar\s+(\d+)\s+(\d+) bars\s+(.*) \((\w+)\)", line)
            if m:
                out.append({"label": m.group(3), "role": m.group(4),
                            "start_bar": int(m.group(1)) - 1, "bars": int(m.group(2))})
    if not out:
        out = [{"label": "Loop", "role": "loop", "start_bar": 0, "bars": s.get("bars", 8)}]
    return out


def describe_render(d: Path, root: Path) -> dict | None:
    sf = d / "settings.json"
    if not (d / "mix.wav").exists() or not sf.exists():
        return None
    s = json.loads(sf.read_text())
    meta = json.loads((d / "meta.json").read_text()) if (d / "meta.json").exists() else {}
    if not meta.get("prompt") and (d / "reason.txt").exists():
        text, _, reason = (d / "reason.txt").read_text().partition("\n\nmodel: ")
        meta.setdefault("made_by", "describe")
        meta.update(prompt=text.strip(), model_reason=reason.strip())
    bpm = float(s.get("tempo_bpm", 120))
    secs_per_bar = 4 * 60 / bpm
    sections = _sections(d, s)
    for x in sections:
        x["start_sec"] = round(x["start_bar"] * secs_per_bar, 2)
        x["end_sec"] = round((x["start_bar"] + x["bars"]) * secs_per_bar, 2)
    stage = int(s.get("stage", 3))
    seconds = meta.get("seconds") or (sections[-1]["end_sec"] if sections else 0)
    voices = (f"{VOICE_WORDS.get(s.get('lead_voice'), s.get('lead_voice'))} lead, "
              f"{VOICE_WORDS.get(s.get('chord_voice'), s.get('chord_voice'))} chords, "
              f"{VOICE_WORDS.get(s.get('bass_voice'), s.get('bass_voice'))} bass, "
              + ("synth drums" if s.get("drum_kit", "synth") == "synth"
                 else f"{s.get('drum_kit')} kit"))
    form = s.get("form", "")
    form_words = (f"form sampled from {STAGE_NAMES.get(stage, '').lower()}-stage statistics "
                  f"(strictness {s.get('form_temperature', 1):.2g})" if form == "sampled"
                  else f"{form} template")
    rel = d.relative_to(root).as_posix()
    mtime = (d / "mix.wav").stat().st_mtime
    return {
        "id": rel,
        "created": meta.get("created") or time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(mtime)),
        "mtime": mtime,
        "made_by": meta.get("made_by", "stage" if rel.startswith("stage") or "stage" in rel else "unknown"),
        "prompt": meta.get("prompt", ""),
        "model_reason": meta.get("model_reason", ""),
        "stage": stage,
        "stage_name": STAGE_NAMES.get(stage, "?"),
        "seed": s.get("seed"),
        "seconds": seconds,
        "summary": f"{s.get('key')} {str(s.get('scale', '')).replace('_', ' ')} · {bpm:.0f} bpm · {voices}",
        "feel": _feel(s),
        "form": form_words,
        "sections": sections,
        "files": {
            "mix": f"/files/{rel}/mix.wav",
            "midi": f"/files/{rel}/piece.mid" if (d / "piece.mid").exists() else None,
            "settings": f"/files/{rel}/settings.json",
            "stems": [f"/files/{rel}/stems/{p.name}" for p in sorted((d / "stems").glob("*.wav"))]
            if (d / "stems").exists() else [],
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
    return sorted(out, key=lambda r: r["mtime"], reverse=True)


# ------------------------------------------------------------------ jobs

class Jobs:
    """Renders run one at a time in a background thread."""

    def __init__(self, root: Path):
        self.root = root
        self.lock = threading.Lock()
        self.jobs: list[dict] = []
        self.run_lock = threading.Lock()

    def submit(self, req: dict) -> dict:
        mode = req.get("mode", "stage")
        seed = req.get("seed")
        seed = int(seed) if str(seed or "").strip().lstrip("-").isdigit() else random.randint(1, 99999)
        job = {"id": f"job{int(time.time() * 1000)}", "mode": mode, "seed": seed,
               "stage": int(req.get("stage") or 3), "text": str(req.get("text", "")).strip()[:500],
               "state": "queued", "error": ""}
        if mode == "describe" and not job["text"]:
            raise ValueError("describe needs some text")
        with self.lock:
            self.jobs = [j for j in self.jobs if j["state"] in ("queued", "running")][-20:] + [job]
        threading.Thread(target=self._run, args=(job,), daemon=True).start()
        return job

    def _run(self, job: dict) -> None:
        from .cli import build
        with self.run_lock:
            job["state"] = "running"
            try:
                stamp = time.strftime("%Y%m%d-%H%M%S")
                if job["mode"] == "describe":
                    from .describe import describe
                    s, reason = describe(job["text"], seed=job["seed"])
                    build(s, self.root / f"{stamp}-described", note=f"{job['text']}\n\nmodel: {reason}",
                          meta={"made_by": "describe", "prompt": job["text"], "model_reason": reason})
                else:
                    s = Settings.from_dict({"stage": job["stage"], "seed": job["seed"]})
                    build(s, self.root / f"{stamp}-stage{job['stage']}-seed{job['seed']}",
                          meta={"made_by": "stage"})
                job["state"] = "done"
            except Exception as e:  # shown in the page
                job["state"] = "failed"
                job["error"] = f"{type(e).__name__}: {e}"
                traceback.print_exc()

    def active(self) -> list[dict]:
        with self.lock:
            return [dict(j) for j in self.jobs if j["state"] != "done"]


# ------------------------------------------------------------------ http

def make_handler(root: Path, jobs: Jobs):
    root = root.resolve()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj).encode(), "application/json")

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            path = self.path.split("?", 1)[0]
            if path in ("/", "/index.html"):
                self._send(200, PAGE.encode(), "text/html; charset=utf-8")
            elif path == "/api/renders":
                self._json(list_renders(root))
            elif path == "/api/jobs":
                self._json(jobs.active())
            elif path.startswith("/files/"):
                self._file(path[len("/files/"):])
            else:
                self._send(404, b"not found", "text/plain")

        def do_POST(self):
            if self.path != "/api/generate":
                return self._send(404, b"not found", "text/plain")
            try:
                n = min(int(self.headers.get("Content-Length") or 0), 10000)
                req = json.loads(self.rfile.read(n) or b"{}")
                self._json(jobs.submit(req))
            except (ValueError, json.JSONDecodeError) as e:
                self._json({"error": str(e)}, 400)

        def _file(self, rel: str):
            from urllib.parse import unquote
            f = (root / unquote(rel)).resolve()
            if root not in f.parents or not f.is_file():
                return self._send(404, b"not found", "text/plain")
            size = f.stat().st_size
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
                                                     "Accept-Ranges": "bytes"})
            self._send(200, f.read_bytes(), ctype, {"Accept-Ranges": "bytes"})

    return Handler


def serve(root: Path, host: str = "127.0.0.1", port: int = 8770) -> None:
    root.mkdir(parents=True, exist_ok=True)
    httpd = ThreadingHTTPServer((host, port), make_handler(root, Jobs(root)))
    print(f"spark-music player on http://{host}:{port}  (renders: {root.resolve()})")
    httpd.serve_forever()


# ------------------------------------------------------------------ page

PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>spark-music</title>
<style>
:root { --bg:#f7f6f3; --card:#fff; --ink:#1d1d1f; --mute:#6b6b70; --line:#e4e2dc; --accent:#3a5bd9;
  --intro:#c9d3e6; --verse:#8fb0d9; --prechorus:#e8c07a; --chorus:#e08a5a; --bridge:#9fc79a;
  --transition:#c8c8c8; --solo:#b694d6; --breakdown:#a9b7b5; --outro:#c9d3e6; --loop:#8fb0d9; }
@media (prefers-color-scheme: dark) { :root { --bg:#141416; --card:#1e1e21; --ink:#ececef; --mute:#9a9aa2;
  --line:#2e2e33; --accent:#8ea6ff; --intro:#3c4a63; --verse:#3f6a99; --prechorus:#9b7631; --chorus:#a8552c;
  --bridge:#4f7e4a; --transition:#55555b; --solo:#6f4f94; --breakdown:#4d5c5a; --outro:#3c4a63; --loop:#3f6a99; } }
* { box-sizing: border-box; }
body { margin:0; background:var(--bg); color:var(--ink); font:15px/1.45 system-ui, -apple-system, Segoe UI, sans-serif; }
main { max-width: 860px; margin: 0 auto; padding: 24px 16px 64px; }
h1 { font-size: 20px; margin: 0 0 2px; letter-spacing: -.01em; }
.sub { color: var(--mute); margin: 0 0 20px; font-size: 13px; }
form.make { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px; margin-bottom: 18px;
  display: grid; gap: 10px; }
.row { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.seg { display: inline-flex; border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
.seg button { border: 0; background: transparent; color: var(--ink); padding: 6px 10px; font: inherit; cursor: pointer; }
.seg button.on { background: var(--accent); color: #fff; }
input[type=text], input[type=number] { font: inherit; color: var(--ink); background: var(--bg); border: 1px solid var(--line);
  border-radius: 8px; padding: 7px 9px; }
input[type=text] { flex: 1; min-width: 220px; }
input[type=number] { width: 92px; }
button.go { font: inherit; border: 0; border-radius: 8px; padding: 7px 14px; background: var(--accent); color: #fff; cursor: pointer; }
.jobs { font-size: 13px; color: var(--mute); }
.jobs .failed { color: #c0392b; }
.card { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 14px; margin-bottom: 12px; }
.head { display: flex; justify-content: space-between; gap: 12px; align-items: baseline; flex-wrap: wrap; }
.title { font-weight: 600; }
.tag { font-size: 12px; padding: 1px 7px; border-radius: 999px; border: 1px solid var(--line); color: var(--mute); margin-left: 6px; font-weight: 400; }
.when { font-size: 12px; color: var(--mute); }
.prompt { margin: 8px 0 2px; font-style: italic; }
.reason { margin: 2px 0; color: var(--mute); font-size: 13px; }
.facts { margin: 6px 0; font-size: 13px; }
.facts .feel { color: var(--mute); }
audio { width: 100%; margin-top: 8px; height: 36px; }
.timeline { display: flex; height: 26px; border-radius: 6px; overflow: hidden; margin-top: 8px; cursor: pointer; }
.timeline div { border-right: 1px solid var(--card); font-size: 11px; line-height: 26px; padding: 0 4px; white-space: nowrap;
  overflow: hidden; text-overflow: ellipsis; color: var(--ink); opacity: .85; }
.timeline div.now { opacity: 1; box-shadow: inset 0 -3px 0 var(--ink); }
.links { margin-top: 8px; font-size: 12px; }
.links a { color: var(--accent); margin-right: 10px; text-decoration: none; }
details { font-size: 12px; color: var(--mute); }
.empty { color: var(--mute); text-align: center; padding: 40px 0; }
</style></head><body><main>
<h1>spark-music</h1>
<p class="sub">Procedural pieces from pure synthesis. Newest first. Stages follow Lena &amp; Peterson's genre life cycle.</p>

<form class="make" id="make">
  <div class="row">
    <span class="seg" id="mode"><button type="button" data-m="stage" class="on">Stage preset</button><button type="button" data-m="describe">Describe it</button></span>
    <span class="seg" id="stage"><button type="button" data-s="1">1 Avant-garde</button><button type="button" data-s="2">2 Scene</button><button type="button" data-s="3" class="on">3 Industry</button><button type="button" data-s="4">4 Traditionalist</button></span>
  </div>
  <div class="row" id="textrow" hidden><input type="text" id="text" placeholder="dusty late-night blues, a bit out of tune"></div>
  <div class="row"><input type="number" id="seed" placeholder="seed"><span class="sub" style="margin:0">blank = random</span>
    <button class="go" type="submit">Make it</button></div>
  <div class="jobs" id="jobs"></div>
</form>
<div id="list"></div>
</main>
<script>
const $ = s => document.querySelector(s);
let mode = "stage", stage = 3, known = "";
$("#mode").onclick = e => { const b = e.target.closest("button"); if (!b) return; mode = b.dataset.m;
  for (const x of $("#mode").children) x.classList.toggle("on", x === b);
  $("#textrow").hidden = mode !== "describe"; $("#stage").style.display = mode === "stage" ? "" : "none"; };
$("#stage").onclick = e => { const b = e.target.closest("button"); if (!b) return; stage = +b.dataset.s;
  for (const x of $("#stage").children) x.classList.toggle("on", x === b); };
$("#make").onsubmit = async e => { e.preventDefault();
  const r = await fetch("/api/generate", {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify({mode, stage, text: $("#text").value, seed: $("#seed").value})});
  const j = await r.json(); if (j.error) alert(j.error); poll(); };

const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const mmss = t => `${Math.floor(t/60)}:${String(Math.round(t%60)).padStart(2,"0")}`;

function card(r) {
  const total = r.sections.length ? r.sections[r.sections.length-1].end_sec : r.seconds;
  const tl = r.sections.map((x, i) => `<div data-i="${i}" data-t="${x.start_sec}" title="${esc(x.label)} · ${x.bars} bars · ${mmss(x.start_sec)}"
      style="flex:${x.bars};background:var(--${esc(x.role)},var(--verse))">${esc(x.label)}</div>`).join("");
  const how = r.made_by === "describe" ? "described" : r.made_by === "stage" ? "stage preset" : r.made_by;
  return `<div class="card" data-id="${esc(r.id)}">
    <div class="head"><div class="title">${esc(r.stage_name)} stage <span class="tag">${esc(how)}</span><span class="tag">seed ${esc(r.seed)}</span></div>
      <div class="when">${esc(r.created.replace("T"," "))} · ${mmss(r.seconds)}</div></div>
    ${r.prompt ? `<div class="prompt">“${esc(r.prompt)}”</div>` : ""}
    ${r.model_reason ? `<div class="reason">Model: ${esc(r.model_reason)}</div>` : ""}
    <div class="facts">${esc(r.summary)}${r.feel.length ? ` · <span class="feel">${esc(r.feel.join(", "))}</span>` : ""}</div>
    <div class="facts feel">${esc(r.form)} · ${r.sections.length} sections</div>
    <audio controls preload="none" src="${esc(r.files.mix)}"></audio>
    <div class="timeline">${tl}</div>
    <div class="links">${r.files.midi ? `<a href="${esc(r.files.midi)}">MIDI</a>` : ""}<a href="${esc(r.files.settings)}" target="_blank">settings</a>
      ${r.files.stems.map(s => `<a href="${esc(s)}">${esc(s.split("/").pop().replace(".wav",""))}</a>`).join("")}</div>
  </div>`;
}

function wire(el) {
  const audio = el.querySelector("audio"), tl = el.querySelector(".timeline"), segs = [...tl.children];
  tl.onclick = e => { const d = e.target.closest("[data-t]"); if (!d) return;
    document.querySelectorAll("audio").forEach(a => a !== audio && a.pause());
    audio.currentTime = +d.dataset.t; audio.play(); };
  audio.onplay = () => document.querySelectorAll("audio").forEach(a => a !== audio && a.pause());
  audio.ontimeupdate = () => { const t = audio.currentTime;
    segs.forEach(d => { const s = +d.dataset.t, n = d.nextElementSibling;
      d.classList.toggle("now", t >= s && (!n || t < +n.dataset.t)); }); };
}

async function load() {
  const rs = await (await fetch("/api/renders")).json();
  const sig = rs.map(r => r.id).join("|");
  if (sig === known) return; known = sig;
  const playing = [...document.querySelectorAll("audio")].find(a => !a.paused);
  if (playing) return; // don't yank the list out from under a playing clip
  $("#list").innerHTML = rs.length ? rs.map(card).join("") : `<div class="empty">No renders yet. Make one above.</div>`;
  document.querySelectorAll(".card").forEach(wire);
}

async function poll() {
  const js = await (await fetch("/api/jobs")).json();
  $("#jobs").innerHTML = js.map(j => `<div class="${j.state}">${j.state === "failed" ? "Failed" : j.state === "running" ? "Rendering" : "Queued"}:
    ${j.mode === "describe" ? "“" + esc(j.text) + "”" : "stage " + j.stage} (seed ${j.seed}) ${j.error ? "· " + esc(j.error) : ""}</div>`).join("");
  await load();
  if (js.some(j => j.state === "queued" || j.state === "running")) setTimeout(poll, 1500);
}
poll();
</script></body></html>
"""
