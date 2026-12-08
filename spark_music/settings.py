"""Render settings: one flat, validated set of knobs.

Every piece starts from a genre-stage preset (see STAGES) and explicit values
override it. All numbers are clamped to their range, so a sloppy LLM answer
still renders.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields

from .samples import DRUM_KITS, SAMPLED

SCALES: dict[str, list[float]] = {
    "major": [0, 2, 4, 5, 7, 9, 11],
    "minor": [0, 2, 3, 5, 7, 8, 10],
    "dorian": [0, 2, 3, 5, 7, 9, 10],
    "mixolydian": [0, 2, 4, 5, 7, 9, 10],
    "pentatonic": [0, 2, 4, 7, 9],
    "minor_pentatonic": [0, 3, 5, 7, 10],
    "blues": [0, 3, 5, 6, 7, 10],
    "phrygian": [0, 1, 3, 5, 7, 8, 10],
    # Not 12-tone: neutral thirds and sevenths, in semitones.
    "neutral": [0, 2, 3.5, 5, 7, 8.5, 10.5],
}

# Instrument choices per part: synthesis / physical models first, then sampled
# voices from a GM SoundFont (samples.py).
SYNTH_VOICES: dict[str, list[str]] = {
    "lead": ["fm", "pluck", "clarinet", "flute", "bowed"],
    "chords": ["pad", "epiano", "organ", "pluck"],
    "bass": ["sub", "acid", "pluck"],
}
VOICES: dict[str, list[str]] = {p: SYNTH_VOICES[p] + list(SAMPLED[p]) for p in SYNTH_VOICES}
DRUM_KIT_NAMES = ["synth"] + list(DRUM_KITS)

# Song forms. "sampled" draws a form from measured statistics (forms.py); the
# rest are hand-written templates (compose.FORMS). "loop" is one section of `bars`.
FORM_NAMES = ["sampled", "loop", "aaba", "pop", "jam", "blues", "through"]

NOTE_NAMES = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"]

# (min, max) for every numeric knob.
RANGES: dict[str, tuple[float, float]] = {
    "tempo_bpm": (50, 200),
    "bars": (2, 32),
    "syncopation": (0, 1),
    "swing": (0, 1),
    "density": (0, 1),
    "tempo_drift": (0, 1),
    "microtonal_drift_cents": (0, 50),
    "brightness": (0, 1),
    "fm_index": (0, 8),
    "grit": (0, 1),
    "compression": (0, 1),
    "melody_wander": (0, 1),
    "reverb": (0, 1),
    "section_bars": (4, 16),
    "repetition": (0, 1),
    "arc": (0, 1),
    "form_temperature": (0.3, 2.5),
}

# Lena & Peterson's four stages, read as sound: early stages are loose and raw,
# later ones tight and polished. These are starting points, not truths.
STAGES: dict[int, dict] = {
    1: {  # Avant-garde: experimental, unstable, few listeners
        "tempo_bpm": 96, "syncopation": 0.8, "swing": 0.1, "density": 0.45,
        "tempo_drift": 0.6, "microtonal_drift_cents": 30, "brightness": 0.75,
        "fm_index": 5.0, "grit": 0.6, "compression": 0.1, "melody_wander": 0.9,
        "scale": "neutral",
        "lead_voice": "overdrive", "chord_voice": "clean_guitar", "bass_voice": "picked",
        "drum_kit": "room", "reverb": 0.6,
        "form": "sampled", "form_temperature": 2.0, "section_bars": 6, "repetition": 0.2, "arc": 0.7,
    },
    2: {  # Scene-based: local, raw, energetic, played live
        "tempo_bpm": 120, "syncopation": 0.55, "swing": 0.25, "density": 0.7,
        "tempo_drift": 0.3, "microtonal_drift_cents": 12, "brightness": 0.6,
        "fm_index": 3.0, "grit": 0.5, "compression": 0.35, "melody_wander": 0.6,
        "scale": "blues",
        "lead_voice": "harmonica", "chord_voice": "hammond", "bass_voice": "electric",
        "drum_kit": "standard", "reverb": 0.25,
        "form": "sampled", "form_temperature": 1.1, "section_bars": 8, "repetition": 0.5, "arc": 0.5,
    },
    3: {  # Industry-based: commercial polish, on the grid
        "tempo_bpm": 118, "syncopation": 0.3, "swing": 0.0, "density": 0.65,
        "tempo_drift": 0.0, "microtonal_drift_cents": 0, "brightness": 0.55,
        "fm_index": 1.5, "grit": 0.1, "compression": 0.85, "melody_wander": 0.3,
        "scale": "major",
        "lead_voice": "sax", "chord_voice": "piano", "bass_voice": "electric",
        "drum_kit": "power", "reverb": 0.35,
        "form": "sampled", "form_temperature": 0.6, "section_bars": 8, "repetition": 0.8, "arc": 0.9,
    },
    4: {  # Traditionalist: heritage canon, conservative, warm
        "tempo_bpm": 92, "syncopation": 0.15, "swing": 0.35, "density": 0.45,
        "tempo_drift": 0.1, "microtonal_drift_cents": 3, "brightness": 0.35,
        "fm_index": 1.0, "grit": 0.15, "compression": 0.4, "melody_wander": 0.25,
        "scale": "mixolydian",
        "lead_voice": "muted_trumpet", "chord_voice": "piano", "bass_voice": "upright",
        "drum_kit": "jazz", "reverb": 0.4,
        "form": "sampled", "form_temperature": 0.45, "section_bars": 8, "repetition": 0.6, "arc": 0.4,
    },
}


@dataclass
class Settings:
    stage: int = 3
    seed: int = 1
    bars: int = 8
    key: str = "A"
    scale: str = "major"
    tempo_bpm: float = 118
    syncopation: float = 0.3
    swing: float = 0.0
    density: float = 0.65
    tempo_drift: float = 0.0
    microtonal_drift_cents: float = 0.0
    brightness: float = 0.55
    fm_index: float = 1.5
    grit: float = 0.1
    compression: float = 0.85
    melody_wander: float = 0.3
    reverb: float = 0.35
    lead_voice: str = "fm"
    chord_voice: str = "pad"
    bass_voice: str = "sub"
    drum_kit: str = "synth"
    form: str = "sampled"
    form_temperature: float = 0.6
    section_bars: int = 8
    repetition: float = 0.8
    arc: float = 0.9

    @classmethod
    def from_dict(cls, data: dict) -> "Settings":
        stage = int(data.get("stage", 3))
        stage = min(max(stage, 1), 4)
        merged = {**STAGES[stage], **{k: v for k, v in data.items() if v is not None}}
        merged["stage"] = stage
        known = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in merged.items() if k in known})
        s._clean()
        return s

    @classmethod
    def from_json(cls, text: str) -> "Settings":
        return cls.from_dict(json.loads(text))

    def _clean(self) -> None:
        for name, (lo, hi) in RANGES.items():
            v = float(getattr(self, name))
            setattr(self, name, min(max(v, lo), hi))
        self.bars = int(round(self.bars))
        self.section_bars = int(round(self.section_bars))
        if self.form not in FORM_NAMES:  # includes "auto"
            self.form = STAGES[self.stage]["form"]
        self.seed = int(self.seed)
        for part, choices in VOICES.items():
            attr = {"lead": "lead_voice", "chords": "chord_voice", "bass": "bass_voice"}[part]
            if getattr(self, attr) not in choices:
                setattr(self, attr, STAGES[self.stage][attr])
        if self.drum_kit not in DRUM_KIT_NAMES:
            self.drum_kit = STAGES[self.stage]["drum_kit"]
        if self.scale not in SCALES:
            self.scale = STAGES[self.stage]["scale"]
        key = str(self.key).strip().upper().replace("♯", "#")
        flats = {"DB": "C#", "EB": "D#", "GB": "F#", "AB": "G#", "BB": "A#"}
        key = flats.get(key, key)
        self.key = key if key in NOTE_NAMES else "A"

    def root_midi(self) -> int:
        """Bass-register root, between F#2 and F#3."""
        i = NOTE_NAMES.index(self.key)
        return 48 + i - (12 if i > 6 else 0)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2)
