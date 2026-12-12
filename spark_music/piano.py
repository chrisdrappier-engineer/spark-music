"""Render a decoded model piece (spark_music.tokens.Vocab.decode) as solo piano.

Uses the sampled FluidR3_GM piano through the same Csound orchestra as the
rest of spark-music, with a little performance added in Python:

  timing    the written tempo, a slight ritardando into every 4-bar phrase
            end, a longer one over the last two bars, and a few ms of jitter
  velocity  from the score's dynamics (DYN tokens; mf if none), the top note
            of each chord a little louder, the bass a little softer, a small
            lift on downbeats
  pedal     a simple legato pedal: bass notes ring until the next bass note
            (at most two beats), upper notes overlap slightly
  space     low notes panned a little left, high notes a little right, gentle
            reverb
"""

from __future__ import annotations

import struct

import numpy as np

from .export import PPQ, _track, _vlq, write_wav
from .samples import SAMPLED, orchestra_block, zone_key
from .synth import ORCHESTRA, SR, VOICE_GAIN, compress, mtof, run_csound

DYN_VEL = [30, 42, 54, 66, 78, 92, 104, 116]  # ppp .. fff
VOICE = SAMPLED["chords"]["piano"]


class Performance:
    """Beat -> seconds with tempo changes, phrase-end rubato and a final ritardando."""

    def __init__(self, piece: dict, phrase_bars: int = 4, rubato: float = 0.07, seed: int = 0,
                 strict: bool = False):
        """strict: the written tempo exactly (no rubato, ritardando or drift), for
        clips that are looped and lined up on a clock (Discover)."""
        total = max(piece["total_beats"], 1.0)
        res = 0.125  # beats per step
        n = int(np.ceil(total / res)) + 8
        beats = np.arange(n) * res
        tempo = np.full(n, piece["tempos"][0][1])
        for b, t in piece["tempos"]:
            tempo[beats >= b] = t
        factor = np.ones(n)
        if strict:
            self.res = res
            self.t = np.concatenate([[0.0], np.cumsum(60.0 / tempo * res)])
            return
        for i, bar in enumerate(piece["bars"]):
            if (i + 1) % phrase_bars == 0:
                end = bar["beat"] + bar["len"]
                w = np.clip(1 - (end - beats) / min(2.0, bar["len"]), 0, 1)
                factor *= 1 - rubato * w ** 2 * (beats < end + 0.25)
        if piece["bars"]:
            start = piece["bars"][max(0, len(piece["bars"]) - 2)]["beat"]
            w = np.clip((beats - start) / max(total - start, 1e-6), 0, 1)
            factor *= 1 - 0.25 * w ** 1.5
        rng = np.random.default_rng(seed)
        drift = np.convolve(rng.normal(0, 1, n), np.ones(64) / 64, mode="same")[:n] * 0.15  # [:n]: pieces under 8 beats
        factor *= np.exp(np.clip(drift, -0.04, 0.04))
        sec_per_step = 60.0 / (tempo * factor) * res
        self.res = res
        self.t = np.concatenate([[0.0], np.cumsum(sec_per_step)])

    def __call__(self, beat: float) -> float:
        i = beat / self.res
        k = int(np.clip(np.floor(i), 0, len(self.t) - 2))
        return float(self.t[k] + (i - k) * (self.t[k + 1] - self.t[k]))


def perform(piece: dict, seed: int = 0, hold_bass: bool = True, strict: bool = False) -> list[dict]:
    """Notes with seconds, sounding length and velocity (and instrument, when
    the piece has one). hold_bass: let low notes ring to the next bass note,
    as a pianist's pedal does (off for orchestral instruments)."""
    perf = Performance(piece, seed=seed, strict=strict)
    rng = np.random.default_rng(seed + 1)
    notes = sorted(piece["notes"], key=lambda n: (n["start"], n["pitch"]))
    by_onset: dict[float, list[dict]] = {}
    for n in notes:
        by_onset.setdefault(n["start"], []).append(n)
    bass_onsets = sorted({n["start"] for n in notes if n["pitch"] < 55})
    bar_beats = {round(b["beat"], 4) for b in piece["bars"]}
    out = []
    for onset, group in by_onset.items():
        top = max(n["pitch"] for n in group)
        for n in group:
            vel = DYN_VEL[n["dyn"]]
            if n["pitch"] == top and len(group) > 1:
                vel += 8
            if n["pitch"] < 55:
                vel -= 6
            if round(onset, 4) in bar_beats:
                vel += 4
            vel = int(np.clip(vel + rng.normal(0, 3), 15, 124))
            length = n["len"]
            if n["pitch"] < 55 and hold_bass:
                nxt = next((b for b in bass_onsets if b > onset + 1e-6), onset + length)
                length = max(length, min(nxt - onset, 2.0))
            start = perf(onset)
            end = perf(onset + length) + 0.06
            start = max(0.0, start + rng.normal(0, 0.006))
            out.append({"t": start, "dur": max(end - start, 0.05), "pitch": n["pitch"], "vel": vel,
                        "beat": onset, "beats": length, "inst": n.get("inst", "piano")})
    return out


# How much sustain pedal each era gets on a modern piano.
ERA_PEDAL = {"baroque": 0.0, "classical": 0.4, "romantic": 1.0, "modern": 1.0, "folk": 0.5}


def pedal_changes(piece: dict, seed: int = 0, strict: bool = False) -> list[float]:
    """Seconds at which the pedal is re-taken: every bar line and every new bass note."""
    perf = Performance(piece, seed=seed, strict=strict)
    beats = {b["beat"] for b in piece["bars"]} | {n["start"] for n in piece["notes"] if n["pitch"] < 55}
    return [perf(b) + 0.03 for b in sorted(beats)]


def limit(mix: np.ndarray, ceiling: float = 0.89, window: float = 0.02) -> np.ndarray:
    """Look-ahead peak limiter: turn the gain down smoothly around peaks so no
    sample exceeds `ceiling` (-1 dBFS). The gain is the minimum needed within
    +-window, averaged over window, so it starts falling before a peak and
    never lets one through; nothing is waveshaped."""
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    need = np.minimum(1.0, ceiling / np.maximum(np.abs(mix).max(axis=1), 1e-9))
    if need.min() >= 1.0:
        return mix
    n = max(int(window * SR), 1)
    g = uniform_filter1d(minimum_filter1d(need, size=2 * n + 1), size=n + 1)
    return mix * np.minimum(g, need)[:, None]


def level(mix: np.ndarray, target_db: float = -20.0, max_gain_db: float = 9.0) -> np.ndarray:
    """Bring the median half-second loudness of the music to target_db, then
    limit peaks to -1 dBFS.

    Only windows within 30 dB of the loudest count, so a reverb tail or
    trailing silence doesn't pull the median down. Without that gate a short
    clip, mostly tail, was boosted the full max_gain_db and clipped: that made
    the studio and listening-check clips rattle laptop speakers."""
    m = mix.mean(axis=1)
    win = int(0.5 * SR)
    r = np.array([np.sqrt(np.mean(m[i:i + win] ** 2)) for i in range(0, max(len(m) - win, 1), win)])
    db = 20 * np.log10(r + 1e-9)
    music = db[db > db.max() - 30] if len(db) else db
    med = float(np.median(music)) if len(music) else -60.0
    return limit(mix * 10 ** (min(target_db - med, max_gain_db) / 20))


def render(piece: dict, seed: int = 0, reverb: float = 0.35, bank: str = "fluid",
           era: str | None = None, strict: bool = False) -> tuple[np.ndarray, list[dict]]:
    """bank: "fluid" (FluidR3 through Csound) or a spark_music.sampler bank name.
    strict: play at the written tempo exactly (see Performance); sampler banks only."""
    played = perform(piece, seed, strict=strict)
    if bank != "fluid":
        from . import sampler
        b = sampler.bank(bank, SR)
        dry = sampler.play(b, played, pedal_changes(piece, seed, strict), ERA_PEDAL.get(era or "", 0.6))
        mix = level(compress(sampler.room(dry, SR, wet=0.16 + 0.2 * reverb), 0.0))
        loud = np.where(np.abs(mix).max(axis=1) > 1e-3)[0]
        if len(loud):
            mix = mix[: min(len(mix), loud[-1] + int(0.5 * SR))]
        return mix, played
    orc = ORCHESTRA
    for k, val in {"SEED": seed % 2**31, "BRIGHT": "0.45", "GRIT": "0", "FM": "1",
                   "ROOM": f"{0.6 + 0.32 * reverb:.4f}"}.items():
        orc = orc.replace(f"@{k}@", str(val))
    orc += orchestra_block([("chords_piano", VOICE)], None)
    gain = VOICE_GAIN["chords_piano"] * 0.5
    end = max((n["t"] + n["dur"] for n in played), default=1.0)
    lines = [f'i "reverb" 0 {end + 3.5:.3f}']
    for n in played:
        ch = 1 if n["pitch"] < 60 else 2
        # FluidR3's piano barely changes level with velocity under sfplaym (and
        # its top layer is quieter), so loudness comes from amplitude: about
        # 28 dB from velocity 0 to 127.
        amp = gain * 10 ** (-(1 - n["vel"] / 127) * 28 / 20)
        lines.append(f'i "chords_piano" {n["t"]:.5f} {n["dur"]:.5f} {amp:.5f} {mtof(n["pitch"]):.4f} '
                     f'{ch} {0.22 + 0.15 * reverb:.3f} {min(n["vel"], 110)} {zone_key(VOICE, n["pitch"])}')
    audio = run_csound(orc, "\n".join(lines))
    audio = np.nan_to_num(audio)
    low, high = audio[:, 0], audio[:, 1]
    rev = audio[:, 6:8] * (0.4 + reverb)
    pan = 0.25
    left = low * np.sqrt(1 + pan) + high * np.sqrt(1 - pan) + rev[:, 0]
    right = low * np.sqrt(1 - pan) + high * np.sqrt(1 + pan) + rev[:, 1]
    mix = compress(np.stack([left, right], axis=1), 0.0)  # peak-normalise only: keep the dynamics
    # Trim trailing silence beyond the reverb tail.
    loud = np.where(np.abs(mix).max(axis=1) > 1e-3)[0]
    if len(loud):
        mix = mix[: min(len(mix), loud[-1] + int(0.5 * SR))]
    return mix, played


def write_midi(path, piece: dict, played: list[dict]) -> None:
    """Score-time MIDI (written tempos and metre, performed velocities)."""
    meta = []
    for beat, bpm in piece["tempos"]:
        meta.append((int(round(beat * PPQ)), b"\xff\x51\x03" + int(60_000_000 / bpm).to_bytes(3, "big")))
    for bar in piece["bars"]:
        if "ts" in bar:
            n, d = bar["ts"]
            meta.append((int(round(bar["beat"] * PPQ)),
                         b"\xff\x58\x04" + bytes([n, int(np.log2(d)), 24, 8])))
    ev = [(0, b"\xff\x03" + _vlq(5) + b"Piano"), (0, bytes([0xC0, 0]))]
    for n in played:
        on = int(round(n["beat"] * PPQ))
        off = on + max(1, int(round(n["beats"] * PPQ)))
        ev.append((on, bytes([0x90, n["pitch"], n["vel"]])))
        ev.append((off, bytes([0x80, n["pitch"], 0])))
    tracks = [_track(meta), _track(ev)]
    path.write_bytes(b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), PPQ) + b"".join(tracks))


__all__ = ["render", "write_midi", "write_wav", "perform"]
