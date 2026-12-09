import unittest

from spark_music.instruments import INSTRUMENTS, instrument_of


class InstrumentNames(unittest.TestCase):
    def check(self, name, program, want):
        self.assertEqual(instrument_of(name, program), want, f"{name!r} prog {program}")

    def test_flute_is_not_lute(self):
        self.check("Flute Flute", 73, "flute")
        self.check("Flûte", None, "flute")
        self.check("Lute", None, "lute")
        self.check("Theorbo", None, "lute")

    def test_voices_with_wind_sounds_stay_voices(self):
        # Renaissance part-books often play back on an oboe or trombone sound.
        self.check("Canto SmartMusic SoftSynth", 68, "voice")
        self.check("Tenor SmartMusic SoftSynth", 69, "tenor")
        self.check("Quinto SmartMusic SoftSynth", 68, "voice")
        self.check("Quinta Vox Midi_58", 57, "voice")
        self.check("Sesto", 68, "voice")
        self.check("Voice Voice", 68, "voice")
        self.check("Bassus SmartMusic SoftSynth", 57, "bass")

    def test_voice_names_on_string_programs_are_strings(self):
        self.check("Alto", 41, "viola")
        self.check("Basse", 43, "contrabass")

    def test_real_winds(self):
        self.check("Oboe 1", 68, "oboe")
        self.check("English Horn", 69, "oboe")
        self.check("Horn in F", 60, "horn")
        self.check("Baritone Horn", 60, "tuba")
        self.check("Flicorno soprano", 56, "trumpet")
        self.check("Alto Saxophone", 65, "saxophone")
        self.check("Bass Trombone", 57, "trombone")

    def test_latin_and_polish_names(self):
        self.check("tromt Tromboni", None, "trombone")
        self.check("Clarino 1mo in E.", None, "trumpet")
        self.check("Cornu Primo in C.", None, "horn")
        self.check("Fortepian", None, "piano")
        self.check("Bas.", None, "bass")
        self.check("Clarinetto", None, "clarinet")

    def test_continuo(self):
        self.check("Basso continuo", None, "cello")
        self.check("Continuo Cembalo", None, "harpsichord")
        self.check("Continuo Organo", None, "organ")
        self.check("Basso", None, "bass")

    def test_fallbacks(self):
        self.check("", 40, "violin")
        self.check("Midi_20", 19, "organ")
        self.check("Glockenspiel", 9, "other")
        self.check(None, None, "other")
        for n in ("Piano", "Violoncello", "Kontrabass", "Sopran", "Pauken"):
            self.assertIn(instrument_of(n), INSTRUMENTS)


if __name__ == "__main__":
    unittest.main()
