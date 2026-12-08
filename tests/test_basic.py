import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from spark_music.compose import compose, euclid
from spark_music.export import write_midi
from spark_music.settings import Settings
from spark_music.synth import render


class TestSettings(unittest.TestCase):
    def test_clamps_and_falls_back(self):
        s = Settings.from_dict({"stage": 9, "tempo_bpm": 999, "scale": "nope", "key": "Bb"})
        self.assertEqual(s.stage, 4)
        self.assertEqual(s.tempo_bpm, 200)
        self.assertEqual(s.scale, "mixolydian")
        self.assertEqual(s.key, "A#")

    def test_explicit_overrides_preset(self):
        self.assertEqual(Settings.from_dict({"stage": 1, "swing": 0.9}).swing, 0.9)


class TestCompose(unittest.TestCase):
    def test_euclid(self):
        self.assertEqual(euclid(3, 8), [1, 0, 0, 1, 0, 0, 1, 0])
        self.assertEqual(sum(euclid(5, 16, 3)), 5)

    def test_deterministic_per_seed(self):
        s = Settings.from_dict({"stage": 2, "seed": 4})
        self.assertEqual(compose(s), compose(s))
        self.assertNotEqual(compose(s), compose(Settings.from_dict({"stage": 2, "seed": 5})))


class TestRenderAndMidi(unittest.TestCase):
    def test_every_stage_renders_finite_audio(self):
        for stage in range(1, 5):
            s = Settings.from_dict({"stage": stage, "bars": 2})
            stems, mix = render(compose(s), s)
            self.assertTrue(np.isfinite(mix).all())
            self.assertLessEqual(np.abs(mix).max(), 0.9)
            self.assertGreater(np.abs(mix).max(), 0.5)

    def test_midi_chunks_are_well_formed(self):
        s = Settings.from_dict({"bars": 2})
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.mid"
            write_midi(p, compose(s), s)
            data = p.read_bytes()
        self.assertEqual(data[:4], b"MThd")
        _, fmt, ntracks, ppq = struct.unpack(">IHHH", data[4:14])
        pos, seen = 14, 0
        while pos < len(data):
            self.assertEqual(data[pos:pos + 4], b"MTrk")
            (n,) = struct.unpack(">I", data[pos + 4:pos + 8])
            self.assertEqual(data[pos + 8 + n - 3:pos + 8 + n], b"\xff\x2f\x00")
            pos += 8 + n
            seen += 1
        self.assertEqual((fmt, seen, ppq), (1, ntracks, 480))


if __name__ == "__main__":
    unittest.main()
