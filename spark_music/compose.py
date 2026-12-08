"""Symbolic composition from first principles: Euclidean rhythms, a chord
Markov chain, melodic random walks, and a song-structure layer on top.

Structure: a form is a list of sections, either sampled from measured
statistics (form "sampled", see forms.py) or one of the templates in FORMS. Each section names its
material (A, B, C…: chord phrase + melodic motif, generated once and reused)
and its role (verse, chorus, bridge…: energy, drum feel, which parts play).
When material comes back, its motif returns varied by (1 - repetition).
Fills and turnaround chords mark section changes; the song ends on the tonic.

Output is Note events in beats plus Section markers; timing feel (swing,
drift) is applied later, when beats become seconds.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from .forms import sample_form
from .settings import SCALES, Settings

STEPS_PER_BAR = 16  # sixteenth notes in 4/4
BEATS_PER_BAR = 4


@dataclass
class Note:
    part: str        # kick, snare, hat, bass, chords, lead
    start: float     # beats
    length: float    # beats
    pitch: float     # MIDI number, may be fractional (microtones); 0 for drums
    velocity: float  # 0..1


@dataclass
class Section:
    label: str
    material: str
    role: str
    start_bar: int
    bars: int


# ------------------------------------------------------------------ forms

FORMS: dict[str, list[tuple[str, str, str]]] = {
    "loop": [("Loop", "A", "loop")],
    "aaba": [("Intro", "A", "intro"), ("A1", "A", "verse"), ("A2", "A", "verse"),
             ("B", "B", "bridge"), ("A3", "A", "verse"), ("Outro", "A", "outro")],
    "pop": [("Intro", "A", "intro"), ("Verse 1", "A", "verse"), ("Chorus 1", "B", "chorus"),
            ("Verse 2", "A", "verse"), ("Chorus 2", "B", "chorus"), ("Bridge", "C", "bridge"),
            ("Chorus 3", "B", "chorus"), ("Outro", "B", "outro")],
    "jam": [("Intro", "A", "intro"), ("Head", "A", "verse"), ("Head", "B", "chorus"),
            ("Solo 1", "A", "solo"), ("Solo 2", "B", "solo"), ("Breakdown", "A", "breakdown"),
            ("Head", "A", "chorus"), ("Outro", "A", "outro")],
    "blues": [("Intro", "A", "intro"), ("Chorus 1", "A", "verse"), ("Chorus 2", "A", "chorus"),
              ("Solo", "A", "solo"), ("Chorus 3", "A", "chorus"), ("Outro", "A", "outro")],
    "through": [("Part 1", "A", "verse"), ("Part 2", "B", "chorus"), ("Part 3", "C", "bridge"),
                ("Part 4", "D", "solo"), ("Part 5", "E", "breakdown"), ("Part 6", "F", "verse")],
}

# How much is going on in each role, 0..1. `arc` scales how far below 1 it goes.
ROLE_ENERGY = {"loop": 1.0, "intro": 0.3, "verse": 0.65, "prechorus": 0.8, "chorus": 1.0,
               "bridge": 0.45, "transition": 0.5, "solo": 0.85, "breakdown": 0.35, "outro": 0.4}
# A part plays in a section when the section's energy reaches its threshold.
PART_THRESHOLD = {"chords": 0.0, "hat": 0.25, "lead": 0.4, "bass": 0.45, "kick": 0.5, "snare": 0.6}

BLUES_12 = [0, 0, 0, 0, 3, 3, 0, 0, 4, 3, 0, 4]

# Chords need a 7-note scale; gapped melody scales borrow the closest one.
HARMONY_SCALE = {"blues": "mixolydian", "pentatonic": "major", "minor_pentatonic": "dorian"}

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


def euclid(pulses: int, steps: int, rotate: int = 0) -> list[int]:
    """Bjorklund-style even spread of `pulses` hits over `steps` slots."""
    pulses = max(0, min(pulses, steps))
    if pulses == 0:
        return [0] * steps
    pattern = [1 if (i * pulses) % steps < pulses else 0 for i in range(steps)]
    rotate %= steps
    return pattern[-rotate:] + pattern[:-rotate] if rotate else pattern


# ------------------------------------------------------------------ pitch helpers

def _pitch(root: int, scale: list[float], degree: int, octave: int = 0) -> float:
    o, d = divmod(degree, len(scale))
    return root + 12 * (o + octave) + scale[d]


def scale_pitch(s: Settings, degree: int, octave: int = 0) -> float:
    """Melody pitch for a degree of the melody scale."""
    return _pitch(s.root_midi(), SCALES[s.scale], degree, octave)


def harmony_scale(s: Settings) -> list[float]:
    return SCALES[HARMONY_SCALE.get(s.scale, s.scale)]


def chord_pitch(s: Settings, degree: int, octave: int = 0) -> float:
    return _pitch(s.root_midi(), harmony_scale(s), degree, octave)


def chord_pcs(s: Settings, chord: int) -> set[int]:
    return {int(round(chord_pitch(s, chord + k))) % 12 for k in (0, 2, 4)}


def is_chord_tone(s: Settings, pos: int, chord: int) -> bool:
    return int(round(scale_pitch(s, pos))) % 12 in chord_pcs(s, chord)


def nearest_chord_tone(s: Settings, pos: int, chord: int) -> int:
    for d in (0, -1, 1, -2, 2, -3, 3):
        if is_chord_tone(s, pos + d, chord):
            return pos + d
    return pos


# ------------------------------------------------------------------ building blocks

def markov_chords(rng, n: int, start: int = 0) -> list[int]:
    prog = [start]
    for _ in range(n - 1):
        moves = CHORD_MOVES[prog[-1] % 7]
        keys = list(moves)
        w = np.array([moves[k] for k in keys], float)
        prog.append(int(rng.choice(keys, p=w / w.sum())))
    return prog


def _walk_probs(wander: float) -> list[float]:
    # steps: -2 -1 0 +1 +2 +3 -3; more wander = bigger leaps
    small = 1 - wander
    p = np.array([0.6 * wander + 0.1, small + 0.3, 0.15, small + 0.3,
                  0.6 * wander + 0.1, 0.3 * wander, 0.3 * wander])
    return list(p / p.sum())


Event = tuple[float, float, int]  # (offset beats, length beats, melody-scale position)


def walk(rng, s: Settings, beats: float, pos: int, chord_at, wander: float,
         density: float) -> tuple[list[Event], int]:
    """Random-walk melody over `beats`, pulled toward chord tones on the beat.
    chord_at(offset) gives the chord degree under a relative offset."""
    n = len(SCALES[s.scale])
    events: list[Event] = []
    durations = np.array([0.25, 0.5, 0.75, 1.0, 1.5, 2.0])
    dur_w = np.clip(np.array([1 + 3 * density, 2 + 2 * density, s.syncopation * 2 + 0.2,
                              2.0, 1.0 - 0.5 * density, 1.5 - density]), 0.05, None)
    t = 0.0
    while t < beats - 1e-9:
        if rng.random() < 0.15 + 0.25 * (1 - density):
            t += float(rng.choice([0.25, 0.5]))  # rest
            continue
        step = int(rng.choice([-2, -1, 0, 1, 2, 3, -3], p=_walk_probs(wander)))
        pos = int(np.clip(pos + step, n, 3 * n))
        on_beat = abs(t - round(t)) < 1e-6
        if on_beat and rng.random() > wander:
            pos = int(np.clip(nearest_chord_tone(s, pos, chord_at(t)), n, 3 * n))
        length = min(float(rng.choice(durations, p=dur_w / dur_w.sum())), beats - t)
        events.append((t, length, pos))
        t += length
    return events, pos


def vary(rng, s: Settings, motif: list[Event], amount: float, chord_at) -> list[Event]:
    """Return a recognisable variant of `motif`: maybe shifted, maybe with a
    note split or merged, maybe with a new ending. amount 0 = exact copy."""
    if amount <= 0 or not motif:
        return list(motif)
    n = len(SCALES[s.scale])
    m = list(motif)
    span = max(t + l for t, l, _ in m)
    if rng.random() < amount * 0.6:
        d = int(rng.choice([-2, -1, 1, 2]))
        m = [(t, l, p + d) for t, l, p in m]
    if rng.random() < amount * 0.6 and len(m) > 1:
        i = int(rng.integers(len(m)))
        t, l, p = m[i]
        if l >= 0.5:
            m[i:i + 1] = [(t, l / 2, p), (t + l / 2, l / 2, p + int(rng.choice([-1, 1])))]
        elif i + 1 < len(m) and abs(m[i + 1][0] - (t + l)) < 1e-6:
            m[i:i + 2] = [(t, l + m[i + 1][1], p)]
    if rng.random() < amount:
        cut = span - (2.0 if span >= 4 else 1.0)
        kept = [e for e in m if e[0] < cut - 1e-9]
        pos = kept[-1][2] if kept else m[0][2]
        tail, _ = walk(rng, s, span - cut, pos, lambda o: chord_at(cut + o),
                       s.melody_wander, s.density)
        m = kept + [(cut + t, l, p) for t, l, p in tail]
    return [(t, l, int(np.clip(p, n, 3 * n))) for t, l, p in m]


def resolve_end(s: Settings, events: list[Event], chord: int, to_root: bool = False) -> list[Event]:
    """Land the last note on a chord tone (or the tonic, for the final phrase)."""
    if not events:
        return events
    t, l, p = events[-1]
    if to_root:
        n = len(SCALES[s.scale])
        p = int(round(p / n)) * n
    else:
        p = nearest_chord_tone(s, p, chord)
    return events[:-1] + [(t, l, p)]


# ------------------------------------------------------------------ materials

@dataclass
class Material:
    progression: list[int]
    motif: list[Event] = field(default_factory=list)
    phrase: list[Event] | None = None
    uses: int = 0


def _make_material(rng, s: Settings, letter: str, starts_used: set[int]) -> Material:
    if s.form == "blues":
        prog = list(BLUES_12)
    else:
        options = {"A": [0], "B": [3, 5], "C": [1, 5, 3]}.get(letter, [0, 1, 3, 4, 5])
        options = [o for o in options if o not in starts_used] or [0, 3, 5]
        start = int(rng.choice(options))
        prog = markov_chords(rng, 4, start)
        if letter == "A":
            prog[-1] = 4  # turnaround back to the top
    starts_used.add(prog[0])
    n = len(SCALES[s.scale])
    first = nearest_chord_tone(s, 2 * n, prog[0])
    motif, _ = walk(rng, s, 8.0, first, lambda o: prog[min(int(o // 4), len(prog) - 1)],
                    s.melody_wander, s.density)
    return Material(prog, motif)


def _section_bars(rng, s: Settings, role: str) -> int:
    if s.form == "loop":
        return s.bars
    if s.form == "blues":
        return 4 if role == "intro" else 12
    if s.form == "through":
        return int(np.clip(round(s.section_bars * rng.uniform(0.6, 1.4)), 3, 16))
    if role in ("intro", "outro"):
        return max(2, s.section_bars // 2)
    return s.section_bars


# ------------------------------------------------------------------ compose

def compose(s: Settings) -> list[Note]:
    return compose_song(s)[0]


def compose_song(s: Settings) -> tuple[list[Note], list[Section]]:
    rng = np.random.default_rng(s.seed)

    # --- layout ---
    sections: list[Section] = []
    bar = 0
    if s.form == "sampled":
        layout = sample_form(np.random.default_rng([s.seed, 7]), s.stage, s.form_temperature)
    else:
        layout = [(label, mat, role, _section_bars(rng, s, role)) for label, mat, role in FORMS[s.form]]
    for label, mat, role, n in layout:
        sections.append(Section(label, mat, role, bar, n))
        bar += n

    # --- materials ---
    materials: dict[str, Material] = {}
    starts: set[int] = set()
    for sec in sections:
        if sec.material not in materials:
            materials[sec.material] = _make_material(rng, s, sec.material, starts)

    # --- chord for every bar ---
    chords: list[int] = []
    for i, sec in enumerate(sections):
        mat = materials[sec.material]
        if sec.role == "loop":
            prog = markov_chords(rng, sec.bars, 0)
            if sec.bars > 2:
                prog[-1] = 4
        elif s.form == "blues" and sec.role == "intro":
            prog = BLUES_12[8:]
        else:
            prog = mat.progression
        sec_chords = [prog[b % len(prog)] for b in range(sec.bars)]
        if i == len(sections) - 1 and sec.role != "loop":
            sec_chords[-1] = 0
        elif i + 1 < len(sections):
            nxt = sections[i + 1]
            nxt_first = (BLUES_12 if s.form == "blues" else materials[nxt.material].progression)[0]
            if nxt_first == 0 and sec_chords[-1] != 4:
                sec_chords[-1] = 4
        chords.extend(sec_chords)

    def chord_at(beat: float) -> int:
        return chords[min(int(beat // BEATS_PER_BAR), len(chords) - 1)]

    notes: list[Note] = []
    for i, sec in enumerate(sections):
        is_last = i == len(sections) - 1
        nxt = sections[i + 1] if not is_last else None
        energy = 1 - s.arc * (1 - ROLE_ENERGY[sec.role])
        active = {p for p, th in PART_THRESHOLD.items() if energy >= th}
        vel = 0.75 + 0.25 * energy
        mat = materials[sec.material]
        notes += _drums(rng, s, sec, energy, active, vel,
                        fill=nxt is not None and nxt.label != sec.label,
                        ending=is_last and sec.role != "loop")
        notes += _bass_and_chords(rng, s, sec, chords, active, vel,
                                  ending=is_last and sec.role != "loop")
        if "lead" in active:
            notes += _lead(rng, s, sec, mat, chord_at, vel, final=is_last and sec.role != "loop")
        mat.uses += 1
    return notes, sections


# ------------------------------------------------------------------ parts

def _drum_patterns(s: Settings, role: str):
    kick_pulses = 3 + int(round(s.density * 2 + s.syncopation * 2))
    hat_pulses = 5 + int(round(s.density * 9))
    snare = [0] * STEPS_PER_BAR
    snare[4] = snare[12] = 1
    if role == "chorus":
        kick_pulses += 1
        hat_pulses += 3
    if role == "bridge":
        kick_pulses -= 1
        snare = [0] * STEPS_PER_BAR
        snare[8] = 1  # half-time
    kick = euclid(kick_pulses, STEPS_PER_BAR, int(round(s.syncopation * 3)))
    kick[0] = 1
    hat = euclid(min(hat_pulses, 16), STEPS_PER_BAR, 1 if s.syncopation > 0.5 else 0)
    return kick, snare, hat


def _drums(rng, s, sec: Section, energy, active, vel, fill: bool, ending: bool) -> list[Note]:
    kick, snare, hat = _drum_patterns(s, sec.role)
    ghosts = s.syncopation * (0.4 if sec.role == "solo" else 0.25)
    out: list[Note] = []
    for b in range(sec.bars):
        base = (sec.start_bar + b) * BEATS_PER_BAR
        last_bar = b == sec.bars - 1
        if last_bar and ending:
            out.append(Note("kick", base, 0.25, 0, 0.95))
            if "snare" in active:
                out.append(Note("snare", base, 0.25, 0, 0.7))
            continue
        fill_from = STEPS_PER_BAR
        if last_bar and fill:
            fill_from = 8 if energy > 0.8 and rng.random() < 0.5 else 12
            n = STEPS_PER_BAR - fill_from
            for k, step in enumerate(range(fill_from, STEPS_PER_BAR)):
                out.append(Note("snare", base + step / 4, 0.25, 0, 0.35 + 0.55 * k / max(n - 1, 1)))
        for step in range(fill_from):
            t = base + step / 4
            if kick[step] and "kick" in active:
                out.append(Note("kick", t, 0.25, 0, (0.95 if step == 0 else 0.8) * vel))
            if "snare" in active:
                if snare[step]:
                    out.append(Note("snare", t, 0.25, 0, 0.85 * vel))
                elif s.syncopation > 0.4 and step % 4 == 3 and rng.random() < ghosts:
                    out.append(Note("snare", t, 0.25, 0, 0.35 * vel))
            if hat[step] and "hat" in active:
                accent = 0.6 if step % 2 == 0 else 0.4
                out.append(Note("hat", t, 0.125, 0, accent * (0.8 + 0.4 * rng.random()) * vel))
    return out


def _bass_and_chords(rng, s, sec: Section, chords, active, vel, ending: bool) -> list[Note]:
    kick, _, _ = _drum_patterns(s, sec.role)
    hits = [i for i, k in enumerate(kick) if k]
    restrike = sec.role == "chorus" and s.density > 0.5
    out: list[Note] = []
    for b in range(sec.bars):
        bar = sec.start_bar + b
        base = bar * BEATS_PER_BAR
        deg = chords[bar]
        final = ending and b == sec.bars - 1
        if "bass" in active:
            if final:
                out.append(Note("bass", base, 4.0, chord_pitch(s, 0), 0.9 * vel))
            else:
                for j, step in enumerate(hits):
                    nxt = hits[j + 1] if j + 1 < len(hits) else STEPS_PER_BAR
                    octave = 1 if (rng.random() < s.syncopation * 0.3 and j > 0) else 0
                    out.append(Note("bass", base + step / 4, (nxt - step) / 4 * 0.9,
                                    chord_pitch(s, deg, octave), 0.85 * vel))
        if "chords" in active:
            spans = [(0.0, 4.0 if final else 3.9)] if (final or not restrike) else [(0.0, 1.9), (2.0, 1.9)]
            for start, length in spans:
                for k in (0, 2, 4):
                    out.append(Note("chords", base + start, length,
                                    chord_pitch(s, deg + k, 1), 0.5 * vel))
    return out


def _build_phrase(rng, s: Settings, mat: Material, chord_at) -> list[Event]:
    """A 4-bar phrase from the material's motif: call and answer (2+2 bars),
    or a hook (1 bar, repeated, varied, answered) when repetition is high."""
    if s.repetition >= 0.7:
        m = [(t, min(l, 4 - t), p) for t, l, p in mat.motif if t < 4]
        slots = [m, m, vary(rng, s, m, 0.5, chord_at), vary(rng, s, m, 0.6, chord_at)]
        slot_len = 4.0
    else:
        m = mat.motif
        slots = [m, vary(rng, s, m, max(0.6, 1 - s.repetition), chord_at)]
        slot_len = 8.0
    return [(k * slot_len + t, l, p) for k, slot in enumerate(slots) for t, l, p in slot]


def _lead(rng, s, sec: Section, mat: Material, chord_at, vel, final: bool) -> list[Note]:
    n = len(SCALES[s.scale])
    start = sec.start_bar * BEATS_PER_BAR
    total = sec.bars * BEATS_PER_BAR
    events: list[Event] = []

    if sec.role in ("loop", "solo"):
        wander = s.melody_wander if sec.role == "loop" else max(s.melody_wander, 0.8)
        density = s.density if sec.role == "loop" else min(1.0, s.density + 0.2)
        first = nearest_chord_tone(s, 2 * n, chord_at(start))
        events, _ = walk(rng, s, total, first, lambda o: chord_at(start + o), wander, density)
    else:
        loose = 1 - s.repetition
        if mat.phrase is None:
            mat.phrase = _build_phrase(rng, s, mat, lambda o: chord_at(start + o))
        phrase_bars = 4
        for ph_start in range(0, sec.bars, phrase_bars):
            ph_bars = min(phrase_bars, sec.bars - ph_start)
            off = ph_start * BEATS_PER_BAR
            at = lambda o, off=off: chord_at(start + off + o)  # noqa: E731
            # The phrase is the material's identity: it comes back as-is at
            # repetition 1 and drifts further from itself as repetition drops.
            first_ever = mat.uses == 0 and ph_start == 0
            phrase = vary(rng, s, mat.phrase, 0.0 if first_ever else loose * 0.5, at)
            phrase = [(t, min(l, ph_bars * BEATS_PER_BAR - t), p) for t, l, p in phrase
                      if t < ph_bars * BEATS_PER_BAR]
            last_phrase = ph_start + phrase_bars >= sec.bars
            phrase = resolve_end(s, phrase, at(ph_bars * BEATS_PER_BAR - 0.01),
                                 to_root=final and last_phrase)
            events += [(off + t, l, p) for t, l, p in phrase]
        if sec.role == "breakdown":
            events = events[::2]

    if final:
        # Hold the tonic through the last bar.
        events = [e for e in events if e[0] < total - BEATS_PER_BAR]
        events.append((total - BEATS_PER_BAR, 4.0, 2 * n))

    return [Note("lead", start + t, l * 0.95, scale_pitch(s, p), 0.7 * vel) for t, l, p in events]
