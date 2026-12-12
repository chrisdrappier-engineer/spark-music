"""Discover: build a piece by choosing (docs/discover.md).

A piece is a row of sections (solo piano for now; layers come with the
infilling retrain). Each section is a phrase of PHRASE_BARS bars. For a
selected section the model writes a batch of phrases continuing the sections
before it, and four are offered, one of each kind:

    echo   the opening bar of a placed section, with a new bar after it
    new    the candidate furthest from everything placed
    lens   two candidates one step from the reference section in one direction
           (busier, calmer, higher, lower, fuller, thinner, tenser, calmer
           harmony), closest in everything else; directions you pick are offered
           again, directions you pass over rest

The kinds are never shown; the page sees a colour family per option (an echo
keeps its source's family, new material gets a new one). Clips are rendered
at the written tempo exactly (piano.render strict=True), so the page can loop
them on one clock.

Pieces live in renders/_discover/<id>/ (piece.json, the clips). Every
placement is a `discover.place` taste event with the context tokens, the four
offered (tokens, kind, lens) and the pick; copy, clear, new and save are
events too. Options for the next section are written in the background as
soon as one is placed, so they're usually ready when asked for.
"""

from __future__ import annotations

import json
import random
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

from .studio import TONICS, Studio, bar_notes, now

PHRASE_BARS = 2
WRITE = 10          # phrases written per round
ECHO_WRITE = 4      # second bars written for the echo
OFFER = 4
MIN_COLS = 4
MAX_COLS = 32
PIECE_RE = re.compile(r"^[0-9]{8}-[0-9]{4}-[a-f0-9]{6}$")
FEATURES = ("act", "voi", "reg", "ten")
LENSES = [(f, s) for f in FEATURES for s in (1, -1)]
METRES = {"4/4": 0.5, "3/4": 0.3, "6/8": 0.2}


def lens_name(lens) -> str:
    return f"{lens[0]}{'+' if lens[1] > 0 else '-'}"


class Discover:
    def __init__(self, renders: Path, taste, studio: Studio):
        self.renders = Path(renders).resolve()
        self.dir = self.renders / "_discover"
        self.taste = taste
        self.studio = studio            # shares the model and its lock
        self._jobs: dict[tuple, dict] = {}
        self._jobs_lock = threading.Lock()
        self._file_lock = threading.Lock()

    # -------------------------------------------------------------- files

    def _path(self, pid: str) -> Path:
        if not isinstance(pid, str) or not PIECE_RE.match(pid):
            raise ValueError("no such piece")
        return self.dir / pid

    def load(self, pid: str) -> dict:
        p = self._path(pid) / "piece.json"
        if not p.is_file():
            raise ValueError("no such piece")
        return json.loads(p.read_text())

    def _save(self, d: dict) -> None:
        p = self._path(d["id"])
        p.mkdir(parents=True, exist_ok=True)
        tmp = p / "piece.json.tmp"
        tmp.write_text(json.dumps(d))
        tmp.replace(p / "piece.json")

    # -------------------------------------------------------------- views

    @staticmethod
    def bar_len(d: dict) -> int:
        n, den = map(int, d["settings"]["metre"].split("/"))
        return round(n * 4 * 12 / den)           # grid units (12 per quarter note)

    @staticmethod
    def seconds(d: dict) -> float:
        n, den = map(int, d["settings"]["metre"].split("/"))
        quarters = n * 4 / den * PHRASE_BARS
        return quarters * 60.0 / d["settings"]["tempo_played"]

    def view(self, d: dict) -> dict:
        rel = f"/files/_discover/{d['id']}/"
        secs = d["sections"]
        cols = min(MAX_COLS, max(MIN_COLS, len(secs) + 1))
        return {"id": d["id"], "settings": d["settings"], "seconds": round(self.seconds(d), 4),
                "span": self.bar_len(d) * PHRASE_BARS, "cols": cols,
                "sections": [None if s is None else {"fam": s["fam"], "notes": s["notes"],
                                                     "url": rel + s["clip"]} for s in secs],
                "saved": d.get("saved")}

    def pieces(self) -> list[dict]:
        out = []
        if self.dir.is_dir():
            for p in sorted(self.dir.iterdir(), reverse=True)[:20]:
                try:
                    d = json.loads((p / "piece.json").read_text())
                except (OSError, ValueError):
                    continue
                out.append({"id": d["id"], "sections": sum(s is not None for s in d["sections"])})
        return out

    # -------------------------------------------------------------- actions

    def new(self, session: str) -> dict:
        from .tokens import Vocab
        mode = random.choice(["major", "major", "minor"])
        tonic = random.choice(["C", "D", "Eb", "F", "G", "A", "Bb"] if mode == "major" else ["C", "D", "E", "G", "A"])
        metre = random.choices(list(METRES), weights=list(METRES.values()))[0]
        tempo = random.choice([66, 76, 88, 100, 112])
        pid = time.strftime("%Y%m%d-%H%M-") + secrets.token_hex(3)
        d = {"id": pid, "created": now(), "checkpoint": self.studio.ckpt,
             "settings": {"era": "classical", "composer": None, "tonic": tonic, "mode": mode, "metre": metre,
                          "tempo": tempo, "tempo_played": float(Vocab.tempo_bin(tempo)),
                          "lineup": ["piano"], "style": "keyboard"},
             "sections": [], "fams": 0, "round": 0, "pending": {}, "lens": {lens_name(x): 1.0 for x in LENSES}}
        self._save(d)
        self.taste.append([{"t": now(), "type": "discover.new", "session": session, "source": "discover",
                            "piece": pid, "settings": d["settings"]}])
        return self.view(d)

    def _tokens(self, d, w):
        prefix, head = self.studio._tokens(d, w)
        return prefix, head

    def _context(self, d: dict, col: int) -> list[list[int]]:
        """Bars of the placed sections before `col`, in order."""
        bars = []
        for s in d["sections"][:col]:
            if s is not None:
                bars += s["bars"]
        return bars

    def _describe(self, w, head, phrase: list[list[int]]) -> dict:
        from .descriptors import describe_piece
        from .labels import bars_from_tokens
        bar = w.v["BAR"]
        toks, idx = [], []
        for i, b in enumerate(phrase):
            idx.append(len(toks))
            toks += [bar] + (head if i == 0 else []) + b
        rows = describe_piece(bars_from_tokens(w.v.itos, toks, idx))
        ten = {"none": 0, "some": 1, "high": 2, None: 0}
        out = {}
        for f in FEATURES:
            vals = [(ten[r["ten"]] if f == "ten" else r[f]) for r in rows]
            vals = [x for x in vals if x is not None]
            out[f] = sum(vals) / len(vals) if vals else 0.0
        return out

    def _notes(self, d, w, phrase) -> list[list[int]]:
        bl = self.bar_len(d)
        return [[i * bl + pos, p, dur] for i, b in enumerate(phrase) for pos, p, dur in bar_notes(w.v.itos, b)]

    @staticmethod
    def _dist(a: dict, b: dict) -> float:
        return sum(abs(a[f] - b[f]) for f in FEATURES)

    def _key(self, d: dict, col: int) -> tuple:
        return (d["id"], col, json.dumps([s and s["sig"] for s in d["sections"]]))

    def options(self, pid: str, col: int, session: str, fresh: bool = False) -> dict:
        """Four options for section `col` (0-based). Reuses a background job for the
        same piece state if one is running or done, unless `fresh`."""
        d = self.load(pid)
        if not (isinstance(col, int) and 0 <= col < MAX_COLS):
            raise ValueError("no such section")
        key = self._key(d, col)
        with self._jobs_lock:
            if fresh and key in self._jobs and self._jobs[key]["done"].is_set():
                del self._jobs[key]
            if len(self._jobs) > 64:
                for k in [k for k, j in self._jobs.items() if j["done"].is_set()]:
                    del self._jobs[k]
            job = self._jobs.get(key)
            if job is None:
                job = self._jobs[key] = {"done": threading.Event(), "result": None, "error": None}
                mine = True
            else:
                mine = False
        if mine:
            self._run(job, pid, col)
        job["done"].wait()
        if job["error"]:
            with self._jobs_lock:
                self._jobs.pop(key, None)
            raise job["error"]
        res = job["result"]
        with self._file_lock:
            d = self.load(pid)
            d["pending"][str(col)] = res["pending"]
            self._save(d)
        return res["view"]

    def prefetch(self, pid: str, col: int) -> None:
        d = self.load(pid)
        if col >= MAX_COLS:
            return
        key = self._key(d, col)
        with self._jobs_lock:
            if key in self._jobs:
                return
            job = self._jobs[key] = {"done": threading.Event(), "result": None, "error": None}
            for k in [k for k in self._jobs if k[0] == pid and k != key and self._jobs[k]["done"].is_set()]:
                del self._jobs[k]          # stale states of this piece
        threading.Thread(target=self._run, args=(job, pid, col), daemon=True).start()

    def _run(self, job, pid, col):
        try:
            job["result"] = self._write(pid, col)
        except Exception as e:  # noqa: BLE001 - handed to the waiting request
            job["error"] = e if isinstance(e, (ValueError, RuntimeError)) else RuntimeError(str(e))
        finally:
            job["done"].set()

    def _write(self, pid: str, col: int) -> dict:
        studio = self.studio
        with studio._lock:
            d = self.load(pid)
            w = studio.writer()
            prefix, head = self._tokens(d, w)
            ctx = self._context(d, col)
            body = studio.body(ctx, head, w.v["BAR"])
            first = not ctx
            seed = secrets.randbelow(2**31)
            t0 = time.time()
            raw = w.phrases(prefix, body, head if first else [], WRITE, seed, PHRASE_BARS)
            cands, seen = [], set()
            placed = [s for s in d["sections"] if s is not None]
            for ph in raw:
                if len(ph) != PHRASE_BARS or not all(ph):
                    continue
                sig = hash(json.dumps(ph))
                if sig in seen or any(sig == s["sig"] for s in placed):
                    continue
                seen.add(sig)
                cands.append({"bars": ph, "sig": sig, "f": self._describe(w, head, ph)})
            # the reference: this section if filled, else the nearest filled one before it
            ref = None
            for s in reversed(d["sections"][: col + 1]):
                if s is not None:
                    ref = s
                    break
            offer = []

            def take(c, kind, fam, lens=None):
                cands.remove(c)
                offer.append({**c, "kind": kind, "fam": fam, "lens": lens})

            fams = d["fams"]
            # echo: a placed section's opening bar, with a new bar after it
            if placed:
                src = ref or random.choice(placed)
                ebody = studio.body(ctx + src["bars"][:1], head, w.v["BAR"])
                seconds = w.bars(prefix, ebody, [], ECHO_WRITE, seed + 1)
                for b2 in seconds:
                    ph = [src["bars"][0], b2]
                    sig = hash(json.dumps(ph))
                    if b2 and sig != src["sig"] and sig not in seen:
                        offer.append({"bars": ph, "sig": sig, "f": self._describe(w, head, ph),
                                      "kind": "echo", "fam": src["fam"], "lens": None, "source": src["sig"]})
                        break
            # new: furthest from everything placed
            if cands:
                if placed:
                    c = max(cands, key=lambda c: min(self._dist(c["f"], s["f"]) for s in placed))
                else:
                    c = random.choice(cands)
                take(c, "new", fams)
            # two lenses from the reference
            weights = d["lens"]
            order = sorted(LENSES, key=lambda x: -(weights[lens_name(x)] + random.random() * 0.5))
            if ref is not None:
                for lens in order:
                    if len(offer) >= OFFER or not cands:
                        break
                    f, sgn = lens
                    ok = [c for c in cands if sgn * (c["f"][f] - ref["f"][f]) >= 0.5]
                    if not ok:
                        continue
                    c = min(ok, key=lambda c: abs(c["f"][f] - ref["f"][f] - sgn)
                            + 0.5 * sum(abs(c["f"][g] - ref["f"][g]) for g in FEATURES if g != f))
                    take(c, "lens", ref["fam"], lens_name(lens))
            # fill up with the most varied of the rest
            while len(offer) < OFFER and cands:
                c = max(cands, key=lambda c: min([self._dist(c["f"], o["f"]) for o in offer] or [0]))
                take(c, "more", fams + 1 + len(offer))
            d = self.load(pid)
            d["round"] += 1
            rnd = d["round"]
            self._save(d)
            folder = self._path(pid)
            for i, o in enumerate(offer):
                o["clip"] = f"opt-{rnd}-{i}.wav"
                self._render(d, w, prefix, head, o["bars"], folder / o["clip"])
            rel = f"/files/_discover/{pid}/"
            pending = {"round": rnd, "col": col, "seed": seed, "written": len(raw),
                       "wall_s": round(time.time() - t0, 1), "context": prefix + body,
                       "offer": [{k: o.get(k) for k in ("bars", "sig", "f", "kind", "fam", "lens", "clip", "source")}
                                 for o in offer]}
            view = {"col": col, "round": rnd,
                    "options": [{"i": i, "fam": o["fam"], "notes": self._notes(d, w, o["bars"]), "url": rel + o["clip"]}
                                for i, o in enumerate(offer)]}
            return {"pending": pending, "view": view}

    def _render(self, d, w, prefix, head, bars, path: Path) -> None:
        from . import piano
        toks = prefix + self.studio.body(bars, head, w.v["BAR"]) + [w.v["EOS"]]
        mix, _ = piano.render(w.v.decode(toks), seed=0, bank="upright_kw", era=d["settings"]["era"], strict=True)
        piano.write_wav(path, mix)

    def place(self, pid: str, col: int, rnd: int, pick: int, session: str, heard=None,
              to: int | None = None) -> dict:
        """Place option `pick` of the round offered for section `col` into section `to`
        (default `col`; another section when it was dragged there)."""
        to = col if to is None else to
        if not (isinstance(to, int) and 0 <= to < MAX_COLS):
            raise ValueError("no such section")
        with self._file_lock:
            d = self.load(pid)
            pend = d["pending"].get(str(col)) if isinstance(col, int) else None
            if not pend or pend["round"] != rnd:
                raise ValueError("those options are out of date")
            if not (isinstance(pick, int) and 0 <= pick < len(pend["offer"])):
                raise ValueError("no such option")
            o = pend["offer"][pick]
            folder = self._path(pid)
            clip = f"sec-{rnd}-{pick}.wav"
            shutil.copyfile(folder / o["clip"], folder / clip)
            fam = o["fam"]
            secs = d["sections"]
            while len(secs) <= to:
                secs.append(None)
            secs[to] = {"bars": o["bars"], "sig": o["sig"], "f": o["f"], "fam": fam, "clip": clip,
                         "notes": None, "kind": o["kind"], "round": rnd}
            d["fams"] = max(d["fams"], fam + 1)
            for i, x in enumerate(pend["offer"]):     # directions you pick come back; passed-over ones rest
                if x["lens"]:
                    d["lens"][x["lens"]] = d["lens"][x["lens"]] + 1 if i == pick else max(0.2, d["lens"][x["lens"]] * 0.8)
            heard = sorted({h for h in heard if isinstance(h, int) and 0 <= h < len(pend["offer"])}) \
                if isinstance(heard, list) else None
            self.taste.append([{"t": now(), "type": "discover.place", "session": session, "source": "discover",
                                "piece": pid, "col": col, "to": to, "round": rnd, "chosen": pick, "heard": heard,
                                "settings": d["settings"], "checkpoint": d.get("checkpoint"),
                                "seed": pend["seed"], "written": pend["written"], "context": pend["context"],
                                "offered": [{"tokens": x["bars"], "kind": x["kind"], "lens": x["lens"],
                                             "features": x["f"]} for x in pend["offer"]]}])
            d["pending"].pop(str(col), None)
            self._fill_notes(d)
            self._save(d)
        self.prefetch(pid, self._next_empty(d, to))
        return self.view(d)

    def _fill_notes(self, d):
        bl = self.bar_len(d)
        itos = None
        for s in d["sections"]:
            if s is not None and s["notes"] is None:
                if itos is None:
                    itos = self.studio.writer().v.itos
                s["notes"] = [[i * bl + pos, p, dur] for i, b in enumerate(s["bars"]) for pos, p, dur in bar_notes(itos, b)]

    @staticmethod
    def _next_empty(d, col) -> int:
        c = col + 1
        while c < len(d["sections"]) and d["sections"][c] is not None:
            c += 1
        return c

    def copy(self, pid: str, src: int, dst: int, session: str) -> dict:
        with self._file_lock:
            d = self.load(pid)
            secs = d["sections"]
            if not (isinstance(src, int) and 0 <= src < len(secs) and secs[src] is not None):
                raise ValueError("nothing to copy there")
            if not (isinstance(dst, int) and 0 <= dst < MAX_COLS) or dst == src:
                raise ValueError("no such section")
            while len(secs) <= dst:
                secs.append(None)
            secs[dst] = {**secs[src], "kind": "copy", "from": src}
            self.taste.append([{"t": now(), "type": "discover.copy", "session": session, "source": "discover",
                                "piece": pid, "from": src, "to": dst}])
            self._save(d)
            return self.view(d)

    def clear(self, pid: str, col: int, session: str) -> dict:
        with self._file_lock:
            d = self.load(pid)
            secs = d["sections"]
            if isinstance(col, int) and 0 <= col < len(secs):
                secs[col] = None
            while secs and secs[-1] is None:
                secs.pop()
            self.taste.append([{"t": now(), "type": "discover.clear", "session": session, "source": "discover",
                                "piece": pid, "col": col}])
            self._save(d)
            return self.view(d)

    def save(self, pid: str, session: str) -> dict:
        """Render the piece (placed sections in order) into renders/ as a normal piece."""
        studio = self.studio
        with studio._lock:
            d = self.load(pid)
            bars = self._context(d, len(d["sections"]))
            if len(bars) < PHRASE_BARS * 2:
                raise ValueError("place at least two sections first")
            w = studio.writer()
            from . import piano
            prefix, head = self._tokens(d, w)
            body = studio.body(bars, head, w.v["BAR"])
            piece = w.v.decode(prefix + body + [w.v["EOS"]])
            mix, played = piano.render(piece, seed=0, bank="upright_kw", era=d["settings"]["era"])
            s = d["settings"]
            name = f"{time.strftime('%Y%m%d-%H%M')}-discover-{pid[-6:]}"
            out = self.renders / name
            if out.exists():
                shutil.rmtree(out)
            out.mkdir(parents=True)
            piano.write_wav(out / "mix.wav", mix)
            piano.write_midi(out / "piece.mid", piece, played)
            (out / "tokens.json").write_text(json.dumps(body))
            perf = piano.Performance(piece, seed=0)
            nb = len(piece["bars"])
            sections = []
            for i in range(0, nb, PHRASE_BARS):
                j = min(nb, i + PHRASE_BARS)
                b0 = piece["bars"][i]["beat"]
                b1 = piece["bars"][j - 1]["beat"] + piece["bars"][j - 1]["len"]
                sections.append({"from": i + 1, "to": j, "start_sec": round(perf(b0), 2), "end_sec": round(perf(b1), 2)})
            (out / "sections.json").write_text(json.dumps(sections, indent=1) + "\n")
            meta = {
                "made_by": "discover", "created": now(), "order": 0,
                "title": f"Discover · {s['tonic']} {s['mode']}, {s['metre']}",
                "seconds": round(len(mix) / piano.SR, 2), "bars": nb,
                "summary": f"{s['tonic']} {s['mode']} · {s['metre']} · written tempo ♩={s['tempo']} · "
                           f"{len(piece['notes'])} notes · built by choosing in Discover",
                "conditioning": {"era": s["era"], "composer": None, "composer_label": None,
                                 "style": s["style"], "lineup": s["lineup"]},
                "model": {"name": Path(studio.ckpt).parent.name, "checkpoint": studio.ckpt,
                          "step": w.ck.get("step"), "val_loss": round(w.ck.get("val_loss", 0), 4)},
                "sampling": {"seed": 0, "picked_by": "you, section by section in Discover"},
                "note": f"Built in Discover (piece {pid}), {nb} bars.",
                "render": {"takes": []},
            }
            (out / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
            d["saved"] = name
            self._save(d)
            self.taste.append([{"t": now(), "type": "discover.save", "session": session, "source": "discover",
                                "piece": pid, "render": name, "bars": nb, "tokens": body,
                                "settings": s, "checkpoint": studio.ckpt}])
            return self.view(d)
