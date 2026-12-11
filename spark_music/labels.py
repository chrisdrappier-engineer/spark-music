"""Bar roles for training data, found by rule (docs/bar-roles.md, docs/role-labels.md).

Every bar of a tokenised piece gets one role from the studio's vocabulary
(spark_music/roles.json):

  opening, answer, incision, continuation, approach,
  half_cadence, full_cadence, deceptive, extension, appendix

How:

1. **Notes on one time line.** Bars are laid end to end (bar length from
   the metre), so notes held over a bar line still sound in the next bar.
2. **Key.** The key signature gives a major key and its relative minor; the
   one with more evidence wins (the final bass note, the raised leading tone
   of the minor). Mid-piece key signatures start a new span.
3. **Cadences.** In each bar, every bass onset is a candidate arrival. An
   arrival is a cadence when, from it to the bar line, the bass stays on the
   chord and the sounding notes are mostly chord tones, and it lasts long
   enough to be heard as a stop (closure: the longest note struck at the
   arrival against the usual note length just before it):
     full_cadence  dominant bass (V) before, tonic triad with tonic bass after
                   (also a close in the dominant or relative key: Koch's
                   first period ends in V)
     half_cadence  dominant triad with dominant bass, not resolved straight
                   away on the next downbeat
     deceptive     dominant bass before, VI after
4. **Phrases.** A dynamic programme splits the piece into phrases that end
   on cadences, preferring 4- and 8-bar phrases (Koch's *enger Satz*, the
   period of the English books), so a V chord in the middle of a phrase
   isn't taken for a close.
5. **Roles inside a phrase.** The first bar is the opening, or the answer
   after a half cadence (the consequent). The second bar of a phrase of four
   or more is the incision (Koch's *Einschnitt*). The bar before a full close
   is the approach. A bar that repeats the bar before exactly is an
   extension (Koch's *Wiederholung*); a short phrase after a full close that
   closes again is an appendix (*Anhang*). Everything else is continuation.

The rules are rough by design and give a role to every bar; label_piece also
returns the evidence (cadence type, key, closure) so the rules can be checked.
"""

from __future__ import annotations

import bisect
from dataclasses import dataclass, field

GRID = 12  # positions per quarter note (spark_music.score.GRID)

ROLES = ["opening", "answer", "incision", "continuation", "approach",
         "half_cadence", "full_cadence", "deceptive", "extension", "appendix"]


@dataclass
class Bar:
    start: int                 # absolute position of the bar line
    length: int
    key: int                   # key signature's KEY token value (0-23)
    num: int = 4
    notes: list = field(default_factory=list)   # (onset, pitch, dur), absolute times


# ------------------------------------------------------------------ tokens -> bars

def bars_from_tokens(itos: list[str], toks, bar_idx: list[int]) -> list[Bar]:
    """One Bar per BAR token. bar_idx are the BAR positions in toks (pieces.jsonl `bars`)."""
    bars: list[Bar] = []
    start, length, key, num = 0, 4 * GRID, 0, 4
    ends = list(bar_idx[1:]) + [len(toks)]
    for b, e in zip(bar_idx, ends):
        if bars:
            start = bars[-1].start + bars[-1].length
        pos, pitch, notes = 0, None, []
        for t in toks[b + 1: e]:
            s = itos[int(t)]
            k, _, v = s.partition("_")
            if k == "TS":
                n, d = map(int, v.split("/"))
                length, num = round(n * 4 * GRID / d), n
            elif k == "KEY":
                key = int(v)
            elif k == "POS":
                pos = int(v)
            elif k == "PITCH":
                pitch = int(v)
            elif k == "DUR" and pitch is not None:
                notes.append((start + pos, pitch, int(v)))
                pitch = None
        bars.append(Bar(start, length, key, num, notes))
    return bars


# ------------------------------------------------------------------ harmony helpers

def chords(t: int, minor: bool) -> dict[str, set[int]]:
    third = 3 if minor else 4
    six = (t + (8 if minor else 9)) % 12
    return {"I": {t, (t + third) % 12, (t + 7) % 12},
            "V": {(t + 7) % 12, (t + 11) % 12, (t + 2) % 12, (t + 5) % 12},  # with the 7th
            "VI": {six, t, (t + third) % 12},
            "tonic": t, "dom": (t + 7) % 12, "six": six}


class Timeline:
    """All notes of a piece, for 'what sounds at time x' and 'what is the bass'."""

    def __init__(self, bars: list[Bar]):
        self.notes = sorted(n for b in bars for n in b.notes)
        self.onsets = [n[0] for n in self.notes]
        self.longest = max((max(d, 1) for _, _, d in self.notes), default=1)

    def sounding(self, a: int, b: int) -> list[tuple[int, int, int]]:
        """(pitch, overlap duration, onset) of notes sounding somewhere in [a, b)."""
        out = []
        lo = bisect.bisect_left(self.onsets, a - self.longest)
        hi = bisect.bisect_left(self.onsets, b)
        for on, p, d in self.notes[lo:hi]:
            ov = min(on + max(d, 1), b) - max(on, a)
            if ov > 0:
                out.append((p, ov, on))
        return out

    def bass_at(self, x: int) -> int | None:
        s = [p for p, _, _ in self.sounding(x, x + 1)]
        return min(s) if s else None


def chord_share(snd, chord: set[int]) -> float:
    tot = sum(ov for _, ov, _ in snd)
    return sum(ov for p, ov, _ in snd if p % 12 in chord) / tot if tot else 0.0


# ------------------------------------------------------------------ key per span

def key_spans(bars: list[Bar], tl: Timeline) -> list[tuple[int, bool]]:
    """(tonic pitch class, minor) for every bar: major or relative minor of its key signature."""
    out = []
    i = 0
    while i < len(bars):
        j = i
        while j < len(bars) and bars[j].key == bars[i].key:
            j += 1
        sig = bars[i].key
        if sig >= 12:  # already labelled minor
            choice = (sig % 12, True)
        else:
            maj, mnr = sig % 12, (sig + 9) % 12
            lead = (mnr + 11) % 12          # raised 7th of the minor key
            span = [n for b in bars[i:j] for n in b.notes]
            tot = sum(d for _, _, d in span) or 1
            lead_share = sum(d for _, p, d in span if p % 12 == lead) / tot
            last = bars[j - 1]
            fb = tl.bass_at(max(last.start, max((o for o, _, _ in last.notes), default=last.start)))
            first = next((b for b in bars[i:j] if b.notes), bars[i])
            sb = tl.bass_at(min((o for o, _, _ in first.notes), default=first.start))
            score = 0.0
            score += 1.0 if fb is not None and fb % 12 == mnr else -1.0 if fb is not None and fb % 12 == maj else 0
            score += 0.5 if sb is not None and sb % 12 == mnr else -0.5 if sb is not None and sb % 12 == maj else 0
            score += 1.0 if lead_share > 0.03 else -0.5
            choice = (mnr, True) if score > 0.5 else (maj, False)
            if j == len(bars) and fb is not None and fb % 12 not in (maj, mnr):
                # Modal pieces (Renaissance, early Baroque) often end away from both keys the
                # signature allows; pieces end on their final, so the final chord names the key.
                fin = {p % 12 for p, _, _ in tl.sounding(last.start, last.start + last.length)}
                choice = (fb % 12, (fb + 3) % 12 in fin and (fb + 4) % 12 not in fin)
        out += [choice] * (j - i)
        i = j
    return out


# ------------------------------------------------------------------ cadences

def closure_at(at: int, end: int, tl: Timeline) -> float:
    """0..1: how much the music stops at `at`: the longest note struck there against the
    usual note length in the two beats before. A held arrival after quick notes is a stop,
    even over a moving accompaniment; one more crotchet in a run of crotchets is not."""
    lo = bisect.bisect_left(tl.onsets, at - 2 * GRID)
    hi = bisect.bisect_right(tl.onsets, at)
    struck = [d for o, _, d in tl.notes[lo:hi] if o == at]
    before = sorted(d for o, _, d in tl.notes[lo:hi] if o < at)
    if not struck:
        return 0.0
    usual = before[len(before) // 2] if before else GRID
    by_length = (max(struck) / max(usual, 1) - 1.0) / 2.0
    # ... or nothing moves for a while after it (the end of a piece, a rest after the close)
    i = bisect.bisect_right(tl.onsets, at)
    nxt = tl.onsets[i] if i < len(tl.onsets) else at + 4 * GRID
    starts = sorted(set(tl.onsets[lo:hi]))
    gaps = sorted(b - a for a, b in zip(starts, starts[1:])) or [GRID]
    by_gap = ((nxt - at) / max(gaps[len(gaps) // 2], 1) - 1.0) / 2.0
    return max(0.0, min(1.0, max(by_length, by_gap)))


def cadence(bar: Bar, nxt: Bar | None, key: tuple[int, bool], tl: Timeline) -> dict | None:
    """The strongest cadence arriving in this bar, or None."""
    if not bar.notes:
        return None
    end = bar.start + bar.length
    onsets = sorted({o for o, _, _ in bar.notes})
    bass_onsets = [o for o in onsets if tl.bass_at(o) in {p for oo, p, _ in bar.notes if oo == o}]
    best = None
    t, minor = key
    tries = [("home", t, minor), ("V", (t + 7) % 12, False), ("rel", (t + 3) % 12 if minor else (t + 9) % 12, not minor)]
    for at in bass_onsets:
        span = end - at
        if span < min(GRID, bar.length // 2):
            continue  # too short to be heard as a stop
        after = tl.sounding(at, end)
        closure = closure_at(at, end, tl)
        before_bass = tl.bass_at(at - 1)
        before = tl.sounding(max(0, at - 2 * GRID), at)
        bass = tl.bass_at(at)
        basses_after = {p % 12 for p, _, on in after if on >= at and p == tl.bass_at(on)}
        for where, tt, mm in tries:
            c = chords(tt, mm)
            kind = None
            if (bass is not None and bass % 12 == c["tonic"] and basses_after <= c["I"]
                    and chord_share(after, c["I"]) >= 0.6 and before_bass is not None
                    and before_bass % 12 == c["dom"] and chord_share(before, c["V"]) >= 0.5):
                kind = "full_cadence"
            elif (where == "home" and bass is not None and bass % 12 == c["tonic"] and basses_after <= c["I"]
                  and chord_share(after, c["I"]) >= 0.6 and before_bass is not None
                  and before_bass % 12 == (c["tonic"] + 5) % 12):
                kind = "full_cadence"  # plagal (IV-I), weaker
                closure *= 0.8
            elif (where == "home" and bass is not None and bass % 12 == c["dom"] and basses_after <= c["V"]
                  and chord_share(after, c["V"]) >= 0.6):
                kind = "half_cadence"
            elif (where == "home" and bass is not None and bass % 12 == c["six"] and before_bass is not None
                  and before_bass % 12 == c["dom"] and chord_share(after, c["VI"]) >= 0.6):
                kind = "deceptive"
            if kind is None:
                continue
            if kind == "half_cadence":
                strong = (at - bar.start) == 0 or (bar.num % 2 == 0 and (at - bar.start) * 2 == bar.length)
                if not strong or closure < 0.5 or (before_bass is not None and before_bass % 12 == c["dom"]):
                    continue  # a V reached off the beat, in motion, or merely held over is no half close
            if kind == "half_cadence" and nxt is not None and nxt.notes:
                nb = tl.bass_at(nxt.start)
                if nb is not None and nb % 12 == c["tonic"] and closure < 0.6:
                    continue  # V that resolves at once is the approach, not a half close
            top = max((p for p, _, on in after if on <= at + GRID), default=None)
            perfect = kind == "full_cadence" and top is not None and top % 12 == c["tonic"]
            strength = closure * (1.0 if where == "home" else 0.8) * (1.0 if kind != "full_cadence" else (1.2 if perfect else 0.9))
            cand = {"type": kind, "key": where, "at": at - bar.start, "closure": round(closure, 2),
                    "perfect": perfect, "strength": round(strength, 3)}
            if best is None or cand["strength"] > best["strength"]:
                best = cand
    if best and best["closure"] < 0.25:
        return None
    return best


# ------------------------------------------------------------------ phrases and roles

LEN_PRIOR = {1: -1.5, 2: 0.0, 3: 0.15, 4: 1.0, 5: 0.2, 6: 0.35, 7: 0.0, 8: 0.7}


def len_prior(n: int) -> float:
    return LEN_PRIOR.get(n, -0.15 * (n - 8))


def phrases(cads: list[dict | None]) -> list[tuple[int, int]]:
    """Split bars 0..n-1 into phrases [i, j] (inclusive), each ending on a cadence where possible."""
    n = len(cads)
    best = [0.0] + [-1e9] * n
    back = [0] * (n + 1)
    for j in range(1, n + 1):
        c = cads[j - 1]
        end_score = (1.5 * c["strength"] if c else -0.8) + (0.8 if j == n else 0.0)
        for i in range(max(0, j - 16), j):
            s = best[i] + end_score + len_prior(j - i)
            if s > best[j]:
                best[j], back[j] = s, i
    out, j = [], n
    while j > 0:
        out.append((back[j], j - 1))
        j = back[j]
    return out[::-1]


def same_bar(a: Bar, b: Bar) -> bool:
    if not a.notes or a.length != b.length:
        return False
    return ({(o - a.start, p) for o, p, _ in a.notes} == {(o - b.start, p) for o, p, _ in b.notes})


def tonic_only(bar: Bar, key: tuple[int, bool], tl: Timeline) -> bool:
    """The bar sounds the tonic chord over a tonic bass throughout."""
    c = chords(*key)
    snd = tl.sounding(bar.start, bar.start + bar.length)
    basses = {tl.bass_at(o) for o, _, _ in bar.notes} | {tl.bass_at(bar.start)}
    basses.discard(None)
    return bool(snd) and all(b % 12 == c["tonic"] for b in basses) and chord_share(snd, c["I"]) >= 0.85


def label_piece(bars: list[Bar]) -> tuple[list[str], list[dict]]:
    """A role for every bar, and the evidence: per bar {cadence, key, phrase}."""
    if not bars:
        return [], []
    tl = Timeline(bars)
    keys = key_spans(bars, tl)
    cads = [cadence(b, bars[i + 1] if i + 1 < len(bars) else None, keys[i], tl)
            for i, b in enumerate(bars)]
    # A piece often holds or repeats its tonic chord after the final close: those bars
    # are an appendix, and the phrases end at the close before them.
    tail = len(bars)
    last_fc = max((k for k, c in enumerate(cads) if c and c["type"] == "full_cadence"), default=None)
    if last_fc is not None and all(not b.notes or tonic_only(b, keys[k], tl)
                                   for k, b in enumerate(bars) if k > last_fc):
        tail = last_fc + 1
    segs = phrases(cads[:tail])
    roles = ["continuation"] * len(bars)
    for k in range(tail, len(bars)):
        roles[k] = "appendix"
    prev_close, prev_len = None, 0
    for i, j in segs:
        c = cads[j]
        close = c["type"] if c else None
        if close:
            roles[j] = close
        if close == "full_cadence" and j - 1 > i:
            roles[j - 1] = "approach"
        if j > i or not close:
            roles[i] = "answer" if prev_close == "half_cadence" else "opening"
        if j - i + 1 >= 4 and roles[i + 1] == "continuation":
            roles[i + 1] = "incision"
        for k in range(i + 1, j + (0 if close else 1)):
            if same_bar(bars[k], bars[k - 1]) and roles[k] in ("continuation", "incision", "approach"):
                roles[k] = "extension"
        if prev_close == "full_cadence" and prev_len >= 3 and close == "full_cadence" and j - i + 1 <= 2:
            for k in range(i, j + 1):
                roles[k] = "appendix"  # the close said again (Koch's Anhang)
        else:
            prev_len = j - i + 1
        prev_close = close if close else prev_close
    # After a full close, bars that only hold the tonic chord (or rest) confirm it: appendix.
    for k in range(1, len(bars)):
        if roles[k - 1] in ("full_cadence", "appendix") and roles[k] not in ("full_cadence",) and (
                not bars[k].notes or tonic_only(bars[k], keys[k], tl)):
            roles[k] = "appendix"
    evidence = []
    seg_of = {k: pi for pi, (i, j) in enumerate(segs) for k in range(i, j + 1)}
    for k in range(tail, len(bars)):
        seg_of[k] = len(segs) - 1
    for k in range(len(bars)):
        evidence.append({"cadence": cads[k], "key": [keys[k][0], keys[k][1]], "phrase": seg_of[k]})
    return roles, evidence
