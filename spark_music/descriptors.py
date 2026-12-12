"""Descriptor labels: what each bar sounds like, by rule (docs/descriptor-tokens.md).

Five descriptors per bar, each a level with a plain meaning:

    act  activity  0 held, 1 one per beat, 2 two per beat, 3 busy, 4 running
    voi  voices    0 silence, 1, 2, 3, 4 (four or five), 5 (six or more)
    reg  register  0 low, 1 low-middle, 2 middle, 3 high-middle, 4 high
    mot  motion    smooth, mixed, leaping (top line); None if under two moves
    ten  tension   none, some, high (onsets with a semitone, tritone or major 7th)

A "beat" is a quarter note, whatever the time signature. Notes held over from
the previous bar count for voices, register and tension, not for activity or
motion: a bar of held chords is ACT 0 with VOI 3.

    describe_piece(bars) -> [ {act, voi, reg, mot, ten} per bar ]

`bars` come from spark_music.labels.bars_from_tokens.
"""

from __future__ import annotations

import bisect

from .labels import GRID, Bar, Timeline

ACT_EDGES = [0.75, 1.5, 2.5, 4.0]          # onsets per quarter note
REG_EDGES = [55, 60, 64, 68]               # duration-weighted mean MIDI pitch
LEAP = 2                                   # a move larger than this (semitones) is a leap
MOT_SMOOTH, MOT_LEAPING = 0.3, 0.7         # share of leaps in the top line
TEN_SOME = 1 / 3                           # share of onsets with a clash
CLASH = {1, 6, 11}                         # pitch-class differences: semitone, tritone, major 7th

MOTIONS = ["smooth", "mixed", "leaping"]
TENSIONS = ["none", "some", "high"]
LEVELS = {"act": 5, "voi": 6, "reg": 5}


def level(x: float, edges: list[float]) -> int:
    return bisect.bisect_right(edges, x)


def voices_level(avg: float) -> int:
    n = round(avg)
    if avg <= 0:
        return 0
    if n <= 3:
        return max(n, 1)
    return 4 if n <= 5 else 5


def clash(pcs: set[int]) -> bool:
    return any((a - b) % 12 in CLASH for a in pcs for b in pcs if a != b)


def describe_bar(bar: Bar, tl: Timeline) -> dict:
    a, b = bar.start, bar.start + bar.length
    snd = tl.sounding(a, b)
    total = sum(ov for _, ov, _ in snd)
    onsets = sorted({on for on, _, _ in bar.notes if a <= on < b})
    beats = max(bar.length / GRID, 0.5)
    out = {"act": level(len(onsets) / beats, ACT_EDGES),
           "voi": voices_level(total / bar.length if bar.length else 0.0),
           "reg": None, "mot": None, "ten": None}
    if not total:
        return out
    out["reg"] = level(sum(p * ov for p, ov, _ in snd) / total, REG_EDGES)

    top = [max(p for on, p, _ in bar.notes if on == x) for x in onsets]
    moves = [abs(q - p) for p, q in zip(top, top[1:])]
    if len(moves) >= 2:
        share = sum(1 for m in moves if m > LEAP) / len(moves)
        out["mot"] = "smooth" if share < MOT_SMOOTH else "leaping" if share > MOT_LEAPING else "mixed"

    points = onsets or [a]
    clashes = sum(1 for x in points if clash({p % 12 for p, _, _ in tl.sounding(x, x + 1)}))
    share = clashes / len(points)
    out["ten"] = "none" if share == 0 else "some" if share <= TEN_SOME else "high"
    return out


def describe_piece(bars: list[Bar]) -> list[dict]:
    tl = Timeline(bars)
    return [describe_bar(b, tl) for b in bars]
