"""Symbolic composition from first principles: Euclidean rhythms, a chord
Markov chain, and a melody random walk. No source material is used.

Output is a list of Note events in beats; timing feel (swing, drift) is
applied later, when beats become seconds.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .settings import SCALES, Settings

STEPS_PER_BAR = 16  # sixteenth notes in 4/4


@dataclass
class Note:
    part: str       # kick, snare, hat, bass, chords, lead
    start: float    # beats
    length: float   # beats
    pitch: float    # MIDI number, may be fractional (microtones); 0 for drums
    velocity: float  # 0..1


def euclid(pulses: int, steps: int, rotate: int = 0) -> list[int]:
    """Bjorklund-style even spread of `pulses` hits over `steps` slots."""
    pulses = max(0, min(pulses, steps))
    if pulses == 0:
        return [0] * steps
    pattern = [1 if (i * pulses) % steps < pulses else 0 for i in range(steps)]
    rotate %= steps
    return pattern[-rotate:] + pattern[:-rotate] if rotate else pattern


# Chord moves by scale degree (0-based). Weights favour common functional moves.
CHORD_MOVES: dict[int, dict[int, float]] = {
    0: {3: 3, 4: 3, 5: 2, 1: 1, 0: 0.5},
    1: {4: 4, 3: 1, 0: 1},
    2: {5: 3, 3: 2},
    3: {4: 3, 0: 3, 1: 1},
    4: {0: 5, 5: 2, 3: 1},
    5: {3: 3, 1: 2, 4: 2},
    6: {0: 4, 2: 1},
}


def scale_pitch(s: Settings, degree: int, octave: int = 0) -> float:
    scale = SCALES[s.scale]
    n = len(scale)
    o, d = divmod(degree, n)
    return s.root_midi() + 12 * (o + octave) + scale[d]


def compose(s: Settings) -> list[Note]:
    rng = np.random.default_rng(s.seed)
    notes: list[Note] = []
    n_deg = len(SCALES[s.scale])

    # --- chord progression, one chord per bar ---
    chord = 0
    progression = []
    for bar in range(s.bars):
        if bar == 0:
            chord = 0
        elif bar == s.bars - 1:
            chord = 4 % n_deg if s.bars > 2 else 0
        else:
            moves = {k % n_deg: w for k, w in CHORD_MOVES.get(chord, {0: 1}).items()}
            keys = list(moves)
            w = np.array([moves[k] for k in keys], float)
            chord = int(rng.choice(keys, p=w / w.sum()))
        progression.append(chord)

    # --- drums: Euclidean, more pulses and more rotation with syncopation ---
    kick_pulses = 3 + int(round(s.density * 2 + s.syncopation * 2))
    kick_rot = int(round(s.syncopation * 3))
    hat_pulses = 5 + int(round(s.density * 9))
    kick = euclid(kick_pulses, STEPS_PER_BAR, kick_rot)
    kick[0] = 1  # the one stays anchored
    hat = euclid(hat_pulses, STEPS_PER_BAR, 1 if s.syncopation > 0.5 else 0)
    snare = [0] * STEPS_PER_BAR
    snare[4] = snare[12] = 1

    for bar in range(s.bars):
        base = bar * 4.0
        for step in range(STEPS_PER_BAR):
            t = base + step / 4
            if kick[step]:
                notes.append(Note("kick", t, 0.25, 0, 0.95 if step == 0 else 0.8))
            if snare[step]:
                notes.append(Note("snare", t, 0.25, 0, 0.85))
            elif s.syncopation > 0.4 and step % 4 == 3 and rng.random() < s.syncopation * 0.25:
                notes.append(Note("snare", t, 0.25, 0, 0.35))  # ghost note
            if hat[step]:
                accent = 0.6 if step % 2 == 0 else 0.4
                notes.append(Note("hat", t, 0.125, 0, accent * (0.8 + 0.4 * rng.random())))

    # --- bass: chord root, rhythm borrowed from the kick, octave hops ---
    for bar, deg in enumerate(progression):
        base = bar * 4.0
        hits = [i for i, k in enumerate(kick) if k]
        for j, step in enumerate(hits):
            nxt = hits[j + 1] if j + 1 < len(hits) else STEPS_PER_BAR
            length = (nxt - step) / 4 * 0.9
            octave = 1 if (rng.random() < s.syncopation * 0.3 and j > 0) else 0
            notes.append(Note("bass", base + step / 4, length, scale_pitch(s, deg, octave), 0.85))

    # --- chords: stacked thirds within the scale, held per bar ---
    for bar, deg in enumerate(progression):
        for k in (0, 2, 4):
            p = scale_pitch(s, deg + k, 1)
            notes.append(Note("chords", bar * 4.0, 3.9, p, 0.5))

    # --- lead: a random walk on scale degrees, pulled toward chord tones ---
    pos = 2 * n_deg  # start an octave above the chords
    t = 0.0
    total = s.bars * 4.0
    durations = np.array([0.25, 0.5, 0.75, 1.0, 1.5, 2.0])
    # Denser pieces favour short notes.
    dur_w = np.array([1 + 3 * s.density, 2 + 2 * s.density, s.syncopation * 2 + 0.2,
                      2.0, 1.0 - 0.5 * s.density, 1.5 - s.density])
    dur_w = np.clip(dur_w, 0.05, None)
    while t < total:
        bar = int(t // 4)
        chord_tones = {(progression[bar] + k) % n_deg for k in (0, 2, 4)}
        if rng.random() < 0.15 + 0.25 * (1 - s.density):
            t += float(rng.choice([0.25, 0.5]))  # rest
            continue
        step = int(rng.choice([-2, -1, 0, 1, 2, 3, -3],
                              p=_walk_probs(s.melody_wander)))
        pos = int(np.clip(pos + step, n_deg, 3 * n_deg))
        on_beat = abs(t - round(t)) < 1e-6
        if on_beat and pos % n_deg not in chord_tones and rng.random() > s.melody_wander:
            pos += 1 if (pos + 1) % n_deg in chord_tones else -1
        length = float(rng.choice(durations, p=dur_w / dur_w.sum()))
        length = min(length, total - t)
        notes.append(Note("lead", t, length * 0.95, scale_pitch(s, pos, 0), 0.7))
        t += length

    return notes


def _walk_probs(wander: float) -> list[float]:
    # steps: -2 -1 0 +1 +2 +3 -3; more wander = bigger leaps
    small = 1 - wander
    p = np.array([0.6 * wander + 0.1, small + 0.3, 0.15, small + 0.3,
                  0.6 * wander + 0.1, 0.3 * wander, 0.3 * wander])
    return list(p / p.sum())
