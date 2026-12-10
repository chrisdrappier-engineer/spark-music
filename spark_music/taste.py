"""The taste event log: an append-only JSON-lines file of the user's judgements.

See docs/taste-data.md. Events are never edited in place. Everything else,
such as each piece's current rating and note, is derived by folding the log.

The web player writes these event types (other tools may add more):

    session.start   one listening session (a page load): device, page version
    rating.point    {piece, level, dimension, value, scale}
    rating.clear    {piece, level, dimension}
    note.set        {piece, text}: the piece's whole note, as it now reads
    playback        {piece, event: play|pause|seek|ended|skip|take, at, ...}

The studio (spark_music/studio.py, the player's Compose tab) writes its own
events server-side: bar.choice (context and candidate tokens, role, the pick
or "none"/"skipped", which candidates were heard), bar.edit (repeat, undo) and
studio.save.

`piece` is the render id (its folder name under renders/). Renders get
trashed when new batches arrive, so the server also stores `ref` on every
piece event: what made the piece (title, checkpoint, seed, sha1 of
piece.mid). That way a judgement still points at reproducible music after
its folder is gone.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

NOTE_MAX = 4000
LEVELS = ("note", "beat", "bar", "phrase", "section", "piece")
DIMENSIONS = ("overall", "melody", "harmony", "rhythm", "texture", "mood", "sound")
PLAYBACK = ("play", "pause", "seek", "ended", "skip", "take")
SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{4,64}$")
MAX_BATCH = 200


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


def _num(v, name: str, lo: float = 0.0, hi: float = 86_400.0) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= hi:
        raise ValueError(f"{name} must be a number from {lo:g} to {hi:g}")
    return round(float(v), 3)


def piece_ref(d: Path) -> dict:
    """What made a render, so an event about it stays meaningful after the folder is gone."""
    ref: dict = {}
    try:
        meta = json.loads((d / "meta.json").read_text())
    except (OSError, ValueError):
        meta = {}
    if isinstance(meta, dict):
        model, sampling = meta.get("model") or {}, meta.get("sampling") or {}
        ref = {"title": meta.get("title"), "created": meta.get("created"),
               "checkpoint": model.get("checkpoint"), "step": model.get("step"),
               "seed": sampling.get("seed"), "conditioning": meta.get("conditioning")}
    if (d / "piece.mid").is_file():
        ref["midi_sha1"] = hashlib.sha1((d / "piece.mid").read_bytes()).hexdigest()
    return {k: v for k, v in ref.items() if v is not None}


class TasteLog:
    """Append-only events.jsonl, plus a cached fold of each piece's current opinion."""

    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.path = self.dir / "events.jsonl"
        self._lock = threading.Lock()
        self._cache_key = None
        self._opinions: dict[str, dict] = {}
        self._refs: dict[str, dict] = {}

    # ---------------------------------------------------------------- writing

    def append(self, events: list[dict]) -> None:
        if not events:
            return
        lines = "".join(json.dumps(e, ensure_ascii=False, separators=(",", ":")) + "\n" for e in events)
        with self._lock:
            self.dir.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as f:
                f.write(lines)
                f.flush()
                os.fsync(f.fileno())

    def validate(self, body, renders: Path, page: str = "") -> list[dict]:
        """Turn a POST body {session, events: [...]} into log events. Raises ValueError.

        The server stamps each event with its own time ("t"); the browser's time
        is kept as "ct" for ordering events within a session."""
        if not isinstance(body, dict):
            raise ValueError("expected an object")
        session = body.get("session")
        if not isinstance(session, str) or not SESSION_RE.match(session):
            raise ValueError("session must be a short id")
        raw = body.get("events")
        if not isinstance(raw, list) or not raw:
            raise ValueError("events must be a non-empty list")
        if len(raw) > MAX_BATCH:
            raise ValueError(f"at most {MAX_BATCH} events at once")
        renders = renders.resolve()
        out, t = [], now()
        for e in raw:
            if not isinstance(e, dict):
                raise ValueError("each event must be an object")
            kind = e.get("type")
            ev: dict = {"t": t, "type": kind, "session": session, "source": "player"}
            ct = e.get("ct")
            if isinstance(ct, str) and len(ct) <= 40:
                ev["ct"] = ct
            if kind == "session.start":
                ua = e.get("device")
                ev["device"] = ua[:300] if isinstance(ua, str) else ""
                ev["page"] = page
                out.append(ev)
                continue
            piece = e.get("piece")
            d = (renders / str(piece)).resolve() if isinstance(piece, str) and piece else None
            if d is None or d.parent != renders or not (d / "mix.wav").is_file():
                raise ValueError(f"no such piece: {piece!r}")
            ev["piece"] = piece
            if kind in ("rating.point", "rating.clear"):
                level, dim = e.get("level", "piece"), e.get("dimension", "overall")
                if level not in LEVELS:
                    raise ValueError(f"level must be one of {', '.join(LEVELS)}")
                if dim not in DIMENSIONS:
                    raise ValueError(f"dimension must be one of {', '.join(DIMENSIONS)}")
                if level != "piece":
                    raise ValueError("the player only rates whole pieces so far")
                ev.update(level=level, dimension=dim)
                if kind == "rating.point":
                    v = e.get("value")
                    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v <= 5:
                        raise ValueError("value must be a whole number from 1 to 5")
                    ev.update(value=v, scale="stars5")
            elif kind == "note.set":
                text = e.get("text")
                if not isinstance(text, str):
                    raise ValueError("text must be text")
                ev["text"] = text.strip()[:NOTE_MAX]
            elif kind == "playback":
                pe = e.get("event")
                if pe not in PLAYBACK:
                    raise ValueError(f"playback event must be one of {', '.join(PLAYBACK)}")
                ev["event"] = pe
                ev["at"] = _num(e.get("at", 0), "at")
                if pe == "seek":
                    ev["from"] = _num(e.get("from", 0), "from")
                if pe in ("skip", "ended", "pause") and e.get("duration") is not None:
                    ev["duration"] = _num(e["duration"], "duration")
                take = e.get("take")
                if isinstance(take, str) and re.fullmatch(r"[a-z0-9_]{1,40}", take):
                    ev["take"] = take
            else:
                raise ValueError(f"unknown event type: {kind!r}")
            if kind != "playback" or pe in ("play", "skip", "ended"):
                ev["ref"] = self._ref(piece, d)
            out.append(ev)
        return out

    def _ref(self, piece: str, d: Path) -> dict:
        # One render folder's ref doesn't change unless it is rewritten in place.
        key = (piece, (d / "mix.wav").stat().st_mtime_ns)
        if key not in self._refs:
            self._refs[key] = piece_ref(d)
        return self._refs[key]

    # ---------------------------------------------------------------- reading

    def events(self):
        """Every event in the log, skipping lines that don't parse (a torn last line)."""
        try:
            f = open(self.path, encoding="utf-8")
        except FileNotFoundError:
            return
        with f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if isinstance(e, dict):
                    yield e

    def opinions(self) -> dict[str, dict]:
        """piece -> {"rating" 0-5, "note", "updated"}: the latest whole-piece overall rating and note."""
        try:
            st = self.path.stat()
            key = (st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            return {}
        with self._lock:
            if key == self._cache_key:
                return self._opinions
        ops: dict[str, dict] = {}
        for e in self.events():
            p = e.get("piece")
            if not isinstance(p, str):
                continue
            kind = e.get("type")
            o = ops.setdefault(p, {"rating": 0, "note": "", "updated": None})
            if kind in ("rating.point", "rating.clear") and e.get("level") == "piece" \
                    and e.get("dimension") == "overall":
                v = e.get("value") if kind == "rating.point" else 0
                o["rating"] = v if isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 5 else 0
                o["updated"] = e.get("t")
            elif kind == "note.set" and isinstance(e.get("text"), str):
                o["note"] = e["text"]
                o["updated"] = e.get("t")
        with self._lock:
            self._cache_key, self._opinions = key, ops
        return ops

    def opinion(self, piece: str) -> dict:
        return dict(self.opinions().get(piece) or {"rating": 0, "note": "", "updated": None})
