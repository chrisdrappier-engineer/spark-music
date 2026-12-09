"""The multi-instrument renderer on synthetic sample packs (no real samples needed)."""

import tempfile
import unittest
from pathlib import Path

import numpy as np

from spark_music import ensemble as E
from spark_music.midi import parse_midi

SR = 8000


def write_pack(folder: Path, octave_off: int = -1, layers=("v1", "v2"), decay=None):
    """Sine 'samples' named one octave low (like packs that call middle C 'C3')."""
    import soundfile as sf
    folder.mkdir(parents=True, exist_ok=True)
    t = np.arange(int(SR * 2.0)) / SR
    for li, lay in enumerate(layers):
        for key in (48, 55, 60, 67, 72):
            f = 440 * 2 ** ((key - 69) / 12)
            x = (0.3 + 0.3 * li) * np.sin(2 * np.pi * f * t)
            if decay:
                x *= np.exp(-t / decay)
            name = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"][key % 12]
            octave = key // 12 - 1 + octave_off
            sf.write(str(folder / f"Syn_sus_{name}{octave}_{lay}_rr1.wav"), np.stack([x, x], 1), SR)


def peak_freq(x):
    spec = np.abs(np.fft.rfft(x * np.hanning(len(x))))
    return np.fft.rfftfreq(len(x), 1 / SR)[spec.argmax()]


class EnsembleTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.root = Path(self.d.name)
        write_pack(self.root / "Strings/Viola Section/susvib")
        write_pack(self.root / "Woodwinds/Flute/susvib", octave_off=0, layers=("v1",))
        E._CACHE.clear()

    def tearDown(self):
        self.d.cleanup()
        E._CACHE.clear()

    def test_octave_numbering_is_measured(self):
        b = E.load_vsco("viola", SR, self.root)
        self.assertEqual(b.shift, 12)
        self.assertEqual(len(b.layers), 2)
        self.assertEqual(sorted(z.root for z in b.layers[0].zones), [48, 55, 60, 67, 72])
        f = E.load_vsco("flute", SR, self.root)
        self.assertEqual(f.shift, 0)

    def test_calibrate_by_range(self):
        self.assertEqual(E.calibrate([43, 48, 55, 62], (55, 103)), 12)
        self.assertEqual(E.calibrate([55, 60, 72], (55, 103)), 0)

    def test_sustained_note_pitch_and_release(self):
        b = E.load_vsco("viola", SR, self.root)
        out = E.play_part(b, [{"t": 0.1, "dur": 0.8, "pitch": 62, "vel": 90}], "bowed")
        held = out[int(0.3 * SR): int(0.8 * SR), 0]
        self.assertAlmostEqual(peak_freq(held), 440 * 2 ** ((62 - 69) / 12), delta=4)
        after = out[int(1.6 * SR): int(1.9 * SR)]
        self.assertLess(np.abs(after).max(), 0.05 * np.abs(held).max())  # let go after the release
        soft = E.play_part(b, [{"t": 0.0, "dur": 0.5, "pitch": 60, "vel": 40}], "bowed")
        loud = E.play_part(b, [{"t": 0.0, "dur": 0.5, "pitch": 60, "vel": 120}], "bowed")
        self.assertGreater(np.abs(loud).max(), 2 * np.abs(soft).max())

    def test_voices_and_substitutes(self):
        self.assertEqual(E.voice_for("soprano", [72, 74, 76], 2), "violin_solo")
        self.assertEqual(E.voice_for("voice", [72, 74, 76], 8), "violin")
        self.assertEqual(E.voice_for("tenor", [55, 57], 4), "viola")
        self.assertEqual(E.voice_for("bass", [43, 45], 4), "cello")
        self.assertIn(E.voice_for("organ", [60], 2), ("organ", "piano"))  # VCSL organ if on disk
        self.assertIn(E.voice_for("harpsichord", [60], 2), ("harpsichord", "piano"))
        self.assertEqual(E.voice_for("guitar", [60], 2), "harp")
        self.assertEqual(E.voice_for("saxophone", [60], 2), "clarinet")
        for v in ("violin", "viola", "cello", "flute", "oboe", "horn", "timpani", "harp"):
            self.assertIn(v, E.SPEC)

    def test_render_and_midi(self):
        bars = [{"beat": 4.0 * b, "len": 4.0} for b in range(4)]
        notes = []
        for b in range(4):
            notes.append({"start": 4.0 * b, "len": 2.0, "pitch": 60, "bar": b, "dyn": 4, "inst": "viola"})
            notes.append({"start": 4.0 * b + 2, "len": 2.0, "pitch": 79, "bar": b, "dyn": 5, "inst": "flute"})
        piece = {"notes": notes, "bars": bars, "tempos": [(0.0, 120.0)], "dynamics": [], "total_beats": 16.0,
                 "lineup": ["viola", "flute"]}
        orig = E.bank_for
        E.bank_for = lambda cls, sr: E.load_vsco(cls, sr, self.root)
        try:
            mix, played, used = E.render(piece, seed=1, era="classical", sr=SR)
        finally:
            E.bank_for = orig
        self.assertEqual(used, {"viola": "viola", "flute": "flute"})
        self.assertEqual(len(played), 8)
        self.assertGreater(len(mix), 7 * SR)
        self.assertFalse(np.isnan(mix).any())
        path = self.root / "p.mid"
        E.write_midi(path, piece, played)
        s = parse_midi(str(path), min_bars=1)
        self.assertEqual([p["name"] for p in s.parts], ["viola", "flute"])
        self.assertEqual([p["program"] for p in s.parts], [41, 73])
        self.assertEqual(len(s.notes), 8)


if __name__ == "__main__":
    unittest.main()
