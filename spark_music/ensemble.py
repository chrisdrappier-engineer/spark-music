"""Render a multi-instrument model piece on sampled instruments (numpy).

Instruments come from VSCO 2 Community Edition (Versilian Studios, CC0 1.0;
data/raw/samples/vsco2/src, not committed), sustain/vibrato articulations,
read straight from the sample files (note and loudness layer are in each
file name). Piano parts play on the Kawai upright (sampler.upright_kw) with
the pedal, exactly as solo piano pieces do.

Not in VSCO, or left out, and what plays instead (`SUBSTITUTE`):

  voices (soprano, alto, tenor, bass, voice)  a bowed string by register:
        violin above middle C, viola around it, cello below. No clean sung
        samples exist in the set; a GM "choir aahs" patch would be presented
        as a real choir, which it is not.
  harpsichord, organ, recorder   from the Versilian Community Sample Library
        (VCSL, CC0): Flemish harpsichord, Renaissance organ (8' stop), Baroque
        alto recorder; when VCSL is not on disk, the Kawai upright without
        pedal (harpsichord, organ) and the flute (recorder). VSCO's own organ
        comes with a narrower note ("Bearer is granted right to redistribute")
        instead of a plain CC0 grant, so it is not used.
  guitar, lute, other  harp.   saxophone  clarinet.
  strings (an unnamed section)  violin/viola/cello by register.

Small groups (up to five instruments) use the solo violin; larger ones the
violin section. VSCO has only sections for viola and cello and a solo
double bass.

Each pack's octave numbering is measured: some packs call middle C "C3",
others "C4". A few samples per pack are pitch-tracked and the median octave
difference from the file name is applied (the instrument's real range is the
fallback, see calibrate()); checked by hand for every pack used.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from . import sampler
from .sampler import NOTE_PC, Bank, Layer, Zone, _read, _trim_onset, _voice

VSCO = sampler.SAMPLES / "vsco2" / "src"
# Versilian Community Sample Library (CC0: "no royalties, no credit, no special terms"),
# downloaded by the Codex research session and read in place.
VCSL = Path("/home/cdrappier/spark-music-source-research/large-downloads/vcsl/src")
CREDIT = ("Orchestral samples: VS Chamber Orchestra 2 Community Edition by Versilian Studios "
          "(Sam Gossner) and Ivy Audio (Simon Dalzell), CC0 1.0, vis.versilstudios.net/vsco-community.html")

# class -> (folder under VSCO, playable range (MIDI) used to calibrate octaves, kind)
SPEC = {
    "violin_solo": ("Strings/Solo Violin/Arco Vib", (55, 103), "bowed"),
    "violin": ("Strings/Violin Section/susVib", (55, 103), "bowed"),
    "viola": ("Strings/Viola Section/susvib", (48, 88), "bowed"),
    "cello": ("Strings/Cello Section/susvib", (36, 81), "bowed"),
    "contrabass": ("Strings/Solo Contrabass/SusVib", (28, 67), "bowed"),
    "flute": ("Woodwinds/Flute/susvib", (60, 98), "wind"),
    "oboe": ("Woodwinds/Oboe/Vib", (58, 93), "wind"),
    "clarinet": ("Woodwinds/Clarinet/susLong", (50, 94), "wind"),
    "bassoon": ("Woodwinds/Bassoon/sus", (34, 75), "wind"),
    "horn": ("Brass/F Horn/sus", (34, 77), "wind"),
    "trumpet": ("Brass/Trumpet/sus", (54, 87), "wind"),
    "trombone": ("Brass/Tenor Trombone/sus", (40, 77), "wind"),
    "tuba": ("Brass/Tuba/sus", (26, 67), "wind"),
    "harp": ("Strings/Harp", (23, 104), "plucked"),
    "timpani": ("Percussion/Timpani", None, "drum"),
    # From VCSL (root below): a Flemish harpsichord, a Renaissance organ's 8' stop,
    # a Baroque alto recorder.
    "harpsichord": ("Chordophones/Zithers/Harpsichord, Flemish/Sustains/Low", (29, 89), "keyplucked"),
    "organ": ("Aerophones/Edge-blown Aerophones/Renaissance Organ/8'", (24, 96), "wind"),
    "recorder": ("Aerophones/Edge-blown Aerophones/Baroque Alto Recorder/Sustain", (65, 98), "wind"),
}
ROOT_OF = {"harpsichord": VCSL, "organ": VCSL, "recorder": VCSL}
SUBSTITUTE = {
    "guitar": "harp", "lute": "harp", "other": "harp", "saxophone": "clarinet",
}
# Used when the VCSL folder is not on disk.
FALLBACK = {"harpsichord": "piano", "organ": "piano", "recorder": "flute"}
BY_REGISTER = {"soprano", "alto", "tenor", "bass", "voice", "strings"}
# Seating: pan -1 (left) .. 1 (right), and a balance gain.
PAN = {"violin": -0.45, "violin_solo": -0.4, "viola": 0.15, "cello": 0.35, "contrabass": 0.5,
       "flute": -0.15, "oboe": 0.05, "clarinet": -0.1, "bassoon": 0.15, "horn": -0.3, "trumpet": 0.25,
       "trombone": 0.4, "tuba": 0.5, "harp": -0.55, "timpani": 0.0, "piano": 0.0}
GAIN = {"violin": 1.0, "violin_solo": 1.0, "viola": 0.9, "cello": 0.95, "contrabass": 0.8, "flute": 0.75,
        "oboe": 0.7, "clarinet": 0.75, "bassoon": 0.75, "horn": 0.7, "trumpet": 0.6, "trombone": 0.6,
        "tuba": 0.6, "harp": 0.8, "timpani": 0.55, "piano": 1.0}
RELEASE = {"bowed": 0.18, "wind": 0.10, "plucked": 1.2, "drum": 1.0, "keyplucked": 0.12}
DB_RANGE = 24.0
NOTE = re.compile(r"(?:^|_)([A-G])(#?)(-?\d)(?=[_.])")
LAYER = re.compile(r"_(v\d|ppp|pp|p|mp|mf|f|ff|fff)(?=[_.])", re.I)
DYN_ORDER = ["ppp", "pp", "p", "mp", "mf", "f", "ff", "fff"]


def calibrate(named: list[int], rng: tuple[int, int]) -> int:
    """Octave shift that puts the most sampled notes inside the instrument's range."""
    lo, hi = rng
    return min((-24, -12, 0, 12, 24),
               key=lambda k: (sum(1 for m in named if not lo - 2 <= m + k <= hi + 2), abs(k)))


def _layer_rank(tag: str) -> int:
    tag = tag.lower()
    return int(tag[1:]) if tag.startswith("v") else DYN_ORDER.index(tag)


def load_vsco(cls: str, sr: int, root: Path | None = None) -> Bank:
    folder, rng, kind = SPEC[cls]
    root = root or ROOT_OF.get(cls, VSCO)
    files = sorted(p for p in (root / folder).glob("*.wav"))
    if cls == "timpani":
        return _load_timpani(files, sr)
    picked: dict[tuple[int, int], Path] = {}
    for f in files:
        m = NOTE.search(f.stem)
        if not m:
            continue
        lay = LAYER.search(f.stem)
        rank = _layer_rank(lay.group(1)) if lay else 0
        key = 12 * (int(m.group(3)) + 1) + NOTE_PC[m.group(1)] + (1 if m.group(2) else 0)
        picked.setdefault((rank, key), f)  # first round-robin take only
    if not picked:
        raise FileNotFoundError(f"no samples for {cls} in {root / folder}")
    # Octave numbering: measured pitch of a few samples (median, whole octaves),
    # else whatever puts the notes inside the instrument's range.
    keys = sorted(picked)
    probe = keys[:: max(1, len(keys) // 7)]
    diffs = []
    for k in probe:
        d = detect_pitch(_read(picked[k], sr)[0], sr) - k[1]
        if np.isfinite(d):
            diffs.append(12 * round(d / 12))
    shift = int(np.median(diffs)) if diffs else calibrate([k for _, k in picked], rng)
    if abs(shift) > 24:
        shift = calibrate([k for _, k in picked], rng)
    ranks = sorted({r for r, _ in picked})
    layers = []
    for i, r in enumerate(ranks):
        vel = 40 + 75 * (i / max(1, len(ranks) - 1)) if len(ranks) > 1 else 80
        layer = Layer(vel)
        for (rr, key), f in sorted(picked.items()):
            if rr == r:
                x = _trim_onset(_read(f, sr)[0], sr)
                layer.zones.append(Zone(audio=x, root=key + shift, lokey=0, hikey=127))
        layers.append(layer)
    sampler._normalise(layers, sr)
    b = Bank(cls, layers, CREDIT, sr)
    b.shift = shift  # type: ignore[attr-defined]
    return b


def detect_pitch(x: np.ndarray, sr: int, fmin: float = 40, fmax: float = 1500) -> float:
    """MIDI pitch of a sustained sample by autocorrelation over 0.2-0.7 s."""
    a = x[int(0.2 * sr): int(0.7 * sr)].mean(axis=1)
    a = a - a.mean()
    if len(a) < 2048 or not np.any(a):
        return float("nan")
    n = 1 << int(np.ceil(np.log2(2 * len(a))))
    f = np.fft.rfft(a, n)
    ac = np.fft.irfft(f * np.conj(f))[: len(a)]
    ac /= ac[0]
    lo, hi = int(sr / fmax), int(sr / fmin)
    seg = ac[lo:hi]
    # The first peak close to the highest one (avoids sub-octave picks).
    best = seg.max()
    idx = np.where((seg[1:-1] > seg[:-2]) & (seg[1:-1] >= seg[2:]) & (seg[1:-1] > 0.85 * best))[0]
    lag = (idx[0] + 1 + lo) if len(idx) else (int(np.argmax(seg)) + lo)
    return float(69 + 12 * np.log2(sr / lag / 440))


def _load_timpani(files: list[Path], sr: int) -> Bank:
    """VSCO's timpani files are per drum, not per note: each hit's pitch is
    measured (strongest spectral peak 50-200 Hz after the attack)."""
    layers: dict[int, Layer] = {}
    for f in files:
        m = re.search(r"Timpani(\d+)_Hit_v(\d)_rr1", f.stem)
        if not m:
            continue
        x = _trim_onset(_read(f, sr)[0], sr)
        seg = x[int(0.05 * sr): int(0.6 * sr)].mean(axis=1)
        spec = np.abs(np.fft.rfft(seg * np.hanning(len(seg))))
        freqs = np.fft.rfftfreq(len(seg), 1 / sr)
        band = (freqs >= 50) & (freqs <= 200)
        f0 = freqs[band][np.argmax(spec[band])]
        root = int(round(69 + 12 * np.log2(f0 / 440)))
        v = int(m.group(2))
        layers.setdefault(v, Layer(30 + 20 * v)).zones.append(Zone(audio=x, root=root, lokey=0, hikey=127))
    ls = sorted(layers.values(), key=lambda l: l.velocity)
    sampler._normalise(ls, sr)
    return Bank("timpani", ls, CREDIT, sr)


_CACHE: dict[str, Bank] = {}


def bank_for(cls: str, sr: int) -> Bank:
    k = f"{cls}@{sr}"
    if k not in _CACHE:
        _CACHE[k] = load_vsco(cls, sr)
    return _CACHE[k]


def voice_for(inst: str, pitches: list[int], lineup_size: int) -> str:
    """Which sampled instrument plays a part of class `inst`."""
    inst = SUBSTITUTE.get(inst, inst)
    if inst in FALLBACK and not (ROOT_OF[inst] / SPEC[inst][0]).is_dir():
        inst = FALLBACK[inst]
    if inst in BY_REGISTER:
        med = float(np.median(pitches)) if pitches else 60.0
        inst = "violin" if med >= 62 else "viola" if med >= 50 else "cello"
    if inst == "violin" and lineup_size <= 5:
        inst = "violin_solo"
    return inst


def play_part(b: Bank, notes: list[dict], kind: str) -> np.ndarray:
    """Sustained (bowed/wind) or ringing (plucked/drum) notes: dry stereo audio."""
    sr = b.sr
    rel = RELEASE[kind]
    total = max((n["t"] + n["dur"] + rel * 5 for n in notes), default=1.0) + 0.1
    out = np.zeros((int(total * sr) + 1, 2), dtype=np.float32)
    for n in notes:
        # Harpsichord strings ring until the key is let go; harp and drums ring on.
        held = n["dur"] if kind in ("bowed", "wind", "keyplucked") else min(n["dur"], 0.05)
        m = int((held + rel * 5) * sr)
        s = int(n["t"] * sr)
        if m <= 0:
            continue
        z = b.layer(n["vel"]).zone(n["pitch"])
        sound = _voice(z, n["pitch"], m, sr)
        t = np.arange(m, dtype=np.float32) / sr
        env = np.where(t <= held, 1.0, np.exp(-(t - held) / rel)).astype(np.float32)
        if kind in ("bowed", "wind"):
            a = min(m, int(0.012 * sr))
            env[:a] *= np.linspace(0.3, 1.0, a, dtype=np.float32)  # soften the sample's attack transient
        tail = min(m, int(0.01 * sr))
        env[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)
        gain = 10 ** (-(1 - n["vel"] / 127) * DB_RANGE / 20)
        seg = out[s: s + m]
        seg += sound[: len(seg)] * (env[: len(seg), None] * gain)
    return out


def _pan(x: np.ndarray, p: float) -> np.ndarray:
    """Constant-power pan of a stereo signal (p from -1 left to 1 right)."""
    return x * np.array([np.sqrt(1 - p), np.sqrt(1 + p)], dtype=np.float32)


def render(piece: dict, seed: int = 0, reverb: float = 0.35, era: str | None = None,
           sr: int | None = None) -> tuple[np.ndarray, list[dict], dict]:
    """-> (mix, performed notes, {instrument class: sampled instrument that played it})."""
    from . import piano
    from .synth import compress
    sr = sr or piano.SR
    by_inst: dict[str, list[dict]] = defaultdict(list)
    for n in piece["notes"]:
        by_inst[n.get("inst", "piano")].append(n)
    lineup = piece.get("lineup") or sorted(by_inst)
    played_all: list[dict] = []
    parts, used = [], {}
    for inst, notes in by_inst.items():
        voice = voice_for(inst, [n["pitch"] for n in notes], len(lineup))
        used[inst] = voice
        sub = dict(piece, notes=notes)
        keyboard = voice == "piano"
        played = piano.perform(sub, seed, hold_bass=keyboard)
        played_all += played
        if keyboard:
            b = sampler.bank("upright_kw", sr)
            pedal = piano.ERA_PEDAL.get(era or "", 0.6) if inst == "piano" else 0.0
            dry = sampler.play(b, played, piano.pedal_changes(sub, seed), pedal)
        else:
            b = bank_for(voice, sr)
            dry = play_part(b, played, SPEC[voice][2])
        parts.append(_pan(dry, PAN.get(voice, 0.0)) * GAIN.get(voice, 0.8))
    n = max(len(p) for p in parts)
    dry = np.zeros((n, 2), dtype=np.float32)
    for p in parts:
        dry[: len(p)] += p
    mix = piano.level(compress(sampler.room(dry, sr, wet=0.2 + 0.2 * reverb), 0.0))
    loud = np.where(np.abs(mix).max(axis=1) > 1e-3)[0]
    if len(loud):
        mix = mix[: min(len(mix), loud[-1] + int(0.5 * sr))]
    return mix, sorted(played_all, key=lambda x: x["t"]), used


GM_PROGRAM = {"piano": 0, "harpsichord": 6, "organ": 19, "harp": 46, "guitar": 24, "lute": 24,
              "violin": 40, "viola": 41, "cello": 42, "contrabass": 43, "strings": 48, "flute": 73,
              "recorder": 74, "oboe": 68, "clarinet": 71, "bassoon": 70, "saxophone": 65, "horn": 60,
              "trumpet": 56, "trombone": 57, "tuba": 58, "timpani": 47, "soprano": 52, "alto": 52,
              "tenor": 52, "bass": 52, "voice": 52, "other": 0}


def write_midi(path, piece: dict, played: list[dict]) -> None:
    """Score-time MIDI with one track (and channel) per instrument class."""
    import struct
    from .export import PPQ, _track, _vlq
    meta = []
    for beat, bpm in piece["tempos"]:
        meta.append((int(round(beat * PPQ)), b"\xff\x51\x03" + int(60_000_000 / bpm).to_bytes(3, "big")))
    for bar in piece["bars"]:
        if "ts" in bar:
            nn, d = bar["ts"]
            meta.append((int(round(bar["beat"] * PPQ)), b"\xff\x58\x04" + bytes([nn, int(np.log2(d)), 24, 8])))
    tracks = [_track(meta)]
    insts = sorted({n["inst"] for n in played}, key=lambda c: list(GM_PROGRAM).index(c) if c in GM_PROGRAM else 99)
    for i, inst in enumerate(insts):
        ch = i if i < 9 else i + 1  # skip the drum channel
        ch = min(ch, 15)
        name = inst.encode()
        ev = [(0, b"\xff\x03" + _vlq(len(name)) + name), (0, bytes([0xC0 | ch, GM_PROGRAM.get(inst, 0)]))]
        for n in played:
            if n["inst"] != inst:
                continue
            on = int(round(n["beat"] * PPQ))
            off = on + max(1, int(round(n["beats"] * PPQ)))
            ev.append((on, bytes([0x90 | ch, n["pitch"], n["vel"]])))
            ev.append((off, bytes([0x80 | ch, n["pitch"], 0])))
        tracks.append(_track(ev))
    path.write_bytes(b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), PPQ) + b"".join(tracks))
