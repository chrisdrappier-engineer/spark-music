import shutil
import struct
import tempfile
import unittest
from pathlib import Path

import numpy as np

from spark_music.compose import FORMS, compose, compose_song, euclid
from spark_music.export import write_midi
from spark_music.forms import MAX_SECTIONS, sample_form
from spark_music.samples import DRUM_KITS, SAMPLED, SOUNDFONT, zone_key
from spark_music.settings import FORM_NAMES, VOICES, Settings
from spark_music.synth import _orchestra, render, run_csound

HAVE_CSOUND = bool(shutil.which("csound"))
HAVE_SF = HAVE_CSOUND and SOUNDFONT.exists()


class TestSettings(unittest.TestCase):
    def test_clamps_and_falls_back(self):
        s = Settings.from_dict({"stage": 9, "tempo_bpm": 999, "scale": "nope", "key": "Bb"})
        self.assertEqual(s.stage, 4)
        self.assertEqual(s.tempo_bpm, 200)
        self.assertEqual(s.scale, "mixolydian")
        self.assertEqual(s.key, "A#")

    def test_bad_voice_falls_back_to_stage_default(self):
        self.assertEqual(Settings.from_dict({"stage": 4, "lead_voice": "kazoo"}).lead_voice, "muted_trumpet")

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

    def test_chords_use_a_seven_note_scale_for_gapped_melodies(self):
        s = Settings.from_dict({"scale": "blues", "form": "loop", "seed": 1})
        chord_pcs = {round(n.pitch - s.root_midi()) % 12 for n in compose(s) if n.part == "chords"}
        self.assertTrue(chord_pcs <= {0, 2, 4, 5, 7, 9, 10})  # mixolydian


class TestStructure(unittest.TestCase):
    def test_every_form_composes_contiguous_sections(self):
        for form in FORM_NAMES:
            s = Settings.from_dict({"form": form, "seed": 3})
            notes, secs = compose_song(s)
            self.assertTrue(notes, form)
            for a, b in zip(secs, secs[1:]):
                self.assertEqual(a.start_bar + a.bars, b.start_bar, form)
            end = (secs[-1].start_bar + secs[-1].bars) * 4
            self.assertTrue(all(n.start < end for n in notes), form)

    def test_song_ends_on_tonic(self):
        for form in ("aaba", "pop", "blues", "sampled"):
            s = Settings.from_dict({"form": form, "seed": 2})
            notes, _ = compose_song(s)
            last = max(n.start for n in notes if n.part == "bass")
            bass = [n for n in notes if n.part == "bass" and n.start == last][0]
            self.assertEqual(round(bass.pitch) % 12, s.root_midi() % 12, form)

    def test_full_repetition_repeats_the_motif_exactly(self):
        s = Settings.from_dict({"form": "aaba", "repetition": 1.0, "seed": 4})
        notes, secs = compose_song(s)

        def lead(sec):
            a = sec.start_bar * 4
            return [(n.start - a, n.pitch) for n in notes
                    if n.part == "lead" and a <= n.start < a + 4 * 4]
        a1, a2 = [x for x in secs if x.label in ("A1", "A2")]
        self.assertEqual(lead(a1), lead(a2))

    def test_sampled_forms_are_valid_for_every_stage(self):
        for stage in (1, 2, 3, 4):
            for seed in range(40):
                s = Settings.from_dict({"stage": stage, "seed": seed})
                notes, secs = compose_song(s)
                self.assertTrue(notes)
                self.assertGreaterEqual(len(secs), 3)
                self.assertLessEqual(len(secs), MAX_SECTIONS + 1)
                for a, b in zip(secs, secs[1:]):
                    self.assertEqual(a.start_bar + a.bars, b.start_bar)

    def test_sampled_form_is_deterministic_per_seed(self):
        a = sample_form(np.random.default_rng(5), 3, 0.6)
        b = sample_form(np.random.default_rng(5), 3, 0.6)
        self.assertEqual(a, b)

    def test_low_temperature_gives_more_conventional_forms(self):
        def distinct(temp):
            shapes = {tuple(x[2] for x in sample_form(np.random.default_rng(i), 3, temp))
                      for i in range(60)}
            return len(shapes)
        self.assertLess(distinct(0.4), distinct(2.0))

    def test_auto_form_follows_stage(self):
        self.assertEqual(Settings.from_dict({"stage": 4, "form": "auto"}).form, "sampled")


class TestRenderAndMidi(unittest.TestCase):
    @unittest.skipUnless(HAVE_CSOUND, "csound not installed")
    def test_every_voice_renders(self):
        for part, voices in VOICES.items():
            attr = {"lead": "lead_voice", "chords": "chord_voice", "bass": "bass_voice"}[part]
            for v in voices:
                if v in SAMPLED[part] and not HAVE_SF:
                    continue
                s = Settings.from_dict({"form": "loop", "bars": 2, attr: v, "drum_kit": "synth"})
                stems, _ = render(compose(s), s)
                rms = np.sqrt(np.mean(stems[part] ** 2))
                self.assertGreater(rms, 0.003, f"{part} voice {v} is near-silent")

    @unittest.skipUnless(HAVE_SF, "csound or the SoundFont is missing")
    def test_sampled_voices_play_every_key_without_nan(self):
        # Raw Csound output, before render()'s NaN guard: zone_key must steer
        # every note off the preset's broken keys.
        s = Settings.from_dict({"stage": 3})
        names = [(f"{p}_{n}", v) for p, vs in SAMPLED.items() for n, v in vs.items()]
        lines, t = [], 0.0
        for name, v in names:
            for midi in range(24, 100):
                hz = 440 * 2 ** ((midi - 69) / 12)
                lines.append(f'i "{name}" {t:.2f} 0.1 1 {hz:.3f} 1 0 100 {zone_key(v, midi)}')
                t += 0.12
        audio = run_csound(_orchestra(s, all_samples=True), "\n".join(lines))
        self.assertTrue(np.isfinite(audio).all())

    @unittest.skipUnless(HAVE_SF, "csound or the SoundFont is missing")
    def test_every_drum_kit_renders(self):
        for kit in DRUM_KITS:
            s = Settings.from_dict({"form": "loop", "bars": 2, "drum_kit": kit})
            stems, mix = render(compose(s), s)
            self.assertTrue(np.isfinite(mix).all(), kit)
            for part in ("kick", "snare", "hat"):
                rms = np.sqrt(np.mean(stems[part] ** 2))
                self.assertGreater(rms, 0.001, f"{kit} {part} is near-silent")

    @unittest.skipUnless(HAVE_SF, "csound or the SoundFont is missing")
    def test_every_stage_renders_finite_audio(self):
        for stage in range(1, 5):
            s = Settings.from_dict({"stage": stage, "form": "loop", "bars": 2})
            stems, mix = render(compose(s), s)
            self.assertTrue(np.isfinite(mix).all())
            self.assertLessEqual(np.abs(mix).max(), 0.9)
            self.assertGreater(np.abs(mix).max(), 0.5)

    def test_midi_chunks_are_well_formed(self):
        s = Settings.from_dict({"form": "aaba"})
        notes, secs = compose_song(s)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "x.mid"
            write_midi(p, notes, s, secs)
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
        self.assertIn(b"\xff\x06\x02A2", data)  # section marker


if __name__ == "__main__":
    unittest.main()
