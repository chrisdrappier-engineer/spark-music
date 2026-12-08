"""Song forms sampled from measured statistics (data/form_stats.json).

A form is a walk through the measured section-to-section transitions, from
song start (^) to song end ($). Each section's length in bars is drawn from
the measured bar-length histogram for its label. Nothing here is copied from
a song: only pooled counts are used (see data/ATTRIBUTION.md).

Which corpus is sampled, and how strictly, depends on the stage. This is a
design reading of Lena & Peterson's Table 1, not something the data shows:

- Avant-garde (codification low, "highly experimental"): every corpus pooled,
  distributions flattened, so rare moves and odd lengths are common.
- Scene-based (codification medium): live recordings, jazz and the charts,
  close to the measured odds.
- Industry-based (codification high, "shaped by industry categories"):
  recent commercial songs and 1980s charts, sharpened toward the usual forms.
- Traditionalist (hyper codification, "idealized orthodoxy"): the oldest
  charts (1950s-60s), sharpened hardest: an earlier era's rules, kept strictly.

`form_temperature` sets the strictness: below 1 sharpens, above 1 flattens.
"""

from __future__ import annotations

import json
from collections import Counter
from functools import lru_cache
from pathlib import Path

import numpy as np

STATS_PATH = Path(__file__).resolve().parent.parent / "data" / "form_stats.json"

# (source, group) pools per stage.
STAGE_POOLS: dict[int, list[tuple[str, str]]] = {
    1: [("billboard", "all"), ("salami", "all"), ("harmonix", "all")],
    2: [("salami", "class:live"), ("salami", "class:jazz"), ("billboard", "all")],
    3: [("harmonix", "all"), ("billboard", "decade:1980s")],
    4: [("billboard", "decade:1950s"), ("billboard", "decade:1960s")],
}

# Measured label -> (compose role, material letter). Material letters share
# chords and melody wherever the label comes back.
LABEL_PLAN: dict[str, tuple[str, str]] = {
    "intro": ("intro", "A"),
    "verse": ("verse", "A"),
    "head": ("verse", "A"),
    "theme": ("verse", "A"),
    "other": ("verse", "A"),
    "prechorus": ("prechorus", "D"),
    "chorus": ("chorus", "B"),
    "postchorus": ("chorus", "B"),
    "bridge": ("bridge", "C"),
    "transition": ("transition", "C"),
    "solo": ("solo", "A"),
    "instrumental": ("solo", "B"),
    "breakdown": ("breakdown", "A"),
    "outro": ("outro", "B"),
}

DEFAULT_BARS = 8
MAX_SECTIONS = 14
MAX_TOTAL_BARS = 112


@lru_cache(maxsize=1)
def load_stats(path: str = str(STATS_PATH)) -> dict:
    with open(path) as fh:
        return json.load(fh)["sources"]


# SALAMI's "no_function" sections become "other": an annotation gap, not a
# section type, so it is drawn less often than measured.
OTHER_WEIGHT = 0.3


@lru_cache(maxsize=8)
def pooled(stage: int) -> tuple[dict, dict, tuple[int, int]]:
    """Summed transitions, bar histograms and the sections-per-song
    interquartile range (song-weighted) for a stage's pool."""
    stats = load_stats()
    trans: dict[str, Counter] = {}
    bars: dict[str, Counter] = {}
    q_lo = q_hi = weight = 0.0
    for src, grp in STAGE_POOLS[stage]:
        g = stats.get(src, {}).get(grp)
        if not g:
            continue
        q = g.get("sections_per_song") or [6, 8, 10]
        n = g.get("songs", 1)
        q_lo, q_hi, weight = q_lo + q[0] * n, q_hi + q[-1] * n, weight + n
        for a, nxt in g.get("transitions", {}).items():
            trans.setdefault(a, Counter()).update(nxt)
        for label, info in g.get("labels", {}).items():
            for k, v in (info.get("bars") or {}).items():
                bars.setdefault(label, Counter())[min(int(k), 32)] += v
    for nxt in trans.values():
        if "other" in nxt:
            nxt["other"] *= OTHER_WEIGHT
    w = weight or 1
    return trans, bars, (int(round(q_lo / w)), int(round(q_hi / w)))


def _draw(rng, counts: dict, temperature: float, exclude=(), boost=None):
    keys = [k for k in counts if k not in exclude and counts[k] > 0]
    if not keys:
        return None
    w = np.array([counts[k] for k in keys], float) ** (1.0 / temperature)
    if boost:
        w *= np.array([boost.get(k, 1.0) for k in keys])
    return keys[int(rng.choice(len(keys), p=w / w.sum()))]


def sample_form(rng, stage: int, temperature: float) -> list[tuple[str, str, str, int]]:
    """Return [(label, material, role, bars), ...] for one song."""
    trans, bars, (lo, hi) = pooled(stage)
    # Song length in sections comes from the measured interquartile range;
    # the walk can't end well before it and is pushed to end once past it.
    target = int(rng.integers(max(lo, 3), max(hi, lo, 3) + 1))
    # Lengths flatten more gently than the form itself: odd lengths, not absurd ones.
    bar_temp = 1 + (temperature - 1) * 0.4 if temperature > 1 else temperature
    plan: list[tuple[str, int]] = []
    state, total, too_long = "^", 0, False
    while True:
        if len(plan) >= MAX_SECTIONS or total >= MAX_TOTAL_BARS:
            too_long = True
            break
        exclude = {"$"} if len(plan) < target - 1 else set()
        if plan:
            exclude.add("intro")  # intros only open a song
        if len(plan) < target - 1:
            exclude.add("outro")  # an outro ends the song, so not too early
        if len(plan) >= 2 and plan[-1][0] == plan[-2][0]:
            exclude.add(plan[-1][0])  # no third identical section in a row
        boost = {"$": 25.0, "outro": 8.0} if len(plan) >= target else None
        nxt = _draw(rng, trans.get(state, {}), temperature, exclude, boost)
        if nxt is None or nxt == "$":
            break
        if nxt not in LABEL_PLAN:
            nxt = "other"
        n = _draw(rng, bars.get(nxt, {}), bar_temp) or DEFAULT_BARS
        plan.append((nxt, int(n)))
        total += int(n)
        state = nxt
        if nxt == "outro":
            break
    if too_long and plan and plan[-1][0] != "outro":
        n = _draw(rng, bars.get("outro", {}), temperature) or 4
        plan.append(("outro", min(int(n), 8)))

    # Number repeated labels: Verse 1, Verse 2...
    totals = Counter(label for label, _ in plan)
    seen: Counter = Counter()
    out = []
    for label, n in plan:
        seen[label] += 1
        role, mat = LABEL_PLAN[label]
        name = {"prechorus": "Pre-chorus", "postchorus": "Post-chorus", "other": "Part"}.get(
            label, label.capitalize())
        if totals[label] > 1:
            name += f" {seen[label]}"
        out.append((name, mat, role, n))
    return out
