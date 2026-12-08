"""Turn Note events into audio with Csound (see orchestra.orc).

Python keeps timing feel (swing, tempo drift, jitter) and microtonal drift, so
a render is fully determined by the settings. Csound renders each part on its
own channel plus a stereo reverb return. Python pans and mixes the parts, adds
hiss and compression.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path

import numpy as np
from scipy.io import wavfile
from scipy.signal import butter, lfilter, sosfilt

from .compose import Note
from .samples import SAMPLED, orchestra_block, sampled, zone_key
from .settings import Settings

SR = 44100
PARTS = ["kick", "snare", "hat", "bass", "chords", "lead"]
CHANNEL = {p: i + 1 for i, p in enumerate(PARTS)}
LEVELS = {"kick": 0.7, "snare": 0.55, "hat": 0.3, "bass": 0.45, "chords": 0.4, "lead": 0.4}
PANS = {"kick": 0.0, "snare": 0.05, "hat": 0.35, "bass": 0.0, "chords": -0.2, "lead": 0.15}
SENDS = {"kick": 0.03, "snare": 0.25, "hat": 0.1, "bass": 0.0, "chords": 0.5, "lead": 0.35}

# Per-instrument gain so every voice for a part sits at about the same
# loudness (-12 dBFS RMS on a held A3, measured with calibrate()). Sampled
# voices are then matched to the synth ones over real phrases.
VOICE_GAIN = {
    "kick": 1.0, "snare": 1.0, "hat": 4.0,
    "bass_sub": 0.69, "bass_acid": 0.7, "bass_pluck": 0.45,
    "chords_pad": 2.45, "chords_epiano": 1.2, "chords_organ": 1.38, "chords_pluck": 0.64,
    "lead_fm": 0.64, "lead_pluck": 0.48, "lead_clarinet": 0.47, "lead_flute": 0.6, "lead_bowed": 0.64,
    # Sampled (FluidR3_GM), matched to the synth voices in 8-bar phrases.
    "lead_piano": 2.31, "lead_guitar": 1.84, "lead_overdrive": 1.18, "lead_sax": 1.13,
    "lead_tenor_sax": 1.24, "lead_muted_trumpet": 2.62, "lead_horn": 1.53, "lead_trombone": 2.07,
    "lead_violin": 1.61, "lead_harmonica": 5.74, "lead_vibes": 1.24, "chords_piano": 2.39,
    "chords_rhodes": 0.63, "chords_clean_guitar": 2.02, "chords_acoustic_guitar": 3.89, "chords_power_guitar": 0.94,
    "chords_strings": 1.48, "chords_horns": 1.4, "chords_hammond": 1.68, "chords_choir": 1.24,
    "bass_electric": 2.52, "bass_picked": 2.7, "bass_upright": 2.17, "bass_fretless": 2.25,
}
# Sampled drum kits, per kit and drum, matched to the synth drums in a phrase.
KIT_GAIN = {
    "standard": {"kick": 8.11, "snare": 1.53, "hat": 12.7},
    "room": {"kick": 3.01, "snare": 1.53, "hat": 12.7},
    "power": {"kick": 1.66, "snare": 1.15, "hat": 20.13},
    "electronic": {"kick": 2.21, "snare": 1.06, "hat": 20.13},
    "808": {"kick": 1.28, "snare": 1.41, "hat": 1.26},
    "jazz": {"kick": 2.36, "snare": 1.93, "hat": 20.13},
    "brush": {"kick": 2.36, "snare": 6.92, "hat": 12.7},
}

ORCHESTRA = (Path(__file__).parent / "orchestra.orc").read_text()


class CsoundMissing(RuntimeError):
    pass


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
        mid = 0.5 + self.swing / 6
        frac = frac / 0.5 * mid if frac < 0.5 else mid + (frac - 0.5) / 0.5 * (1 - mid)
        a, b = self.beat_starts[whole], self.beat_starts[whole + 1]
        return float(a + frac * (b - a))


def mtof(m: float) -> float:
    return 440.0 * 2 ** ((m - 69) / 12)


def voice_for(part: str, s: Settings) -> str | None:
    return {"bass": s.bass_voice, "chords": s.chord_voice, "lead": s.lead_voice}.get(part)


def instrument_for(part: str, s: Settings) -> str:
    voice = voice_for(part, s)
    if voice:
        return f"{part}_{voice}"
    return f"{part}_kit" if s.drum_kit != "synth" else part


# ---------------------------------------------------------------- csound

def _orchestra(s: Settings, all_samples: bool = False) -> str:
    values = {"SEED": s.seed % 2**31, "BRIGHT": f"{s.brightness:.4f}",
              "GRIT": f"{s.grit:.4f}", "FM": f"{s.fm_index:.4f}",
              "ROOM": f"{0.6 + 0.32 * s.reverb:.4f}"}
    orc = ORCHESTRA
    for k, v in values.items():
        orc = orc.replace(f"@{k}@", str(v))
    if all_samples:
        used = [(f"{part}_{name}", v) for part, vs in SAMPLED.items() for name, v in vs.items()]
        kit = "standard"
    else:
        used = [(f"{part}_{voice_for(part, s)}", sampled(part, voice_for(part, s)))
                for part in ("bass", "chords", "lead") if sampled(part, voice_for(part, s))]
        kit = None if s.drum_kit == "synth" else s.drum_kit
    return orc + orchestra_block(used, kit)


def run_csound(orc: str, score: str) -> np.ndarray:
    """Render an orchestra + score; returns float frames x 8 channels."""
    exe = shutil.which("csound")
    if not exe:
        raise CsoundMissing("csound not found; install it with: sudo apt install csound")
    with tempfile.TemporaryDirectory() as d:
        csd = Path(d) / "piece.csd"
        out = Path(d) / "out.wav"
        csd.write_text(f"<CsoundSynthesizer>\n<CsOptions>\n-d -m0 -W -f -o {out}\n</CsOptions>\n"
                       f"<CsInstruments>\n{orc}\n</CsInstruments>\n"
                       f"<CsScore>\n{score}\ne\n</CsScore>\n</CsoundSynthesizer>\n")
        proc = subprocess.run([exe, str(csd)], capture_output=True, text=True, timeout=600)
        if proc.returncode != 0 or not out.exists():
            raise RuntimeError("csound failed:\n" + proc.stderr[-3000:])
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", wavfile.WavFileWarning)
            _, data = wavfile.read(out)
    return np.asarray(data, dtype=float)


def score_lines(notes: list[Note], s: Settings) -> tuple[list[str], float]:
    rng = np.random.default_rng(s.seed + 1000)
    end = max((n.start + n.length for n in notes), default=4.0)
    total_beats = float(np.ceil(end / 4) * 4)
    tm = TimeMap(s, total_beats, rng)
    drift = {p: 0.0 for p in PARTS}
    strum = bool((v := sampled("chords", s.chord_voice)) and v.strum)
    chord_rank: dict[float, int] = {}
    lines = []
    for note in sorted(notes, key=lambda n: (n.start, n.part, n.pitch)):
        start = tm(note.start)
        dur = max(tm(note.start + note.length) - start, 0.02)
        start = max(start + rng.normal(0, 0.004 * s.tempo_drift), 0.0)
        freq, key = 0.0, ""
        if note.part in ("bass", "chords", "lead"):
            d = drift[note.part] + rng.normal(0, 0.35) * s.microtonal_drift_cents
            d = float(np.clip(d * 0.8, -s.microtonal_drift_cents, s.microtonal_drift_cents))
            drift[note.part] = d
            voice = sampled(note.part, voice_for(note.part, s))
            midi = note.pitch + d / 100 + 12 * (voice.octave if voice else 0)
            freq = mtof(midi)
            if voice:
                key = f" {zone_key(voice, midi)}"
            if strum and note.part == "chords":
                # Downstroke: each chord tone a little after the one below it.
                k = chord_rank.get(note.start, 0)
                chord_rank[note.start] = k + 1
                start += k * (0.012 + 0.01 * (1 - s.density))
        instr = instrument_for(note.part, s)
        gain = KIT_GAIN[s.drum_kit][note.part] if instr.endswith("_kit") else VOICE_GAIN[instr]
        amp = note.velocity * LEVELS[note.part] * gain
        vel = int(np.clip(round(40 + 87 * note.velocity), 1, 127))
        lines.append(f'i "{instr}" {start:.5f} {dur:.5f} {amp:.5f} {freq:.4f} '
                     f'{CHANNEL[note.part]} {SENDS[note.part]} {vel}{key}')
    return lines, tm(total_beats)


# ---------------------------------------------------------------- render

def render(notes: list[Note], s: Settings) -> tuple[dict[str, np.ndarray], np.ndarray]:
    """Return (stems by name, stereo master mix). Stems are the six dry parts
    (mono) plus 'reverb' (stereo), all at one shared gain."""
    lines, end = score_lines(notes, s)
    tail = 1.5 + 3 * s.reverb
    lines.insert(0, f'i "reverb" 0 {end + tail:.3f}')
    audio = run_csound(_orchestra(s), "\n".join(lines))
    if not np.isfinite(audio).all():
        # A broken sample zone the scan missed; silence it rather than let
        # NaN wipe out the whole mix.
        warnings.warn("csound output had NaN/inf samples; zeroed them")
        audio = np.nan_to_num(audio, nan=0.0, posinf=0.0, neginf=0.0)

    stems = {p: audio[:, CHANNEL[p] - 1] for p in PARTS}
    stems["reverb"] = audio[:, 6:8] * (0.15 + 1.0 * s.reverb)

    rng = np.random.default_rng(s.seed + 2000)
    n = len(audio)
    hiss = sosfilt(butter(2, 3000, "high", fs=SR, output="sos"), rng.normal(0, 1, n)) * 0.004 * s.grit

    left = stems["reverb"][:, 0] + hiss
    right = stems["reverb"][:, 1] + hiss
    for p in PARTS:
        pan = PANS[p]
        left = left + stems[p] * np.sqrt(1 - pan)
        right = right + stems[p] * np.sqrt(1 + pan)
    mix = compress(np.stack([left, right], axis=1), s.compression)

    peak = max(np.max(np.abs(x)) for x in stems.values()) or 1.0
    stems = {k: v / peak * 0.89 for k, v in stems.items()}
    return stems, mix


def compress(mix: np.ndarray, amount: float) -> np.ndarray:
    """Bus compressor plus a soft-clip limiter, then peak-normalise to -1 dBFS.

    The envelope follower is too slow for drum transients, so without the
    limiter the kick's peaks would set the normalisation and undo the gain
    reduction. More `amount` = more of both = louder and denser.
    """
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
        g = 1 + amount * 4
        mix = np.tanh(mix * g) / np.tanh(g)
    peak = np.max(np.abs(mix)) or 1.0
    return mix / peak * 0.89


def calibrate() -> dict[str, float]:
    """RMS (dBFS) of each melodic instrument playing a 1 s A3 at amp 1 with
    default brightness/grit: used to set VOICE_GAIN. Drum kits are measured
    over a single hit (kick/snare/hat_kit vs the synth drums)."""
    s = Settings.from_dict({"stage": 3, "grit": 0, "brightness": 0.55})
    melodic = [k for k in VOICE_GAIN if "_" in k]
    melodic += [f"{p}_{n}" for p, vs in SAMPLED.items() for n in vs if f"{p}_{n}" not in melodic]
    drums = ["kick", "snare", "hat", "kick_kit", "snare_kit", "hat_kit"]
    instrs = melodic + drums
    def key(name: str) -> int:
        part, _, voice = name.partition("_")
        v = sampled(part, voice)
        return zone_key(v, 57) if v else 57
    lines = [f'i "{name}" {i * 2} 1 1 {0 if name in drums else 220} 1 0 100 {key(name)}'
             for i, name in enumerate(instrs)]
    audio = run_csound(_orchestra(s, all_samples=True), "\n".join(lines))[:, 0]
    out = {}
    for i, name in enumerate(instrs):
        seg = audio[int(i * 2 * SR): int((i * 2 + (0.3 if name in drums else 1.5)) * SR)]
        out[name] = float(20 * np.log10(np.sqrt(np.mean(seg ** 2)) + 1e-12))
    return out
