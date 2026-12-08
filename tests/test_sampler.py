import unittest

import numpy as np

from spark_music import sampler as S

SR = 8000


def sine_bank() -> S.Bank:
    t = np.arange(SR * 3) / SR
    layers = []
    for vel, bright in ((40.0, 0.0), (100.0, 0.5)):
        zones = []
        for root in (48, 60, 72):
            f = 440 * 2 ** ((root - 69) / 12)
            x = (np.sin(2 * np.pi * f * t) + bright * np.sin(4 * np.pi * f * t)) * np.exp(-t / 1.5)
            zones.append(S.Zone(audio=np.stack([x, x], 1).astype(np.float32), root=root,
                                lokey=root - 6, hikey=root + 5))
        layers.append(S.Layer(vel, zones))
    return S.Bank("test", layers, "synthetic", SR)


def rms(x: np.ndarray) -> float:
    return float(np.sqrt(np.mean(x ** 2)))


class SamplerTest(unittest.TestCase):
    def test_note_names(self):
        self.assertEqual(S.note_midi("C4"), 60)
        self.assertEqual(S.note_midi("Bb0"), 22)
        self.assertEqual(S.note_midi("F#2"), 42)
        self.assertEqual(S.note_midi("C8"), 108)

    def test_layers_switch_by_velocity(self):
        b = sine_bank()
        self.assertEqual(b.layer(30).velocity, 40)
        self.assertEqual(b.layer(90).velocity, 100)

    def test_louder_velocity_is_louder(self):
        b = sine_bank()
        soft = S.play(b, [{"t": 0.0, "dur": 0.5, "pitch": 60, "vel": 40}], [], pedal=0)
        loud = S.play(b, [{"t": 0.0, "dur": 0.5, "pitch": 60, "vel": 110}], [], pedal=0)
        self.assertGreater(rms(loud[: SR // 2]), 3 * rms(soft[: SR // 2]))

    def test_pitch_shift_lands_on_the_right_frequency(self):
        b = sine_bank()
        out = S.play(b, [{"t": 0.0, "dur": 1.0, "pitch": 62, "vel": 40}], [], pedal=0)[:SR, 0]
        spec = np.abs(np.fft.rfft(out))
        f = np.fft.rfftfreq(len(out), 1 / SR)[spec.argmax()]
        self.assertAlmostEqual(f, 440 * 2 ** ((62 - 69) / 12), delta=2)

    def test_pedal_keeps_a_released_note_ringing(self):
        b = sine_bank()
        note = [{"t": 0.0, "dur": 0.3, "pitch": 60, "vel": 80}]
        dry = S.play(b, note, [2.0], pedal=0)
        wet = S.play(b, note, [2.0], pedal=1)
        a, z = int(0.8 * SR), int(1.2 * SR)
        self.assertLess(rms(dry[a:z]), 0.01)
        self.assertGreater(rms(wet[a:z]), 0.05)
        self.assertFalse(np.isnan(wet).any())

    def test_room_adds_a_tail(self):
        b = sine_bank()
        dry = S.play(b, [{"t": 0.0, "dur": 0.2, "pitch": 60, "vel": 80}], [], pedal=0)
        out = S.room(dry, SR)
        self.assertGreater(len(out), len(dry))
        self.assertGreater(rms(out[len(dry):]), 0)


if __name__ == "__main__":
    unittest.main()
