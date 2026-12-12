"""The studio: compose a piece bar by bar, choosing among candidate bars from the model.

A draft has settings (era, composer, key, metre, tempo) and a frame of slots,
each with a role from roles.json (opening, half cadence, ...; see
docs/bar-roles.md). For the next empty slot the model writes several bars
continuing the draft; they are ranked by how well they fit the slot's role
(rough harmonic checks, below) and the best few are offered. Each candidate
is rendered in context: the last two chosen bars, then the candidate.

Every decision goes to the taste log as a `bar.choice` event carrying the
context tokens, every offered candidate's tokens and fit, and the pick (or
none), so the data stays usable after drafts and clips are gone. Edits
(repeat a bar, extend, undo) are `bar.edit` events, and saving a draft writes a
normal render into renders/ (made_by "studio") and a `studio.save` event.

Drafts live in renders/_studio/<id>/ (draft.json and the candidate clips);
the player's list skips that folder because it has no mix.wav.

Role checks (role_fit) look only at pitch classes, in the draft's key:
  opening       tonic harmony at the bar's first onset, tonic in the bass
  half_cadence  dominant harmony (V) sounding at the bar's last onset, its root in the bass
  approach      bass at the last onset on V, IV or ii (moving toward V)
  full_cadence  tonic harmony at the last onset, tonic in the bass, tonic on top
  deceptive     bass at the last onset on VI (not the tonic), VI harmony sounding
They rank candidates; they never block one. Roles with fit "none" keep the
model's order.

Extra bars (roles marked "extra": extension, appendix, deceptive, insertion;
Koch's Wiederholung, Anhang, Trugschluss, Parenthese) sit outside the frame:
they lengthen a phrase without moving the frame on, so slot roles come from
frame_roles(), not from the bar number.
"""

from __future__ import annotations

import json
import re
import secrets
import shutil
import threading
import time
from pathlib import Path

ROLES = json.loads(Path(__file__).with_name("roles.json").read_text())
DEFAULT_CKPT = "data/raw/models/v3_1-50m/best.pt"
TONICS = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
METRES = ["4/4", "3/4", "2/4", "6/8", "3/8", "2/2"]
DRAFT_RE = re.compile(r"^[0-9]{8}-[0-9]{4}-[a-f0-9]{6}$")
OFFER = 4          # candidates shown per round
WRITE = {"none": 6, "check": 24}  # candidates written per round (more where a role check ranks them; ~0.3 s)
CONTEXT_BARS = 2   # chosen bars played before a candidate


# ------------------------------------------------------------------ role checks (no torch)

def bar_notes(itos: list[str], toks: list[int]) -> list[tuple[int, int, int]]:
    """(pos, pitch, dur) for the notes of one bar's tokens."""
    out, pos, pitch = [], 0, None
    for t in toks:
        s = itos[t]
        if s.startswith("POS_"):
            pos = int(s[4:])
        elif s.startswith("PITCH_"):
            pitch = int(s[6:])
        elif s.startswith("DUR_") and pitch is not None:
            out.append((pos, pitch, int(s[4:])))
            pitch = None
    return out


def sounding(notes, at: int) -> list[int]:
    """Pitches sounding at position `at` (struck there or held over it), low to high."""
    return sorted(p for pos, p, d in notes if pos <= at < pos + max(d, 1))


def harmonies(key: int) -> dict[str, set[int]]:
    t, minor = key % 12, key >= 12
    third = 3 if minor else 4
    return {"T": {t, (t + third) % 12, (t + 7) % 12},
            "D": {(t + 7) % 12, (t + 11) % 12, (t + 2) % 12},   # V (major, also in minor)
            "pre": {(t + 7) % 12, (t + 5) % 12, (t + 2) % 12},  # bass on V, IV or ii
            "tonic": {t}, "dom": {(t + 7) % 12},
            "six": {(t + (8 if minor else 9)) % 12},                          # bass on VI
            "VI": {(t + (8 if minor else 9)) % 12, t, (t + (3 if minor else 4)) % 12}}


def role_fit(check: str, notes, key: int) -> float | None:
    """0..1 for how well a bar fits a role check; None for roles without one or bars without notes."""
    if check == "none" or not notes:
        return None
    h = harmonies(key)
    first = min(p for p, _, _ in notes)
    last = max(p for p, _, _ in notes)
    at = sounding(notes, first if check == "opening" else last)
    pcs = [p % 12 for p in at]

    def share(group):
        return sum(pc in group for pc in pcs) / len(pcs)
    bass, top = pcs[0], pcs[-1]
    if check == "opening":
        return round(0.5 * (bass in h["tonic"]) + 0.5 * share(h["T"]), 3)
    if check == "half_cadence":
        return round(max(0.0, 0.5 * (bass in h["dom"]) + 0.5 * share(h["D"]) - 0.3 * (share(h["T"]) == 1)), 3)
    if check == "approach":
        return round(0.6 * (bass in h["pre"]) + 0.4 * share(h["D"] | h["pre"]), 3)
    if check == "full_cadence":
        return round(0.45 * (bass in h["tonic"]) + 0.35 * share(h["T"]) + 0.2 * (top in h["tonic"]), 3)
    if check == "deceptive":
        return round(max(0.0, 0.6 * (bass in h["six"]) + 0.4 * share(h["VI"]) - 0.4 * (bass in h["tonic"])), 3)
    raise ValueError(f"unknown role check {check!r}")


def rank(cands: list[dict], check: str, prev_sig, n: int) -> list[dict]:
    """The n candidates to offer: no duplicates, no copy of the previous bar (unless
    nothing else is left), best role fit first, ties in the model's order."""
    seen, uniq = set(), []
    for c in cands:
        if c["sig"] in seen or not c["sig"]:
            continue
        seen.add(c["sig"])
        uniq.append(c)
    fresh = [c for c in uniq if c["sig"] != prev_sig] or uniq
    if check != "none":
        fresh = sorted(fresh, key=lambda c: -(c["fit"] or 0))
    return fresh[:n]


# ------------------------------------------------------------------ the model (torch)

class BarWriter:
    """Writes candidate bars with the trained model, several at once."""

    def __init__(self, ckpt: str, device: str = "cuda"):
        import torch

        from .generate import Grammar, load
        from .score import GRID
        self.torch, self.GRID = torch, GRID
        self.model, self.v, self.ck = load(ckpt, device)
        self.device = device
        self.gram = Grammar(self.v, device)
        self.ckpt = ckpt
        self.no_state = torch.zeros(len(self.v), dtype=torch.bool, device=device)
        for i, s in enumerate(self.v.itos):
            if s.split("_", 1)[0] in ("TS", "KEY", "TEMPO") or s == "EOS":
                self.no_state[i] = True  # metre, key and tempo stay as set; a draft never ends itself

    def context(self, prefix: list[int], body: list[int], room: int = 400) -> list[int]:
        """prefix + body, or a CONT window starting at a bar line when it doesn't fit."""
        v, ctx = self.v, self.model.c.ctx
        if len(prefix) + len(body) + room <= ctx:
            return prefix + body
        starts = [i for i, t in enumerate(body) if t == v["BAR"]]
        j = next((b for b in starts if len(body) - b <= ctx - room - 16), starts[-1])
        return prefix + [v["CONT"]] + v.state_at(body, j) + body[j:]

    def bars(self, prefix: list[int], body: list[int], head: list[int], n: int, seed: int,
             temperature: float = 1.0, top_p: float = 0.95, max_tokens: int = 320,
             n_bars: int = 1) -> list[list[int]]:
        """n bars continuing prefix + body. Each comes back without its BAR token; `head`
        (TS KEY TEMPO, first bar only) is forced after the BAR and not returned.
        Metre, key and tempo never change mid-draft, and no bar is empty.
        n_bars > 1: each row is that many bars in a row, separated by BAR tokens
        (see phrases())."""
        torch, v, gram = self.torch, self.v, self.gram
        g = torch.Generator(device=self.device).manual_seed(seed)
        ids = self.context(prefix, body, room=max_tokens * n_bars + 16) + [v["BAR"]] + head
        bar_len = 48
        for t in reversed(ids):
            s = v.itos[t]
            if s.startswith("TS_"):
                n_, d_ = map(int, s[3:].split("/"))
                bar_len = round(n_ * 4 * self.GRID / d_)
                break
        x = torch.tensor([ids] * n, device=self.device)
        cache = self.model.new_cache()
        seen = 0                       # tokens already in the cache
        out = [[] for _ in range(n)]
        done = [False] * n
        pos = [-1] * n
        last_pitch = [-1] * n
        prev = ["TEMPO" if head else "BAR"] * n
        made = [0] * n      # bars finished in this row
        since = [0] * n     # index in out[r] where the current bar starts
        max_tokens *= n_bars
        inst = [False] * n  # instrument token given in this bar (instrument vocabularies)
        use_inst = bool(v.instruments)
        piano = v["INST_piano"] if use_inst and "piano" in v.instruments else None
        for step in range(max_tokens):
            if x.shape[1] >= self.model.c.ctx:
                break                  # context full (context() leaves room, so rare)
            with torch.no_grad(), torch.autocast("cuda", dtype=torch.bfloat16):
                logits = self.model(x[:, seen:], cache, seen)[:, -1].float()
            seen = x.shape[1]
            nxt = []
            for r in range(n):
                if done[r]:
                    nxt.append(v["PAD"])
                    continue
                allowed = gram.after[prev[r]] & ~self.no_state
                allowed[gram.pos_ids[: pos[r] + 1]] = False
                allowed[gram.pos_ids[bar_len:]] = False
                if prev[r] == "DUR" and last_pitch[r] >= 21:
                    allowed[gram.pitch_ids[: last_pitch[r] - 21 + 1]] = False
                if use_inst:
                    allowed[gram.all_inst] = False
                    if piano is not None and not inst[r] and prev[r] in ("POS", "DYN"):
                        allowed[piano] = True
                    if not inst[r]:
                        allowed[gram.pitch_ids] = False
                has_pitch = any(v.kind(t) == "PITCH" for t in out[r][since[r]:])
                if not has_pitch:
                    allowed[gram.bar] = False  # no empty bars
                if step >= max_tokens - 1 or pos[r] >= bar_len - 1 and prev[r] == "DUR":
                    if has_pitch:
                        allowed[:] = False
                        allowed[gram.bar] = True
                lg = logits[r].masked_fill(~allowed, float("-inf"))
                probs = torch.softmax(lg / temperature, dim=-1)
                sp, si = torch.sort(probs, descending=True)
                sp[torch.cumsum(sp, 0) - sp > top_p] = 0
                t = int(si[torch.multinomial(sp / sp.sum(), 1, generator=g)])
                if t == gram.bar:
                    made[r] += 1
                    if made[r] < n_bars:
                        out[r].append(t)
                        since[r] = len(out[r])
                        pos[r], last_pitch[r], inst[r], prev[r] = -1, -1, False, "BAR"
                        nxt.append(t)
                        continue
                    done[r] = True
                    nxt.append(v["PAD"])
                    continue
                kind = v.kind(t)
                if kind == "POS":
                    pos[r], last_pitch[r] = int(v.itos[t][4:]), -1
                elif kind == "PITCH":
                    last_pitch[r] = int(v.itos[t][6:])
                elif kind == "INST":
                    inst[r], last_pitch[r] = True, -1
                out[r].append(t)
                prev[r] = kind if kind in gram.after else prev[r]
                nxt.append(t)
            if all(done):
                break
            x = torch.cat([x, torch.tensor(nxt, device=self.device)[:, None]], dim=1)
        return out

    def phrases(self, prefix: list[int], body: list[int], head: list[int], n: int, seed: int,
                n_bars: int, **kw) -> list[list[list[int]]]:
        """n phrases of n_bars bars each, every bar without its BAR token. A row cut
        off by max_tokens comes back shorter."""
        bar = self.v["BAR"]
        out = []
        for row in self.bars(prefix, body, head, n, seed, n_bars=n_bars, **kw):
            bars, cur = [], []
            for t in row:
                if t == bar:
                    bars.append(cur)
                    cur = []
                else:
                    cur.append(t)
            bars.append(cur)
            out.append(bars)
        return out


# ------------------------------------------------------------------ drafts

def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


class Studio:
    """Drafts on disk plus a lazily loaded BarWriter. One generation at a time."""

    def __init__(self, renders: Path, taste, ckpt: str = DEFAULT_CKPT, writer=None):
        self.renders = Path(renders).resolve()
        self.dir = self.renders / "_studio"
        self.taste = taste
        self.ckpt = ckpt
        self._writer = writer
        self._lock = threading.Lock()
        self.error: str | None = None

    # -------------------------------------------------------------- model

    def writer(self):
        if self._writer is None:
            if not Path(self.ckpt).is_file():
                raise RuntimeError(f"no model checkpoint at {self.ckpt}")
            try:
                self._writer = BarWriter(self.ckpt)
            except Exception as e:  # CUDA busy or missing, torch not installed, ...
                raise RuntimeError(f"the model could not be loaded: {e}") from e
        return self._writer

    def options(self) -> dict:
        """What the setup form offers. Composers come from the model's vocabulary."""
        try:
            comps = sorted(self._vocab_json().get("composers", []), key=lambda c: c.split("_")[-1])
        except Exception:  # no checkpoint or no torch: the form still works, without composers
            comps = []
        return {"eras": ["baroque", "classical", "romantic", "modern", "folk"],
                "composers": [{"id": c, "name": c.replace("_", " ")} for c in comps],
                "tonics": TONICS, "metres": METRES, "roles": ROLES["roles"],
                "write_extra": ROLES["write_extra"],
                "frames": {k: {"name": f["name"], "slots": f["slots"]} for k, f in ROLES["frames"].items()},
                "available": Path(self.ckpt).is_file(), "checkpoint": self.ckpt}

    def _vocab_json(self) -> dict:
        if self._writer is not None:
            return self._writer.v.to_json()
        cache = Path(self.ckpt).with_suffix(".vocab.json")
        if cache.is_file() and cache.stat().st_mtime >= Path(self.ckpt).stat().st_mtime:
            return json.loads(cache.read_text())
        import torch
        ck = torch.load(self.ckpt, map_location="cpu", weights_only=False)
        try:
            cache.write_text(json.dumps(ck["vocab"]))
        except OSError:
            pass
        return ck["vocab"]

    # -------------------------------------------------------------- draft files

    def _path(self, did: str) -> Path:
        if not isinstance(did, str) or not DRAFT_RE.match(did):
            raise ValueError("no such draft")
        return self.dir / did

    def load(self, did: str) -> dict:
        p = self._path(did) / "draft.json"
        if not p.is_file():
            raise ValueError("no such draft")
        return json.loads(p.read_text())

    def _save(self, d: dict) -> None:
        p = self._path(d["id"])
        p.mkdir(parents=True, exist_ok=True)
        tmp = p / "draft.json.tmp"
        tmp.write_text(json.dumps(d))
        tmp.replace(p / "draft.json")

    def drafts(self) -> list[dict]:
        out = []
        if self.dir.is_dir():
            for p in sorted(self.dir.iterdir(), reverse=True):
                try:
                    d = json.loads((p / "draft.json").read_text())
                except (OSError, ValueError):
                    continue
                out.append({"id": d["id"], "created": d["created"], "title": d["title"],
                            "bars": len(d["bars"]), "saved": d.get("saved")})
        return out[:30]

    # -------------------------------------------------------------- views

    @staticmethod
    def frame_roles(d: dict) -> tuple[list[str], int]:
        """(role of each bar, frame position after the last bar). Extra bars keep their
        own role and don't move the frame on; a role with "rewind" moves it back."""
        slots = ROLES["frames"][d["frame"]]["slots"]
        roles, pos = [], 0
        for b in d["bars"]:
            if b.get("extra"):
                roles.append(b["extra"])
                pos = max(0, pos - ROLES["roles"][b["extra"]].get("rewind", 0))
            else:
                roles.append(slots[pos % len(slots)])
                pos += 1
        return roles, pos

    def next_role(self, d: dict) -> str:
        slots = ROLES["frames"][d["frame"]]["slots"]
        return slots[self.frame_roles(d)[1] % len(slots)]

    def view(self, d: dict) -> dict:
        """The draft as the page needs it (no tokens)."""
        n = len(d["bars"])
        frame = ROLES["frames"][d["frame"]]["slots"]
        roles, pos = self.frame_roles(d)
        ahead = (-pos) % len(frame) or len(frame)       # the rest of this frame, or a whole new one
        roles = roles + [frame[(pos + k) % len(frame)] for k in range(ahead)]
        rel = f"/files/_studio/{d['id']}/"
        pend = d.get("pending")
        return {
            "id": d["id"], "title": d["title"], "settings": d["settings"], "frame": d["frame"],
            "saved": d.get("saved"),
            "slots": [{"n": i + 1, "role": roles[i], "extra": i < n and bool(d["bars"][i].get("extra")),
                       "filled": i < n, "source": d["bars"][i]["source"] if i < n else None,
                       "fit": d["bars"][i].get("fit") if i < n else None} for i in range(len(roles))],
            "next": n + 1,
            "pending": None if not pend else {
                "slot": pend["slot"], "round": pend["round"], "role": pend["role"],
                "candidates": [{"i": i, "fit": c["fit"], "notes": c["notes"],
                                "url": rel + c["clip"] + f"?v={pend['round']}", "starts": c["starts"]}
                               for i, c in enumerate(pend["candidates"])]},
            "preview": (rel + d["preview"]["file"] + f"?v={d['preview']['n']}") if d.get("preview") else None,
        }

    # -------------------------------------------------------------- actions

    def new(self, s: dict) -> dict:
        era = s.get("era") if s.get("era") in ("baroque", "classical", "romantic", "modern", "folk") else "classical"
        tonic = s.get("tonic") if s.get("tonic") in TONICS else "C"
        mode = s.get("mode") if s.get("mode") in ("major", "minor") else "major"
        metre = s.get("metre") if s.get("metre") in METRES else "4/4"
        tempo = s.get("tempo")
        tempo = int(tempo) if isinstance(tempo, (int, float)) and 40 <= tempo <= 208 else 96
        comp = s.get("composer") if isinstance(s.get("composer"), str) and re.fullmatch(r"[A-Za-z_\-]{1,80}", s["composer"]) else None
        frame = s.get("frame") if s.get("frame") in ROLES["frames"] else ROLES["default_frame"]
        did = time.strftime("%Y%m%d-%H%M-") + secrets.token_hex(3)
        settings = {"era": era, "composer": comp, "tonic": tonic, "mode": mode, "metre": metre,
                    "tempo": tempo, "lineup": ["piano"], "style": "keyboard"}
        d = {"id": did, "created": now(), "frame": frame, "settings": settings,
             "title": f"{tonic} {mode}, {metre}" + (f", after {comp.split('_')[-1]}" if comp else ""),
             "bars": [], "round": 0, "pending": None, "checkpoint": self.ckpt}
        self._save(d)
        return d

    def _tokens(self, d: dict, w) -> tuple[list[int], list[int]]:
        """(prefix, head) for this draft: head is TS KEY TEMPO for the first bar."""
        v, s = w.v, d["settings"]
        from .tokens import Vocab
        key = TONICS.index(s["tonic"]) + (12 if s["mode"] == "minor" else 0)
        prefix = v.prefix(s["era"], s["composer"], s["style"], s["lineup"] if v.instruments else None)
        head = [v[f"TS_{s['metre']}"], v[f"KEY_{key}"], v[f"TEMPO_{Vocab.tempo_bin(s['tempo'])}"]]
        return prefix, head

    @staticmethod
    def body(bars: list[list[int]], head: list[int], bar_tok: int) -> list[int]:
        out = []
        for i, b in enumerate(bars):
            out += [bar_tok] + (head if i == 0 else []) + b
        return out

    def candidates(self, did: str, session: str, extra: str | None = None) -> dict:
        """Write, rank and render candidates for the next slot, or for an extra bar of
        role `extra` (one of write_extra). A pending round that was never answered is
        logged as passed over ("skipped") before it is replaced; "none of these"
        keeps the pending round's role."""
        if extra is not None and extra not in ROLES["write_extra"]:
            raise ValueError("unknown extra bar")
        with self._lock:
            d = self.load(did)
            if d.get("pending"):
                self._log_choice(d, None, session, verdict="skipped")
            w = self.writer()
            slot = len(d["bars"]) + 1
            role = extra or self.next_role(d)
            check = ROLES["roles"][role]["fit"]
            prefix, head = self._tokens(d, w)
            bars = [b["tokens"] for b in d["bars"]]
            body = self.body(bars, head, w.v["BAR"])
            d["round"] += 1
            seed = secrets.randbelow(2**31)
            t0 = time.time()
            raw = w.bars(prefix, body, [] if bars else head, WRITE["none" if check == "none" else "check"], seed)
            key = TONICS.index(d["settings"]["tonic"]) + (12 if d["settings"]["mode"] == "minor" else 0)
            cands = []
            for toks in raw:
                notes = bar_notes(w.v.itos, toks)
                cands.append({"tokens": toks, "notes": len(notes), "sig": hash(tuple(sorted((p, q) for p, q, _ in notes))),
                              "fit": role_fit(check, notes, key)})
            prev = d["bars"][-1].get("sig") if d["bars"] else None
            offer = rank(cands, check, prev, OFFER)
            folder = self._path(did)
            for f in folder.glob("cand-*.wav"):
                f.unlink()
            for i, c in enumerate(offer):
                c["clip"] = f"cand-{d['round']}-{i}.wav"
                c["starts"] = self._render_clip(w, prefix, head, bars[-CONTEXT_BARS:], c["tokens"],
                                                d, folder / c["clip"], first=not bars)
            d["pending"] = {"slot": slot, "role": role, "extra": extra, "round": d["round"], "seed": seed,
                            "written": len(raw), "candidates": offer, "wall_s": round(time.time() - t0, 1)}
            self._save(d)
            return self.view(d)

    def _render_clip(self, w, prefix, head, context, cand, d, path: Path, first: bool) -> float:
        """Context bars then the candidate, on the sample piano. Returns when the candidate starts (s)."""
        from . import piano
        bars = context + [cand]
        toks = prefix + self.body(bars, head, w.v["BAR"]) + [w.v["EOS"]]
        piece = w.v.decode(toks)
        mix, _ = piano.render(piece, seed=0, bank="upright_kw", era=d["settings"]["era"])
        piano.write_wav(path, mix)
        beat = piece["bars"][len(bars) - 1]["beat"]
        return round(piano.Performance(piece, seed=0)(beat), 2)

    def choose(self, did: str, pick, session: str, heard=None) -> dict:
        """pick: index of a pending candidate, or None for "none of these" (then new candidates)."""
        with self._lock:
            d = self.load(did)
            pend = d.get("pending")
            if not pend:
                raise ValueError("no candidates to choose from")
            if pick is not None and not (isinstance(pick, int) and 0 <= pick < len(pend["candidates"])):
                raise ValueError("no such candidate")
            heard = sorted({h for h in heard if isinstance(h, int) and 0 <= h < len(pend["candidates"])}) \
                if isinstance(heard, list) else None
            self._log_choice(d, pick, session, verdict="pick" if pick is not None else "none", heard=heard)
            if pick is not None:
                c = pend["candidates"][pick]
                bar = {"tokens": c["tokens"], "sig": c["sig"], "fit": c["fit"],
                       "source": "model", "round": pend["round"]}
                if pend.get("extra"):
                    bar["extra"] = pend["extra"]
                d["bars"].append(bar)
            d["pending"] = None
            self._clear_clips(d)
            self._save(d)
        if pick is None:
            return self.candidates(did, session, pend.get("extra"))
        return self.view(d)

    def _log_choice(self, d, pick, session, verdict, heard=None):
        pend = d["pending"]
        w = self._writer
        head_body = None
        if w is not None:
            prefix, head = self._tokens(d, w)
            head_body = prefix + self.body([b["tokens"] for b in d["bars"]], head, w.v["BAR"])
        self.taste.append([{
            "t": now(), "type": "bar.choice", "session": session, "source": "studio",
            "draft": d["id"], "slot": pend["slot"], "role": pend["role"], "round": pend["round"],
            "extra": bool(pend.get("extra")), "verdict": verdict, "chosen": pick, "heard": heard, "settings": d["settings"],
            "checkpoint": d.get("checkpoint"), "seed": pend["seed"], "written": pend["written"],
            "context": head_body,
            "candidates": [{"tokens": c["tokens"], "fit": c["fit"]} for c in pend["candidates"]]}])

    def edit(self, did: str, action: str, session: str, bar: int | None = None) -> dict:
        """repeat: copy bar `bar` (1-based) into the next slot. extend: repeat the last
        `bar` bars (1 or 2) as extra bars (Koch's Wiederholung; after a cadence, an
        Anhang). undo: remove the last bar."""
        with self._lock:
            d = self.load(did)
            if d.get("pending"):
                self._log_choice(d, None, session, verdict="skipped")
                d["pending"] = None
                self._clear_clips(d)
            if action == "repeat":
                if not (isinstance(bar, int) and 1 <= bar <= len(d["bars"])):
                    raise ValueError("no such bar")
                src = d["bars"][bar - 1]
                d["bars"].append({"tokens": list(src["tokens"]), "sig": src.get("sig"), "fit": None,
                                  "source": f"repeat of bar {bar}"})
            elif action == "extend":
                if bar not in (1, 2) or len(d["bars"]) < bar:
                    raise ValueError("extend repeats the last one or two bars")
                if len(d["bars"]) == 1:
                    raise ValueError("Koch repeats a middle bar, not the first: write on a bar first")
                roles, _ = self.frame_roles(d)
                after_close = roles[-1] in ("full_cadence", "half_cadence", "appendix")
                for k in range(len(d["bars"]) - bar, len(d["bars"])):
                    src = d["bars"][k]
                    d["bars"].append({"tokens": list(src["tokens"]), "sig": src.get("sig"), "fit": None,
                                      "source": f"repeat of bar {k + 1}",
                                      "extra": "appendix" if after_close else "extension"})
            elif action == "undo":
                if not d["bars"]:
                    raise ValueError("nothing to undo")
                d["bars"].pop()
            else:
                raise ValueError("unknown edit")
            self.taste.append([{"t": now(), "type": "bar.edit", "session": session, "source": "studio",
                                "draft": d["id"], "action": action, "bar": bar, "bars": len(d["bars"])}])
            self._save(d)
            return self.view(d)

    def preview(self, did: str) -> dict:
        """Render the whole draft so far."""
        with self._lock:
            d = self.load(did)
            if not d["bars"]:
                raise ValueError("no bars yet")
            w = self.writer()
            from . import piano
            prefix, head = self._tokens(d, w)
            piece = w.v.decode(prefix + self.body([b["tokens"] for b in d["bars"]], head, w.v["BAR"]) + [w.v["EOS"]])
            mix, _ = piano.render(piece, seed=0, bank="upright_kw", era=d["settings"]["era"])
            n = (d.get("preview") or {}).get("n", 0) + 1
            piano.write_wav(self._path(did) / "preview.wav", mix)
            d["preview"] = {"file": "preview.wav", "n": n, "bars": len(d["bars"])}
            self._save(d)
            return self.view(d)

    def save(self, did: str, session: str) -> dict:
        """Render the draft into renders/ as a normal piece (made_by "studio")."""
        with self._lock:
            d = self.load(did)
            if len(d["bars"]) < 2:
                raise ValueError("write at least two bars first")
            w = self.writer()
            from . import piano
            prefix, head = self._tokens(d, w)
            body = self.body([b["tokens"] for b in d["bars"]], head, w.v["BAR"])
            piece = w.v.decode(prefix + body + [w.v["EOS"]])
            mix, played = piano.render(piece, seed=0, bank="upright_kw", era=d["settings"]["era"])
            s = d["settings"]
            name = f"{time.strftime('%Y%m%d-%H%M')}-studio-{d['id'][-6:]}"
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
            for i in range(0, nb, 8):
                j = min(nb, i + 8)
                b0 = piece["bars"][i]["beat"]
                b1 = piece["bars"][j - 1]["beat"] + piece["bars"][j - 1]["len"]
                sections.append({"from": i + 1, "to": j, "start_sec": round(perf(b0), 2),
                                 "end_sec": round(perf(b1), 2)})
            (out / "sections.json").write_text(json.dumps(sections, indent=1) + "\n")
            picked = sum(b["source"] == "model" for b in d["bars"])
            meta = {
                "made_by": "studio", "created": now(), "order": 0,
                "title": f"Studio · {d['title']}", "seconds": round(len(mix) / piano.SR, 2), "bars": nb,
                "summary": f"{s['tonic']} {s['mode']} · {s['metre']} · written tempo ♩={s['tempo']} · "
                           f"{len(piece['notes'])} notes · {picked} bars chosen from the model's candidates",
                "conditioning": {"era": s["era"], "composer": s["composer"],
                                 "composer_label": s["composer"].replace("_", " ") if s["composer"] else None,
                                 "style": s["style"], "lineup": s["lineup"]},
                "model": {"name": Path(self.ckpt).parent.name, "checkpoint": self.ckpt,
                          "step": w.ck.get("step"), "val_loss": round(w.ck.get("val_loss", 0), 4)},
                "sampling": {"seed": 0, "picked_by": "you, bar by bar in the studio"},
                "note": f"Composed in the studio (draft {d['id']}), {nb} bars.",
                "studio": {"draft": d["id"], "frame": d["frame"],
                           "bars": [{"source": b["source"], "fit": b.get("fit")} for b in d["bars"]]},
                "render": {"takes": []},
            }
            (out / "meta.json").write_text(json.dumps(meta, indent=1) + "\n")
            d["saved"] = name
            self._save(d)
            self.taste.append([{"t": now(), "type": "studio.save", "session": session, "source": "studio",
                                "draft": d["id"], "piece": name, "bars": nb, "tokens": body,
                                "settings": s, "checkpoint": self.ckpt}])
            return self.view(d)

    def _clear_clips(self, d: dict) -> None:
        for f in self._path(d["id"]).glob("cand-*.wav"):
            f.unlink()
