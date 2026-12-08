"""Write WAV files and a standard MIDI file (stdlib only)."""

from __future__ import annotations

import struct
import wave
from pathlib import Path

import numpy as np

from .compose import Note, Section
from .settings import Settings
from .synth import SR

GM_DRUMS = {"kick": 36, "snare": 38, "hat": 42}
PROGRAMS = {"bass": 38, "chords": 89, "lead": 81}  # GM synth bass, pad, saw lead
PPQ = 480


def write_wav(path: Path, audio: np.ndarray) -> None:
    audio = np.asarray(audio, dtype=float)
    channels = 1 if audio.ndim == 1 else audio.shape[1]
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(pcm.tobytes())


def _vlq(n: int) -> bytes:
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    return bytes(reversed(out))


def _track(events: list[tuple[int, bytes]]) -> bytes:
    events.sort(key=lambda e: (e[0], e[1][0] & 0xF0 == 0x90))  # note-offs first
    body = b""
    last = 0
    for tick, data in events:
        body += _vlq(tick - last) + data
        last = tick
    body += b"\x00\xff\x2f\x00"
    return b"MTrk" + struct.pack(">I", len(body)) + body


def write_midi(path: Path, notes: list[Note], s: Settings,
               sections: list[Section] | None = None) -> None:
    """Grid-quantised MIDI, one track per part. Pitches are rounded to the
    nearest semitone; swing, tempo drift and microtones live only in the audio."""
    tempo = int(60_000_000 / s.tempo_bpm)
    meta = [(0, b"\xff\x51\x03" + tempo.to_bytes(3, "big")),
            (0, b"\xff\x58\x04\x04\x02\x18\x08")]
    for sec in sections or []:  # section markers show up in a DAW's timeline
        text = sec.label.encode()
        meta.append((sec.start_bar * 4 * PPQ, b"\xff\x06" + _vlq(len(text)) + text))
    tracks = [_track(meta)]
    parts: dict[str, list[Note]] = {}
    for n in notes:
        parts.setdefault(n.part, []).append(n)
    melodic_ch = 0
    for part, pn in parts.items():
        if part in GM_DRUMS:
            ch, prog = 9, None
        else:
            ch, prog = melodic_ch, PROGRAMS.get(part, 0)
            melodic_ch += 1
        name = part.encode()
        ev: list[tuple[int, bytes]] = [(0, b"\xff\x03" + _vlq(len(name)) + name)]
        if prog is not None:
            ev.append((0, bytes([0xC0 | ch, prog])))
        for n in pn:
            key = GM_DRUMS.get(part) or int(round(n.pitch))
            vel = max(1, min(127, int(n.velocity * 127)))
            on = int(round(n.start * PPQ))
            off = on + max(1, int(round(n.length * PPQ)))
            ev.append((on, bytes([0x90 | ch, key, vel])))
            ev.append((off, bytes([0x80 | ch, key, 0])))
        tracks.append(_track(ev))
    header = b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), PPQ)
    path.write_bytes(header + b"".join(tracks))
