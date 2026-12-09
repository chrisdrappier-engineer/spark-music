"""Objective checks on generated pieces (we can't listen overnight).

  bar_grams    transposition-invariant n-grams of whole bars, used to catch
               memorisation: a generated piece that shares any 8-bar n-gram
               with a training piece is not published
  melody_grams the same for the top line alone (a copied tune with new
               accompaniment)
  stats        pitch-class entropy, scale consistency (share of notes in the
               best-fitting major / harmonic-minor scale), self-repetition
               (share of bars that repeat an earlier bar), empty bars,
               notes per bar, chord share, range
"""

from __future__ import annotations

import math
from collections import Counter

import numpy as np

MAJOR = [0, 2, 4, 5, 7, 9, 11]
HARM_MINOR = [0, 2, 3, 5, 7, 8, 11]
MEL_MINOR_EXTRA = [9, 10]


def bars_from_tokens(toks, v) -> list[list[tuple[int, int]]]:
    """[(pos, pitch), ...] per bar from body tokens (dynamics/state ignored)."""
    bars: list[list[tuple[int, int]]] = []
    pos = 0
    for t in toks:
        s = v.itos[int(t)]
        if s == "BAR":
            bars.append([])
            pos = 0
        elif s.startswith("POS_"):
            pos = int(s[4:])
        elif s.startswith("PITCH_") and bars:
            bars[-1].append((pos, int(s[6:])))
    return bars


def _bar_sigs(bars):
    sigs, lows = [], []
    for b in bars:
        if not b:
            sigs.append(0)
            lows.append(None)
            continue
        low = min(p for _, p in b)
        sigs.append(hash(tuple(sorted((pos, p - low) for pos, p in b))))
        lows.append(low)
    return sigs, lows


def bar_grams(bars, n: int) -> set[int]:
    """Hashes of every n consecutive bars, invariant to transposition. Windows
    with fewer than n/2 non-empty bars or fewer than 3 distinct bars (vamps,
    repeated chords) are skipped: they say nothing about copying."""
    sigs, lows = _bar_sigs(bars)
    out = set()
    for i in range(len(bars) - n + 1):
        w = sigs[i: i + n]
        if sum(1 for s in w if s) < n / 2 or len(set(w)) < 3:
            continue
        ls = [x for x in lows[i: i + n] if x is not None]
        deltas = tuple((x - ls[0]) if x is not None else None for x in lows[i: i + n])
        out.add(hash((tuple(w), deltas)))
    return out


def melody_grams(bars, n: int = 8) -> set[int]:
    """Hashes of every n bars of the top line (highest note at each onset),
    invariant to transposition: catches a copied tune under new accompaniment."""
    tl = []
    for b in bars:
        tops: dict[int, int] = {}
        for pos, p in b:
            tops[pos] = max(tops.get(pos, 0), p)
        tl.append(sorted(tops.items()))
    out = set()
    for i in range(len(tl) - n + 1):
        w = tl[i: i + n]
        notes = [p for b in w for _, p in b]
        if len(notes) < 2 * n or len({tuple(b) for b in w}) < 3:
            continue
        ref = notes[0]
        out.add(hash(tuple(tuple((pos, p - ref) for pos, p in b) for b in w)))
    return out


def scale_consistency(pcs: Counter) -> tuple[float, str]:
    total = sum(pcs.values()) or 1
    best, name = 0.0, ""
    names = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
    for tonic in range(12):
        for scale, mode in ((MAJOR, "major"), (HARM_MINOR + MEL_MINOR_EXTRA, "minor")):
            inside = sum(pcs[(tonic + s) % 12] for s in scale)
            if mode == "minor":
                inside -= 0.5 * sum(pcs[(tonic + s) % 12] for s in MEL_MINOR_EXTRA)  # half credit
            if inside / total > best:
                best, name = inside / total, f"{names[tonic]} {mode}"
    return best, name


def mode_of(bars, key: int) -> str:
    """'major' or 'minor' for a written key signature (KEY token 0-23).

    PDMX MusicXML rarely states the mode, so a KEY token mostly encodes the
    signature. Call it minor when the piece's last (or first) bass note is the
    relative minor's tonic and that minor's leading tone shows up."""
    major_tonic = key % 12 if key < 12 else (key - 9) % 12
    minor_tonic = (major_tonic + 9) % 12
    notes = [p for b in bars for _, p in b]
    if not notes:
        return "major"
    lead = sum(1 for p in notes if p % 12 == (minor_tonic + 11) % 12) / len(notes)
    filled = [b for b in bars if b]

    def bass(b):
        return min(p for _, p in b) % 12
    ends = [bass(filled[-1]), bass(filled[0])]
    score = (ends[0] == minor_tonic) * 2 + (ends[1] == minor_tonic) - (ends[0] == major_tonic) * 2 \
        - (ends[1] == major_tonic) + (lead > 0.02) * 2
    return "minor" if score >= 3 else "major"


def stats(bars) -> dict:
    notes = [p for b in bars for _, p in b]
    if not notes:
        return {"notes": 0}
    pcs = Counter(p % 12 for p in notes)
    probs = np.array(list(pcs.values()), dtype=float) / len(notes)
    entropy = float(-(probs * np.log2(probs)).sum())
    sc, key = scale_consistency(pcs)
    sigs, _ = _bar_sigs(bars)
    seen, rep = set(), 0
    for s in sigs:
        if s and s in seen:
            rep += 1
        seen.add(s)
    nonempty = sum(1 for s in sigs if s)
    onsets = Counter((i, pos) for i, b in enumerate(bars) for pos, _ in b)
    return {
        "bars": len(bars),
        "notes": len(notes),
        "notes_per_bar": round(len(notes) / max(1, len(bars)), 2),
        "pc_entropy": round(entropy, 3),
        "scale_consistency": round(sc, 3),
        "best_key": key,
        "repetition": round(rep / max(1, nonempty), 3),
        "empty_bars": round(1 - nonempty / max(1, len(bars)), 3),
        "chord_share": round(sum(1 for c in onsets.values() if c >= 2) / max(1, len(onsets)), 3),
        "range": max(notes) - min(notes),
    }


def distance(s: dict, ref: dict) -> float:
    """How far a piece's stats sit from the training set's (mean, std) per stat."""
    d = 0.0
    for k, (mu, sd) in ref.items():
        if k in s and sd > 0:
            d += ((s[k] - mu) / sd) ** 2
    return math.sqrt(d)


def label_modes(body, v) -> tuple[list[int], int]:
    """Rewrite major KEY tokens as the relative minor where the music is minor.

    MusicXML key signatures rarely state the mode, so most KEY tokens only
    name the signature. Each stretch under one KEY token gets mode_of(); the
    token becomes the relative minor's (KEY_12-23) when it says minor. Returns
    the new body and how many tokens changed."""
    body = [int(t) for t in body]
    keys = [i for i, t in enumerate(body) if v.key0 <= t < v.key0 + 24]
    changed = 0
    for a, b in zip(keys, keys[1:] + [len(body)]):
        k = body[a] - v.key0
        if k >= 12:
            continue  # the score already says minor
        start = max((i for i in range(a, -1, -1) if v.itos[body[i]] == "BAR"), default=a)
        if mode_of(bars_from_tokens(body[start:b], v), k) == "minor":
            body[a] = v.key0 + 12 + (k + 9) % 12
            changed += 1
    return body, changed


def texture_features(body, v) -> list[float]:
    """What separates hymn/chorale block-chord writing from keyboard figuration:
    onsets per bar, notes per onset, share of 3- and 4-note onsets, share of
    long (>= quarter) and short (< eighth) notes, notes per bar, log length."""
    ons: dict[tuple[int, int], int] = {}
    durs: list[int] = []
    bar, pos = -1, 0
    for t in body:
        s = v.itos[int(t)]
        if s == "BAR":
            bar += 1
        elif s.startswith("POS_"):
            pos = int(s[4:])
        elif s.startswith("PITCH_"):
            ons[(bar, pos)] = ons.get((bar, pos), 0) + 1
        elif s.startswith("DUR_"):
            durs.append(int(s[4:]))
    nb = max(1, bar + 1)
    c = np.array(list(ons.values()) or [0])
    d = np.array(durs or [0])
    return [len(ons) / nb, float(c.mean()), float((c >= 3).mean()), float((c >= 4).mean()),
            float((d >= 12).mean()), float((d < 6).mean()), len(durs) / nb, math.log(nb)]


class LogReg:
    """A tiny standardised logistic regression (numpy, deterministic)."""

    def fit(self, X, y, steps: int = 3000, lr: float = 0.1, l2: float = 1e-3):
        X = np.asarray(X, dtype=float)
        self.mu, self.sd = X.mean(0), X.std(0) + 1e-9
        Z = np.c_[(X - self.mu) / self.sd, np.ones(len(X))]
        y = np.asarray(y, dtype=float)
        w = np.zeros(Z.shape[1])
        for _ in range(steps):
            p = 1 / (1 + np.exp(-Z @ w))
            w -= lr * (Z.T @ (p - y) / len(y) + l2 * w)
        self.w = w
        return self

    def prob(self, X):
        X = np.asarray(X, dtype=float)
        return 1 / (1 + np.exp(-np.c_[(X - self.mu) / self.sd, np.ones(len(X))] @ self.w))
