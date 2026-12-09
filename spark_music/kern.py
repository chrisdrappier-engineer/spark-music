"""Read a Humdrum **kern score into a Score.

A small reader for the NIFC (Fryderyk Chopin Institute) encodings and other
**kern files: spines and spine splits/joins (*^ *v *- *+ *x), chords, ties
([ _ ]), rests, grace notes (skipped), durations including dots, tuplet
numbers and rational durations (3%2), barlines (=), time signatures (*M),
key signatures (*k[...]) with the mode from the key designation (*G: major,
*g: minor), tempo (*MM), parts (*partN groups staves), instrument names
(*I"name and *I<code>) and **dynam spines (p, f, ... at the time they occur).
Other spines (**fing, **text, **mens, ...) are skipped. Repeats are not
expanded. Notes land on the score grid (1/12 quarter); off-grid tuplets are
rounded.

    parse_kern(text) -> (Score, info) | raises ScoreError
    info: {"meta": {"COM": [...], ...}, "part_names": [...], "part_codes": [...], "has_text": [...]}
"""

from __future__ import annotations

import re
from fractions import Fraction

from .score import DYNAMICS, GRID, Bar, Note, Score, ScoreError, key_index

STEPS_WHOLE = 4 * GRID
PC = {"c": 0, "d": 2, "e": 4, "f": 5, "g": 7, "a": 9, "b": 11}
# Humdrum instrument codes -> words spark_music.instruments understands.
CODES = {"piano": "piano", "pianof": "piano", "forte": "piano", "cemba": "harpsichord", "clavi": "harpsichord",
         "organ": "organ", "harp": "harp", "guitr": "guitar", "lute": "lute", "vioin": "violin",
         "violn": "violin", "viola": "viola", "cello": "cello", "cbass": "contrabass", "flt": "flute",
         "picco": "flute", "recor": "recorder", "oboe": "oboe", "cangl": "oboe", "clars": "clarinet",
         "clar": "clarinet", "fagot": "bassoon", "bassn": "bassoon", "cor": "horn", "tromp": "trumpet",
         "trump": "trumpet", "tromb": "trombone", "tuba": "tuba", "timpa": "timpani", "soprn": "soprano",
         "mezzo": "alto", "calto": "alto", "alto": "alto", "tenor": "tenor", "barit": "bass", "bass": "bass",
         "vox": "voice", "voice": "voice", "cant": "voice"}
TOKEN_DUR = re.compile(r"(\d+)(?:%(\d+))?(\.*)")


def duration(tok: str) -> Fraction | None:
    """Duration in grid steps of one kern note/rest token (None if it has none)."""
    m = TOKEN_DUR.search(tok)
    if not m:
        return None
    num, den, dots = m.group(1), m.group(2), m.group(3)
    recip = Fraction(int(num), int(den) if den else 1)
    if recip == 0:  # 0 = breve, 00 = long
        base = Fraction(STEPS_WHOLE * (2 if num == "0" else 4))
    else:
        base = STEPS_WHOLE / recip
    total, add = base, base
    for _ in dots:
        add /= 2
        total += add
    return total


def pitch(tok: str) -> int | None:
    m = re.search(r"([a-gA-G])\1*", tok)
    if not m:
        return None
    letters = m.group(0)
    n = len(letters)
    octave = 3 + n if letters[0].islower() else 4 - n
    acc = tok[m.end():]
    alter = 0
    for ch in acc:
        if ch == "#":
            alter += 1
        elif ch == "-":
            alter -= 1
        else:
            break
    return 12 * (octave + 1) + PC[letters[0].lower()] + alter


def parse_kern(text: str, min_bars: int = 4) -> tuple[Score, dict]:
    lines = text.splitlines()
    meta: dict[str, list[str]] = {}
    for line in lines:
        if line.startswith("!!!") and ":" in line:
            k, v = line[3:].split(":", 1)
            meta.setdefault(k.strip(), []).append(v.strip())
    # Columns: (exclusive type, origin spine index)
    cols: list[list] | None = None
    n_spines = 0
    spine_part: dict[int, str] = {}
    spine_name: dict[int, str] = {}
    spine_code: dict[int, str] = {}
    busy: list[Fraction] = []
    T = Fraction(0)
    ts = (4, 4)
    key_sig = 0
    mode = "major"
    tempo = None
    barlines: list[list] = []  # [time, (num, den), key, label, tempo]
    events = []  # (time, dur, pitch, spine, tie_start, tie_cont, tie_end)
    dyn_events = []
    for raw in lines:
        if not raw or raw.startswith("!"):
            continue
        toks = raw.split("\t")
        if raw.startswith("**"):
            cols = [[t, i] for i, t in enumerate(toks)]
            n_spines = len(toks)
            busy = [Fraction(0)] * len(cols)
            continue
        if cols is None:
            continue
        if len(toks) != len(cols):
            raise ScoreError("spine count mismatch")
        if raw.startswith("*"):
            if any(t in ("*^", "*v", "*-", "*+", "*x") for t in toks):
                new, new_busy = [], []
                i = 0
                while i < len(toks):
                    t = toks[i]
                    if t == "*^":
                        new += [list(cols[i]), list(cols[i])]
                        new_busy += [busy[i], busy[i]]
                    elif t == "*v":
                        j = i
                        while j < len(toks) and toks[j] == "*v":
                            j += 1
                        new.append(list(cols[i]))
                        new_busy.append(max(busy[i:j]))
                        i = j
                        continue
                    elif t == "*-":
                        pass
                    elif t == "*+":
                        new += [list(cols[i]), ["**unknown", n_spines]]
                        new_busy += [busy[i], T]
                        n_spines += 1
                    elif t == "*x" and i + 1 < len(toks) and toks[i + 1] == "*x":
                        new += [list(cols[i + 1]), list(cols[i])]
                        new_busy += [busy[i + 1], busy[i]]
                        i += 2
                        continue
                    else:
                        new.append(list(cols[i]))
                        new_busy.append(busy[i])
                    i += 1
                cols, busy = new, new_busy
                continue
            for t, (typ, sp) in zip(toks, cols):
                if typ != "**kern":
                    continue
                if t.startswith("*part"):
                    spine_part.setdefault(sp, t[5:])
                elif t.startswith('*I"'):
                    spine_name.setdefault(sp, t[3:])
                elif re.fullmatch(r"\*I[a-z]+", t):
                    spine_code.setdefault(sp, t[2:])
                elif re.fullmatch(r"\*M\d+/\d+", t):
                    n, d = t[2:].split("/")
                    ts = (int(n), int(d))
                elif t.startswith("*k["):
                    acc = t[3:-1]
                    key_sig = acc.count("#") - acc.count("-")
                elif re.fullmatch(r"\*[a-gA-G][#-]?:", t):
                    mode = "major" if t[1].isupper() else "minor"
                elif re.fullmatch(r"\*MM\d+(\.\d+)?", t):
                    v = float(t[3:])
                    if 20 <= v <= 400:
                        tempo = v
            # Changes written just after a barline belong to the bar it opens.
            if barlines and barlines[-1][0] == T:
                barlines[-1][1], barlines[-1][2], barlines[-1][4] = ts, key_index(key_sig, mode), tempo
            continue
        if raw.startswith("="):
            if barlines and barlines[-1][0] == T:
                continue  # double barline / repeat sign at the same time
            barlines.append([T, ts, key_index(key_sig, mode), toks[0], tempo])
            continue
        # A data line.
        for ci, (t, (typ, sp)) in enumerate(zip(toks, cols)):
            if t == ".":
                continue
            if typ == "**dynam":
                for word in re.findall(r"[a-z]+", t):
                    if word in DYNAMICS:
                        dyn_events.append((T, DYNAMICS.index(word)))
                continue
            if typ != "**kern":
                continue
            d_line = None
            for sub in t.split(" "):
                if not sub or "q" in sub or "Q" in sub:
                    continue  # grace notes take no time
                d = duration(sub)
                if d is None:
                    continue
                d_line = d if d_line is None else min(d_line, d)
                if "r" in sub:
                    continue
                p = pitch(sub)
                if p is None:
                    continue
                events.append((T, d, p, sp, "[" in sub, "_" in sub, "]" in sub))
            if d_line is not None:
                busy[ci] = T + d_line
        nxt = [b for b in busy if b > T]
        if nxt:
            T = min(nxt)  # else a zero-length line (grace notes only): time stays
    end = max(T, max(busy, default=T))
    if not events:
        raise ScoreError("no notes")

    # Bars from the barlines (segment between consecutive barlines).
    starts = [b[0] for b in barlines]
    if not starts or starts[0] > 0:
        first_ts = barlines[0][1] if barlines else ts
        first_key = barlines[0][2] if barlines else key_index(key_sig, mode)
        barlines.insert(0, [Fraction(0), first_ts, first_key, "=0", barlines[0][4] if barlines else tempo])
        starts.insert(0, Fraction(0))
    segs = []
    for i, (t0, bts, bkey, label, btempo) in enumerate(barlines):
        t1 = barlines[i + 1][0] if i + 1 < len(barlines) else end
        if t1 > t0:
            segs.append((t0, t1, bts, bkey, btempo))
    if len(segs) < min_bars:
        raise ScoreError("too short")
    first_tempo = next((s[4] for s in segs if s[4]), 100.0)
    bars, bar_starts = [], []
    irregular = 0
    pad = Fraction(0)
    cur_tempo = first_tempo
    for i, (t0, t1, bts, bkey, btempo) in enumerate(segs):
        n, d = bts
        length = round(n * 4 * GRID / d)
        if length <= 0 or length > 12 * GRID:
            raise ScoreError(f"odd time signature {n}/{d}")
        actual = t1 - t0
        if i == 0 and actual < length:
            pad = length - actual  # pickup: right-align it in a full first bar
        elif abs(actual - length) > 1 and i < len(segs) - 1:
            irregular += 1
        cur_tempo = btempo or cur_tempo
        bars.append(Bar(n, d, bkey, cur_tempo, length))
        bar_starts.append(t0)
    if irregular > max(2, 0.05 * len(bars)):
        raise ScoreError(f"{irregular}/{len(bars)} irregular measures")

    # Ties: merge continuations into the open note of the same pitch and spine.
    parts_order: list[str] = []
    part_of_spine: dict[int, int] = {}
    kern_spines = sorted({e[3] for e in events})
    for sp in kern_spines:
        key = spine_part.get(sp, f"spine{sp}")
        if key not in parts_order:
            parts_order.append(key)
        part_of_spine[sp] = parts_order.index(key)
    open_ties: dict[tuple[int, int], list] = {}
    merged = []
    for t, d, p, sp, ts_, tc, te in sorted(events, key=lambda e: (e[0], e[2])):
        k = (sp, p)
        if (tc or te) and k in open_ties:
            o = open_ties[k]
            o[1] = t + d - o[0]
            if te:
                del open_ties[k]
            continue
        n = [t, d, p, sp]
        merged.append(n)
        if ts_:
            open_ties[k] = n
    import bisect
    notes = []
    seen = set()
    for t, d, p, sp in merged:
        if not 21 <= p <= 108:
            continue
        bi = bisect.bisect_right(bar_starts, t) - 1
        if bi < 0:
            continue
        pos = round(t - bar_starts[bi] + (pad if bi == 0 else 0))
        pi = part_of_spine[sp]
        k = (bi, pos, p, pi)
        if k in seen:
            continue
        seen.add(k)
        notes.append(Note(bi, pos, p, max(1, round(d)), sp, pi))
    notes.sort(key=lambda n: (n.bar, n.pos, n.pitch))
    dyn = []
    for t, lv in dyn_events:
        bi = bisect.bisect_right(bar_starts, t) - 1
        if bi >= 0:
            pos = round(t - bar_starts[bi] + (pad if bi == 0 else 0))
            dyn.append((bi, min(max(pos, 0), bars[bi].length - 1), lv))
    # Part names and codes: from any of the part's spines.
    names, codes = [], []
    for key in parts_order:
        sps = [sp for sp in kern_spines if part_of_spine[sp] == parts_order.index(key)]
        names.append(next((spine_name[s] for s in sps if s in spine_name), ""))
        c = next((spine_code[s] for s in sps if s in spine_code), "")
        codes.append(CODES.get(c, c))
    staves = [len([sp for sp in kern_spines if part_of_spine[sp] == i]) for i in range(len(parts_order))]
    parts = [{"name": " ".join(x for x in (codes[i], names[i]) if x), "program": None}
             for i in range(len(parts_order))]
    info = {"meta": meta, "part_names": names, "part_codes": codes, "staves_per_part": staves}
    return Score(bars, notes, sorted(set(dyn)), len(kern_spines), irregular, parts), info
