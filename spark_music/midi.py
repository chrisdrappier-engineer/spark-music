r"""Read a Standard MIDI File (as written by LilyPond) into a Score.

A small, dependency-free reader for engraved MIDI: header, tracks, running
status, note on/off, tempo (FF 51), time signature (FF 58), key signature
(FF 59), track/instrument names (FF 03/04) and program changes. Channel 10
(drums) is skipped. Times are quantised to the score grid (1/12 quarter):
LilyPond MIDI is exactly on it, so steps = round(ticks * GRID / tpq).

MIDI has no bar lines, so a pickup (anacrusis) shifts every bar. LilyPond
writes the pickup at time 0 with no padding (checked on 122 Mutopia pieces:
51 have a pickup, all start at tick 0); `pickup` (grid steps) says how long
it is, and the caller has to know it (from the .ly source's \partial). The
pickup is right-aligned in a full first bar, as the MusicXML reader does.
Guessing the bar phase from the notes (onset counts, durations, notes
crossing the bar line) was right only 55-60% of the time, so it is not done.

Each track with notes becomes a part ({"name", "program"}) and a staff.
Dynamics are not read (velocity is engraver-dependent): MIDI pieces have no
DYN events.

    parse_midi(path_or_bytes) -> Score | raises ScoreError
"""

from __future__ import annotations

import bisect
from pathlib import Path
import struct

from .score import GRID, Bar, Note, Score, ScoreError, key_index


def _varlen(d: bytes, j: int) -> tuple[int, int]:
    v = 0
    for _ in range(4):
        c = d[j]
        j += 1
        v = (v << 7) | (c & 0x7F)
        if c < 0x80:
            return v, j
    raise ScoreError("bad variable-length number")


def read_smf(data: bytes) -> tuple[int, list[dict]]:
    """-> (ticks per quarter, tracks). Each track: name, program, notes
    [(on_tick, off_tick, pitch, velocity, channel)], metas [(tick, type, bytes)]."""
    if data[:4] != b"MThd":
        raise ScoreError("not a MIDI file")
    hlen = struct.unpack(">I", data[4:8])[0]
    fmt, ntr, div = struct.unpack(">HHH", data[8:14])
    if div & 0x8000:
        raise ScoreError("SMPTE time division")
    if fmt not in (0, 1):
        raise ScoreError(f"MIDI format {fmt}")
    i = 8 + hlen
    tracks = []
    for _ in range(ntr):
        if data[i:i + 4] != b"MTrk":
            raise ScoreError("missing track chunk")
        ln = struct.unpack(">I", data[i + 4:i + 8])[0]
        d = data[i + 8:i + 8 + ln]
        i += 8 + ln
        tr = {"name": "", "program": None, "notes": [], "metas": []}
        open_notes: dict[tuple[int, int], list] = {}
        tick = 0
        rs = None
        j = 0
        try:
            while j < len(d):
                dt, j = _varlen(d, j)
                tick += dt
                s = d[j]
                if s == 0xFF:
                    ty = d[j + 1]
                    ln2, j = _varlen(d, j + 2)
                    payload = d[j:j + ln2]
                    j += ln2
                    if ty == 0x2F:
                        break
                    if ty in (0x03, 0x04) and not tr["name"]:
                        tr["name"] = payload.decode("latin-1", "replace").strip()
                    elif ty in (0x51, 0x58, 0x59):
                        tr["metas"].append((tick, ty, payload))
                    continue
                if s in (0xF0, 0xF7):
                    ln2, j = _varlen(d, j + 1)
                    j += ln2
                    continue
                if s >= 0x80:
                    rs = s
                    j += 1
                elif rs is None:
                    raise ScoreError("data byte without status")
                kind, ch = rs >> 4, rs & 0x0F
                nbytes = 1 if kind in (0xC, 0xD) else 2
                a = d[j]
                b = d[j + 1] if nbytes == 2 else 0
                j += nbytes
                if kind == 0xC:
                    if ch != 9 and tr["program"] is None:
                        tr["program"] = a
                elif kind in (0x8, 0x9):
                    if ch == 9:
                        continue
                    k = (ch, a)
                    if kind == 0x9 and b > 0:
                        open_notes.setdefault(k, []).append([tick, b])
                    elif open_notes.get(k):
                        on, vel = open_notes[k].pop(0)
                        if tick > on:
                            tr["notes"].append((on, tick, a, vel, ch))
        except IndexError:
            raise ScoreError("truncated track")
        tracks.append(tr)
    return div, tracks


def _meta_events(tracks, ty):
    out = []
    for tr in tracks:
        out += [(t, p) for t, y, p in tr["metas"] if y == ty]
    out.sort(key=lambda e: e[0])
    return out


def parse_midi(src, pickup: int = 0, min_bars: int = 4, max_bars: int = 2000) -> Score:
    data = src if isinstance(src, (bytes, bytearray)) else Path(src).read_bytes()
    tpq, tracks = read_smf(bytes(data))

    def q(t: int) -> int:
        return round(t * GRID / tpq)

    # Parts: tracks that have notes.
    parts, notes_raw = [], []
    for tr in tracks:
        if not tr["notes"]:
            continue
        pi = len(parts)
        parts.append({"name": tr["name"], "program": tr["program"]})
        for on, off, pitch, vel, ch in tr["notes"]:
            notes_raw.append((q(on), max(1, q(off) - q(on)), pitch, pi))
    if not notes_raw:
        raise ScoreError("no notes")
    end = max(a + d for a, d, _, _ in notes_raw)

    ts_ev = [(q(t), p[0], 2 ** p[1]) for t, p in _meta_events(tracks, 0x58) if len(p) >= 2]
    tempo_ev = [(q(t), 60_000_000 / max(1, int.from_bytes(p[:3], "big"))) for t, p in _meta_events(tracks, 0x51)
                if len(p) >= 3]
    key_ev = []
    for t, p in _meta_events(tracks, 0x59):
        if len(p) >= 2:
            sf = p[0] - 256 if p[0] > 127 else p[0]
            key_ev.append((q(t), key_index(sf, "minor" if p[1] else "major")))
    if not ts_ev or ts_ev[0][0] > 0:
        ts_ev.insert(0, (0, 4, 4))

    def at(events, t, default):
        v = default
        for et, ev in events:
            if et <= t:
                v = ev
            else:
                break
        return v

    # Pickup: from the first time signature's region.
    n0, d0 = ts_ev[0][1], ts_ev[0][2]
    bar0 = round(n0 * 4 * GRID / d0)
    if bar0 <= 0 or bar0 > 12 * GRID:
        raise ScoreError(f"odd time signature {n0}/{d0}")
    pickup %= bar0
    pad = (bar0 - pickup) % bar0  # shift everything so the pickup ends at a bar line

    # Bars, walking the (shifted) timeline through time-signature changes.
    sh_ts = [(t + pad if t > 0 else 0, n, d) for t, n, d in ts_ev]
    dedup = {}
    for t, n, d in sh_ts:
        dedup[t] = (n, d)
    sh_ts = sorted(dedup.items())
    total = end + pad
    bars, starts = [], []
    t = 0
    k = 0
    while t < total:
        while k + 1 < len(sh_ts) and sh_ts[k + 1][0] <= t:
            k += 1
        n, d = sh_ts[k][1]
        length = round(n * 4 * GRID / d)
        if length <= 0 or length > 12 * GRID:
            raise ScoreError(f"odd time signature {n}/{d}")
        nxt = sh_ts[k + 1][0] if k + 1 < len(sh_ts) else None
        if nxt is not None and t < nxt < t + length:
            length = nxt - t  # a time-signature change mid-bar: cut the bar short
            if length <= 0:
                break
        src_t = max(0, t - pad)
        tempo = at(tempo_ev, src_t, 120.0)
        key = at(key_ev, src_t, 0)
        bars.append(Bar(n, d, key, round(tempo, 2), length))
        starts.append(t)
        t += length
        if len(bars) > max_bars:
            raise ScoreError("too long")
    if len(bars) < min_bars:
        raise ScoreError("too short")

    irregular = sum(1 for b in bars if b.length != round(b.num * 4 * GRID / b.den))
    notes = []
    seen = set()
    for a, dur, pitch, pi in sorted(notes_raw):
        if not 21 <= pitch <= 108:
            continue
        a += pad
        bi = bisect.bisect_right(starts, a) - 1
        key = (a, pitch, pi)
        if key in seen:
            continue
        seen.add(key)
        notes.append(Note(bi, a - starts[bi], pitch, dur, pi, pi))
    notes.sort(key=lambda n: (n.bar, n.pos, n.pitch))
    return Score(bars, notes, [], len(parts), irregular, parts)
