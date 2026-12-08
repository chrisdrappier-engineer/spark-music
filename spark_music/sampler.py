"""A small multi-layer piano sampler in numpy, for sample banks Csound's
soundfont player can't use well.

Banks (downloaded into data/raw/samples/, not committed; see README):

  upright_kw      FreePats "Upright Piano KW" (Kawai upright), CC0.
                  SFZ + FLAC, a sample every minor third, 2 velocity layers.
  iowa_steinway   University of Iowa MIS piano (Steinway model B), "may be
                  downloaded and used for any projects, without restrictions".
                  One AIFF per key at pp, mf and ff (pp unused: too
                  close to the noise floor).

How a note is played:

  loudness  each layer is normalised to the same level, so loudness comes
            from one velocity curve (DB_RANGE dB from velocity 0 to 127)
            and the layers only change the tone (nearest layer by velocity)
  pitch     the nearest sampled key, resampled by the interval
  release   dampers stop the string in ~0.1 s; keys above E6 have no
            dampers and ring on
  pedal     the sustain pedal is re-taken at every pedal change (bar lines
            and new bass notes); a note let go while the pedal is down rings
            until the next change, a little damped (half pedal). Strength
            0..1 per piece (baroque pieces get little or none).
  room      convolution with a synthetic hall impulse response
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, resample_poly, sosfilt

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "data" / "raw" / "samples"
DB_RANGE = 30.0
MAX_SECONDS = 14.0

NOTE_PC = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def note_midi(name: str) -> int:
    """'Bb0' / 'F#2' / 'C8' -> MIDI number."""
    m = re.fullmatch(r"([A-G])([b#]?)(-?\d)", name)
    if not m:
        raise ValueError(name)
    pc = NOTE_PC[m[1]] + {"b": -1, "#": 1, "": 0}[m[2]]
    return 12 * (int(m[3]) + 1) + pc


@dataclass
class Zone:
    audio: np.ndarray            # (n, 2) float32 at the render rate, onset at 0
    root: int                    # MIDI key it was recorded at
    lokey: int
    hikey: int
    loop: tuple[int, int] | None = None  # loop points (samples), if it sustains by looping


@dataclass
class Layer:
    velocity: float              # nominal velocity this layer represents
    zones: list[Zone] = field(default_factory=list)

    def zone(self, key: int) -> Zone:
        inside = [z for z in self.zones if z.lokey <= key <= z.hikey]
        pool = inside or self.zones
        return min(pool, key=lambda z: abs(z.root - key))


@dataclass
class Bank:
    name: str
    layers: list[Layer]          # sorted by velocity
    credit: str
    sr: int

    def layer(self, vel: float) -> Layer:
        """The layer whose nominal velocity is nearest. (Crossfading two
        different recordings of a note phases, so layers switch instead.)"""
        return min(self.layers, key=lambda l: abs(l.velocity - vel))


# ---------------------------------------------------------------- loading

def _read(path: Path, sr: int) -> tuple[np.ndarray, int]:
    import soundfile as sf
    x, rate = sf.read(str(path), dtype="float32", always_2d=True)
    if x.shape[1] == 1:
        x = np.repeat(x, 2, axis=1)
    x = x[:, :2]
    if rate != sr:
        from math import gcd
        g = gcd(rate, sr)
        x = resample_poly(x, sr // g, rate // g, axis=0).astype("float32")
    return x, rate


def _trim_onset(x: np.ndarray, sr: int, floor_db: float = -45.0) -> np.ndarray:
    env = np.abs(x).max(axis=1)
    peak = env.max() or 1.0
    hits = np.where(env > peak * 10 ** (floor_db / 20))[0]
    start = max(0, (hits[0] if len(hits) else 0) - int(0.004 * sr))
    x = x[start: start + int(MAX_SECONDS * sr)]
    fade = min(len(x), int(0.3 * sr))
    x[-fade:] *= np.linspace(1, 0, fade, dtype="float32")[:, None]
    return x


def _level(x: np.ndarray, sr: int) -> float:
    """Loudness of a note's attack: RMS over the first 300 ms."""
    a = x[: int(0.3 * sr)]
    return float(np.sqrt(np.mean(a ** 2)) + 1e-9)


def _normalise(layers: list[Layer], sr: int) -> None:
    """Give every layer the same median attack level (keeping the register balance)."""
    for layer in layers:
        g = 0.25 / np.median([_level(z.audio, sr) for z in layer.zones])
        for z in layer.zones:
            z.audio *= g


def load_sfz(path: Path, sr: int, name: str, credit: str, layer_velocity: dict[int, float]) -> Bank:
    """A minimal SFZ reader: global/group/region inheritance, key ranges,
    velocity ranges, loops and a static low-pass per region."""
    text = path.read_text(errors="replace")
    text = re.sub(r"//[^\n]*", "", text)
    glob: dict = {}
    group: dict = {}
    regions: list[dict] = []
    scope = None
    for tok in re.findall(r"<\w+>|[\w#]+=[^\s<]+", text):
        if tok.startswith("<"):
            scope = tok
            if tok == "<group>":
                group = {}
            elif tok == "<region>":
                regions.append({**glob, **group})
            continue
        k, v = tok.split("=", 1)
        if scope == "<global>":
            glob[k] = v
        elif scope == "<group>":
            group[k] = v
        elif scope == "<region>":
            regions[-1][k] = v
    layers: dict[int, Layer] = {}
    for r in regions:
        lovel = int(r.get("lovel", 1))
        if "key" in r:
            r.setdefault("lokey", r["key"]); r.setdefault("hikey", r["key"])
            r.setdefault("pitch_keycenter", r["key"])
        x, rate = _read(path.parent / r["sample"].replace("\\", "/"), sr)
        if "cutoff" in r:
            sos = butter(2, min(float(r["cutoff"]), sr * 0.45), "low", fs=sr, output="sos")
            x = sosfilt(sos, x, axis=0).astype("float32")
        loop = None
        if r.get("loop_mode") == "loop_continuous" and "loop_start" in r:
            ratio = sr / rate
            loop = (int(int(r["loop_start"]) * ratio), int(int(r["loop_end"]) * ratio))
        z = Zone(audio=x, root=int(r.get("pitch_keycenter", r["lokey"])),
                 lokey=int(r["lokey"]), hikey=int(r["hikey"]), loop=loop)
        layers.setdefault(lovel, Layer(layer_velocity[lovel])).zones.append(z)
    ls = sorted(layers.values(), key=lambda l: l.velocity)
    _normalise(ls, sr)
    return Bank(name, ls, credit, sr)


def load_iowa(folder: Path, sr: int) -> Bank:
    # The pp recordings sit ~30 dB below mf with only 15-26 dB of signal over
    # the room/tape noise, so normalising them up would add hiss. Soft notes
    # use the mf layer (45 dB over the noise) turned down instead.
    nominal = {"mf": 64.0, "ff": 108.0}
    layers = {k: Layer(v) for k, v in nominal.items()}
    for f in sorted(folder.glob("Piano.*.aiff")):
        _, dyn, note, _ = f.name.split(".")
        if dyn not in layers:
            continue
        key = note_midi(note)
        x = _trim_onset(_read(f, sr)[0], sr)
        layers[dyn].zones.append(Zone(audio=x, root=key, lokey=key, hikey=key))
    ls = [layers[k] for k in nominal if layers[k].zones]
    _normalise(ls, sr)
    return Bank("iowa_steinway", ls,
                "Piano samples: University of Iowa Electronic Music Studios, Musical Instrument Samples "
                "(Steinway model B), theremin.music.uiowa.edu", sr)


_CACHE: dict[str, Bank] = {}


def bank(name: str, sr: int) -> Bank:
    key = f"{name}@{sr}"
    if key not in _CACHE:
        if name == "upright_kw":
            sfz = next((SAMPLES / "upright_kw").rglob("UprightPianoKW-*.sfz"))
            _CACHE[key] = load_sfz(sfz, sr, name,
                                   "Upright Piano KW by FreePats (freepats.zenvoid.org), CC0 1.0",
                                   {1: 48.0, 81: 92.0})
        elif name == "iowa_steinway":
            _CACHE[key] = load_iowa(SAMPLES / "iowa_steinway" / "aiff", sr)
        else:
            raise KeyError(name)
    return _CACHE[key]


BANKS = {
    "upright_kw": "Kawai upright (FreePats Upright Piano KW, CC0)",
    "iowa_steinway": "Steinway model B (University of Iowa MIS)",
}


# ---------------------------------------------------------------- playing

def _voice(z: Zone, key: int, n: int, sr: int) -> np.ndarray:
    """n output samples of zone z played at key (resampled, looped if needed)."""
    r = 2 ** ((key - z.root) / 12)
    pos = np.arange(n, dtype=np.float64) * r
    length = len(z.audio)
    if z.loop and z.loop[1] > z.loop[0] + 16:
        a, b = z.loop
        over = pos >= b
        pos[over] = a + np.mod(pos[over] - a, b - a)
        # Loops hold a level forever; a real string keeps decaying.
        decay = np.where(over, np.exp(-(np.arange(n) / sr) / 6.0), 1.0)
    else:
        decay = None
    pos = np.minimum(pos, length - 1.001)
    i = pos.astype(np.int64)
    f = (pos - i).astype(np.float32)[:, None]
    out = z.audio[i] * (1 - f) + z.audio[np.minimum(i + 1, length - 1)] * f
    if decay is not None:
        out *= decay[:, None].astype(np.float32)
    if not z.loop:
        out[pos >= length - 1.001] = 0
    return out


def play(b: Bank, notes: list[dict], pedal_changes: list[float], pedal: float = 1.0) -> np.ndarray:
    """notes: dicts with t, dur (seconds), pitch, vel. Returns dry stereo audio."""
    sr = b.sr
    changes = np.array(sorted(pedal_changes) or [0.0])
    events = []
    for n in notes:
        off = n["t"] + n["dur"]
        ring = 0.0
        if pedal > 0:
            k = np.searchsorted(changes, off)
            nxt = changes[k] if k < len(changes) else off + 2.0
            ring = min(nxt - off, 4.0) * pedal
        damper = 1.4 if n["pitch"] >= 89 else 0.09
        end = off + ring + damper * 5
        events.append((n, off, ring, damper, end))
    total = max((e[4] for e in events), default=1.0) + 0.1
    out = np.zeros((int(total * sr) + 1, 2), dtype=np.float32)
    for n, off, ring, damper, end in events:
        s = int(n["t"] * sr)
        m = int((end - n["t"]) * sr)
        if m <= 0:
            continue
        sound = _voice(b.layer(n["vel"]).zone(n["pitch"]), n["pitch"], m, sr)
        t = np.arange(m, dtype=np.float32) / sr
        held = off - n["t"]
        env = np.ones(m, dtype=np.float32)
        # half pedal: after the key is let go the string rings on, a little damped
        in_ring = (t > held) & (t <= held + ring)
        env[in_ring] = np.exp(-(t[in_ring] - held) / 1.6)
        after = t > held + ring
        env_at = np.exp(-ring / 1.6) if ring > 0 else 1.0
        env[after] = env_at * np.exp(-(t[after] - held - ring) / damper)
        tail = min(m, int(0.01 * sr))
        env[-tail:] *= np.linspace(1, 0, tail, dtype=np.float32)
        gain = 10 ** (-(1 - n["vel"] / 127) * DB_RANGE / 20)
        seg = out[s: s + m]
        seg += sound[: len(seg)] * (env[: len(seg), None] * gain)
    return out


def hall(sr: int, seconds: float = 2.2, seed: int = 7) -> np.ndarray:
    """A synthetic stereo hall impulse response: early reflections plus a
    decaying, darkening noise tail."""
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    t = np.arange(n) / sr
    tail = rng.normal(0, 1, (n, 2)).astype(np.float32)
    lo = sosfilt(butter(2, 3500, "low", fs=sr, output="sos"), tail, axis=0)
    hi = tail - lo
    dark = np.exp(-6.9 * t / (seconds * 0.45))[:, None]
    ir = (lo + hi * dark) * np.exp(-6.9 * t / seconds)[:, None]
    ir[: int(0.018 * sr)] = 0  # pre-delay
    for d, g in ((0.011, 0.5), (0.017, 0.35), (0.023, 0.3), (0.031, 0.25)):
        i = int(d * sr)
        ir[i, 0] += g * 40
        ir[int(i * 1.13), 1] += g * 40
    ir /= np.sqrt((ir ** 2).sum(axis=0, keepdims=True))
    return ir.astype(np.float32)


def room(dry: np.ndarray, sr: int, wet: float = 0.22) -> np.ndarray:
    ir = hall(sr)
    w = np.stack([fftconvolve(dry[:, c], ir[:, c]) for c in range(2)], axis=1)[: len(dry) + len(ir)]
    d = np.zeros_like(w)
    d[: len(dry)] = dry
    return (1 - wet) * d + wet * w * 3.0
