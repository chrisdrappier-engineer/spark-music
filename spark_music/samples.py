"""Sampled voices from a General MIDI SoundFont.

The default bank is FluidR3_GM (MIT licence, Frank Wen; see data/ATTRIBUTION.md),
kept out of git in data/raw/soundfonts/. Point SPARK_MUSIC_SOUNDFONT at another
GM .sf2 to swap it. Each sampled voice is a GM preset plus how to play it:
an octave shift for instruments that sit lower than the part's register,
a release time, and whether chords are strummed.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

SOUNDFONT = Path(os.environ.get(
    "SPARK_MUSIC_SOUNDFONT",
    Path(__file__).resolve().parent.parent / "data" / "raw" / "soundfonts" / "FluidR3_GM.sf2"))


@dataclass(frozen=True)
class SampledVoice:
    program: int
    bank: int = 0
    octave: int = 0         # shift applied to every note, in octaves
    release: float = 0.15   # seconds of fade after the note ends
    strum: bool = False     # chords: stagger the notes like a downstroke


SAMPLED: dict[str, dict[str, SampledVoice]] = {
    "lead": {
        "piano": SampledVoice(0, release=0.3),
        "guitar": SampledVoice(27, release=0.2),
        "overdrive": SampledVoice(29, release=0.2),
        "sax": SampledVoice(65, release=0.1),
        "tenor_sax": SampledVoice(66, octave=-1, release=0.1),
        "muted_trumpet": SampledVoice(59, release=0.08),
        "horn": SampledVoice(60, octave=-1, release=0.12),
        "trombone": SampledVoice(57, octave=-1, release=0.1),
        "violin": SampledVoice(40, release=0.2),
        "harmonica": SampledVoice(22, release=0.08),
        "vibes": SampledVoice(11, release=0.6),
    },
    "chords": {
        "piano": SampledVoice(0, release=0.4),
        "rhodes": SampledVoice(4, release=0.3),
        "clean_guitar": SampledVoice(27, release=0.2, strum=True),
        "acoustic_guitar": SampledVoice(25, release=0.3, strum=True),
        "power_guitar": SampledVoice(30, octave=-1, release=0.15, strum=True),
        "strings": SampledVoice(48, release=0.5),
        "horns": SampledVoice(61, release=0.15),
        "hammond": SampledVoice(16, release=0.08),
        "choir": SampledVoice(52, release=0.5),
    },
    "bass": {
        "electric": SampledVoice(33, octave=-1, release=0.08),
        "picked": SampledVoice(34, octave=-1, release=0.08),
        "upright": SampledVoice(32, octave=-1, release=0.15),
        "fretless": SampledVoice(35, octave=-1, release=0.12),
    },
}

# GM drum kits (bank 128) and the keys our three drum parts use.
DRUM_KITS: dict[str, int] = {"standard": 0, "room": 8, "power": 16, "electronic": 24,
                             "808": 25, "jazz": 32, "brush": 40}
DRUM_KEYS = {"kick": 36, "snare": 38, "hat": 42}
DRUM_LENGTH = {"kick": 1.2, "snare": 1.0, "hat": 0.5}


def sampled(part: str, voice: str) -> SampledVoice | None:
    return SAMPLED.get(part, {}).get(voice)


# Keys where a preset plays NaN or silence under Csound (found by
# tools/scan_soundfont.py). Notes on those keys borrow the nearest good key's
# sample and are pitched to the right frequency.
_BAD_KEYS = {k: set(v) for k, v in json.loads(
    (Path(__file__).parent / "soundfont_keys.json").read_text())["bad_keys"].items()}


def zone_key(v: SampledVoice, midi: float) -> int:
    """MIDI key whose sample plays this note: the nearest key that works."""
    key = int(min(max(round(midi), 0), 127))
    bad = _BAD_KEYS.get(f"{v.bank}:{v.program}", set())
    for d in range(128):
        for k in (key - d, key + d):
            if 0 <= k <= 127 and k not in bad:
                return k
    return key


# Csound 6.18 notes: the stereo sfplay opcodes return NaN with this bank and
# the SoundFont's own envelope (ienv=1) silences sustained presets, so every
# voice uses mono sfplaym with our own attack/release. Output is 16-bit scale.


def orchestra_block(used: list[tuple[str, SampledVoice]], kit: str | None) -> str:
    """Csound code loading the SoundFont and defining one instrument per used
    sampled voice (named like the synth ones: lead_trumpet, chords_piano…)
    plus kick_kit/snare_kit/hat_kit when a drum kit is used."""
    if not used and not kit:
        return ""
    if not SOUNDFONT.exists():
        raise FileNotFoundError(
            f"SoundFont not found at {SOUNDFONT}. Sampled voices need a GM .sf2 there "
            "(see README: 'Sampled instruments'), or set SPARK_MUSIC_SOUNDFONT.")
    lines = [f'giSF sfload "{SOUNDFONT}"']
    idx = 0
    for name, v in used:
        lines.append(f"gi_{name} sfpreset {v.program}, {v.bank}, giSF, {idx}")
        idx += 1
    if kit:
        lines.append(f"gi_kit sfpreset {DRUM_KITS[kit]}, 128, giSF, {idx}")
    for name, v in used:
        lines.append(f"""
instr {name}
  ivel = limit(round(p8), 1, 127)
  a1 sfplaym ivel, p9, 1 / 32768, p5, gi_{name}, 1
  aout Grit a1 * linsegr(0, 0.004, 1, p3, 1, {v.release}, 0), gigrit * 0.7
  Send aout * p4, p6, p7
endin""")
    if kit:
        for part, key in DRUM_KEYS.items():
            lines.append(f"""
instr {part}_kit
  p3 = {DRUM_LENGTH[part]}
  ivel = limit(round(p8), 1, 127)
  a1 sfplaym ivel, {key}, 1 / 32768, 1, gi_kit, 0
  Send a1 * linseg(1, p3 - 0.05, 1, 0.05, 0) * p4, p6, p7
endin""")
    return "\n".join(lines) + "\n"
