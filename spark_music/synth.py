"""Turn Note events into audio with plain DSP: oscillators, FM, filtered
noise, envelopes. Timing feel (swing, tempo drift) and microtonal drift are
applied here.
"""

from __future__ import annotations

import numpy as np
from scipy.signal import butter, sosfilt

from .compose import Note
from .settings import Settings

SR = 44100
PARTS = ["kick", "snare", "hat", "bass", "chords", "lead"]
LEVELS = {"kick": 0.7, "snare": 0.55, "hat": 0.3, "bass": 0.45, "chords": 0.4, "lead": 0.4}
PANS = {"kick": 0.0, "snare": 0.05, "hat": 0.35, "bass": 0.0, "chords": -0.2, "lead": 0.15}


# ---------------------------------------------------------------- timing

class TimeMap:
    """Beats -> seconds, with swing on off-beat eighths and a tempo random walk."""

    def __init__(self, s: Settings, total_beats: float, rng: np.random.Generator):
        n = int(np.ceil(total_beats)) + 2
        walk = np.cumsum(rng.normal(0, 1, n)) * 0.012 * s.tempo_drift
        walk -= walk.mean()
        bpm = s.tempo_bpm * np.exp(np.clip(walk, -0.25, 0.25))
        self.beat_starts = np.concatenate([[0.0], np.cumsum(60.0 / bpm)])
        self.swing = s.swing

    def __call__(self, beat: float) -> float:
        whole = int(beat)
        frac = beat - whole
        # Piecewise-linear warp: the off-beat eighth moves later (towards a triplet).
        mid = 0.5 + self.swing / 6
        frac = frac / 0.5 * mid if frac < 0.5 else mid + (frac - 0.5) / 0.5 * (1 - mid)
        a, b = self.beat_starts[whole], self.beat_starts[whole + 1]
        return float(a + frac * (b - a))


# ---------------------------------------------------------------- helpers

def mtof(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def env_adsr(n: int, a: float, d: float, sus: float, r: float) -> np.ndarray:
    a_n, d_n, r_n = int(a * SR), int(d * SR), int(r * SR)
    hold = max(n - a_n - d_n, 0)
    e = np.concatenate([
        np.linspace(0, 1, max(a_n, 1), endpoint=False),
        np.linspace(1, sus, max(d_n, 1), endpoint=False),
        np.full(hold, sus),
        np.linspace(sus, 0, max(r_n, 1)),
    ])
    return e[: n + r_n]


def lowpass(x: np.ndarray, cutoff: float, order: int = 2) -> np.ndarray:
    cutoff = min(cutoff, SR * 0.45)
    return sosfilt(butter(order, cutoff, "low", fs=SR, output="sos"), x)


def highpass(x: np.ndarray, cutoff: float, order: int = 2) -> np.ndarray:
    return sosfilt(butter(order, cutoff, "high", fs=SR, output="sos"), x)


def drive(x: np.ndarray, amount: float) -> np.ndarray:
    if amount <= 0:
        return x
    g = 1 + amount * 8
    return np.tanh(x * g) / np.tanh(g)


# ---------------------------------------------------------------- voices

def v_kick(dur: float, rng) -> np.ndarray:
    n = int(0.45 * SR)
    t = np.arange(n) / SR
    f = 45 + 110 * np.exp(-t * 28)
    x = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 7)
    x[:200] += rng.normal(0, 0.3, 200) * np.linspace(1, 0, 200)  # beater click
    return x


def v_snare(dur: float, rng) -> np.ndarray:
    n = int(0.25 * SR)
    t = np.arange(n) / SR
    noise = highpass(rng.normal(0, 1, n), 1200) * np.exp(-t * 18)
    tone = np.sin(2 * np.pi * 185 * t) * np.exp(-t * 30)
    return 0.7 * noise + 0.5 * tone


def v_hat(dur: float, rng) -> np.ndarray:
    n = int(0.08 * SR)
    t = np.arange(n) / SR
    return highpass(rng.normal(0, 1, n), 7000, 4) * np.exp(-t * 60)


def v_bass(freq: float, dur: float, s: Settings) -> np.ndarray:
    e = env_adsr(int(dur * SR), 0.005, 0.12, 0.7, 0.04)
    t = np.arange(len(e)) / SR
    harmonics = 2 + int(s.brightness * 8)
    x = sum(np.sin(2 * np.pi * freq * k * t) / k for k in range(1, harmonics + 1))
    x = drive(x * 0.6, s.grit * 0.8)
    return lowpass(x, 200 + s.brightness ** 2 * 2500) * e


def v_chord(freq: float, dur: float, s: Settings) -> np.ndarray:
    e = env_adsr(int(dur * SR), 0.25, 0.4, 0.6, 0.5)
    t = np.arange(len(e)) / SR
    det = 1.003 + 0.004 * s.microtonal_drift_cents / 50
    x = np.zeros_like(t)
    for f in (freq, freq * det, freq / det):
        ph = 2 * np.pi * f * t
        x += (2 / np.pi) * np.arcsin(np.sin(ph))  # triangle
    return lowpass(x / 3, 600 + s.brightness ** 2 * 5000) * e


def v_lead(freq: float, dur: float, s: Settings) -> np.ndarray:
    e = env_adsr(int(dur * SR), 0.01, 0.15, 0.6, 0.08)
    t = np.arange(len(e)) / SR
    vib = 1 + 0.004 * np.sin(2 * np.pi * 5.2 * t) * np.clip(t / 0.3, 0, 1)
    mod_env = 0.3 + 0.7 * np.exp(-t * 6)
    mod = s.fm_index * mod_env * np.sin(2 * np.pi * freq * 2 * t)
    x = np.sin(2 * np.pi * np.cumsum(freq * vib) / SR + mod)
    x = drive(x, s.grit)
    return lowpass(x, 1200 + s.brightness ** 2 * 9000) * e


# ---------------------------------------------------------------- render

def render(notes: list[Note], s: Settings) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Return (mono stems by part, stereo master mix)."""
    rng = np.random.default_rng(s.seed + 1000)
    total_beats = s.bars * 4.0
    tm = TimeMap(s, total_beats, rng)
    length = int((tm(total_beats) + 2.0) * SR)
    stems = {p: np.zeros(length) for p in PARTS}

    # Per-part slow pitch drift in cents (a random walk sampled per note).
    drift_state = {p: 0.0 for p in PARTS}

    for note in sorted(notes, key=lambda n: n.start):
        start = tm(note.start)
        end = tm(note.start + note.length)
        dur = max(end - start, 0.02)
        # Loose stages also get small human timing jitter.
        start += rng.normal(0, 0.004 * s.tempo_drift)
        start = max(start, 0.0)
        if note.part in ("bass", "chords", "lead"):
            d = drift_state[note.part] + rng.normal(0, 0.35) * s.microtonal_drift_cents
            d = float(np.clip(d * 0.8, -s.microtonal_drift_cents, s.microtonal_drift_cents))
            drift_state[note.part] = d
            freq = mtof(note.pitch + d / 100)
        if note.part == "kick":
            x = v_kick(dur, rng)
        elif note.part == "snare":
            x = v_snare(dur, rng)
        elif note.part == "hat":
            x = v_hat(dur, rng)
        elif note.part == "bass":
            x = v_bass(freq, dur, s)
        elif note.part == "chords":
            x = v_chord(freq, dur, s)
        else:
            x = v_lead(freq, dur, s)
        i = int(start * SR)
        seg = x[: max(length - i, 0)] * note.velocity
        stems[note.part][i : i + len(seg)] += seg

    for p in PARTS:
        stems[p] *= LEVELS[p]

    # Lo-fi hiss rides along with grit, on its own "room" stem-free layer.
    hiss = highpass(rng.normal(0, 1, length), 3000) * 0.004 * s.grit

    left = np.zeros(length)
    right = np.zeros(length)
    for p, x in stems.items():
        pan = PANS[p]
        left += x * np.sqrt((1 - pan) / 2) * np.sqrt(2)
        right += x * np.sqrt((1 + pan) / 2) * np.sqrt(2)
    mix = np.stack([left + hiss, right + hiss], axis=1)
    mix = compress(mix, s.compression)

    # One gain for stems so they stay in the same proportion to each other.
    stem_peak = max(np.max(np.abs(x)) for x in stems.values()) or 1.0
    stems = {p: x / stem_peak * 0.89 for p, x in stems.items()}
    return stems, mix


def compress(mix: np.ndarray, amount: float) -> np.ndarray:
    """Bus compressor plus a soft-clip limiter, then peak-normalise to -1 dBFS.

    The envelope follower is too slow for drum transients, so without the
    limiter the kick's peaks would set the normalisation and undo the gain
    reduction. More `amount` = more of both = louder and denser.
    """
    from scipy.signal import lfilter
    mix = mix / (np.max(np.abs(mix)) or 1.0)
    if amount > 0:
        mono = np.abs(mix).max(axis=1)
        alpha = np.exp(-1.0 / (0.01 * SR))
        power = lfilter([1 - alpha], [1, -alpha], mono ** 2)
        level_db = 10 * np.log10(power + 1e-10)
        thresh = level_db.max() - 3 - amount * 15
        ratio = 1 + amount * 7
        gain_db = -np.maximum(level_db - thresh, 0) * (1 - 1 / ratio)
        mix = mix * (10 ** (gain_db / 20))[:, None]
        mix = mix / (np.max(np.abs(mix)) or 1.0)
        g = 1 + amount * 4  # soft clip: shaves peaks so the body can come up
        mix = np.tanh(mix * g) / np.tanh(g)
    peak = np.max(np.abs(mix)) or 1.0
    return mix / peak * 0.89
