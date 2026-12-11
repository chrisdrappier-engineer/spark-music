"""Bar roles by rule (spark_music.labels) on small hand-written pieces."""
import unittest

from spark_music.labels import ROLES, bars_from_tokens, label_piece
from spark_music.tokens import Vocab

V = Vocab(["Wolfgang_Amadeus_Mozart"], instruments=["piano"])

# C major chords (bass + upper voices), MIDI pitches
I = [48, 64, 67, 72]
I_LOW = [36, 60, 64, 67]
IV = [41, 65, 69, 72]
V7 = [43, 62, 65, 71]
V_ = [43, 62, 67, 71]
VI = [45, 60, 64, 69]
II6 = [41, 62, 65, 69]


def bar(*events, head=False):
    """One 4/4 bar: events are (pos, chord, dur)."""
    out = [V["BAR"]]
    if head:
        out += [V["TS_4/4"], V["KEY_0"], V["TEMPO_108"]]
    for k, (pos, chord, dur) in enumerate(events):
        out += [V[f"POS_{pos}"]] + ([V["INST_piano"]] if k == 0 else [])
        for p in chord:
            out += [V[f"PITCH_{p}"], V[f"DUR_{dur}"]]
    return out


def moving(a, b):
    """A bar in motion: four crotchet chords."""
    return [(0, a, 12), (12, b, 12), (24, a, 12), (36, b, 12)]


def piece(*bars_):
    toks = []
    idx = []
    for k, b in enumerate(bars_):
        idx.append(len(toks))
        toks += bar(*b, head=k == 0)
    return toks, idx


def roles_of(*bars_):
    toks, idx = piece(*bars_)
    return label_piece(bars_from_tokens(V.itos, toks, idx))


PERIOD = [
    moving(I, IV),                       # 1 opening
    moving(V7, I),                       # 2 incision
    moving(IV, II6),                     # 3 continuation
    [(0, V_, 48)],                       # 4 half cadence: V held, on the downbeat
    moving(I, IV),                       # 5 answer
    moving(V7, I),                       # 6 incision
    moving(IV, II6) [:2] + [(24, V7, 24)],  # 7 approach: ends on V
    [(0, I_LOW, 48)],                    # 8 full cadence
]


class Period(unittest.TestCase):
    def test_eight_bar_period(self):
        roles, ev = roles_of(*PERIOD)
        self.assertEqual(roles, ["opening", "incision", "continuation", "half_cadence",
                                 "answer", "incision", "approach", "full_cadence"])
        self.assertTrue(ev[7]["cadence"]["perfect"] is False or ev[7]["cadence"]["type"] == "full_cadence")
        self.assertEqual(ev[3]["phrase"], 0)
        self.assertEqual(ev[4]["phrase"], 1)

    def test_every_role_is_known(self):
        roles, _ = roles_of(*PERIOD)
        self.assertTrue(set(roles) <= set(ROLES))

    def test_tonic_after_the_close_is_appendix(self):
        roles, _ = roles_of(*PERIOD, [(0, I, 48)], [(0, I_LOW, 48)])
        self.assertEqual(roles[7], "full_cadence")
        self.assertEqual(roles[8:], ["appendix", "appendix"])

    def test_deceptive_close(self):
        bars_ = PERIOD[:7] + [[(0, VI, 48)]]
        roles, ev = roles_of(*bars_)
        self.assertEqual(ev[7]["cadence"]["type"], "deceptive")
        self.assertEqual(roles[7], "deceptive")

    def test_repeated_bar_is_extension(self):
        bars_ = PERIOD[:3] + [PERIOD[2]] + PERIOD[3:]
        roles, _ = roles_of(*bars_)
        self.assertIn("extension", roles)
        self.assertEqual(roles[-1], "full_cadence")

    def test_v_in_motion_is_not_a_half_close(self):
        # V7 on beat 2 of a moving bar, resolved at once: no cadence
        roles, ev = roles_of(moving(I, V7), moving(I, V7), moving(I, V7), [(0, I_LOW, 48)])
        self.assertTrue(all(e["cadence"] is None or e["cadence"]["type"] != "half_cadence" for e in ev[:3]))
        self.assertEqual(roles[-1], "full_cadence")

    def test_relative_minor_from_the_ending(self):
        # Key signature of C, but the piece closes on A minor with G sharp leading tones
        E7 = [40, 62, 68, 71]
        Am = [45, 60, 64, 69]
        roles, ev = roles_of(moving(Am, E7), moving(Am, E7), moving(Am, [41, 60, 65, 69]),
                             [(0, E7, 24), (24, Am, 24)])
        self.assertEqual(ev[-1]["key"], [9, True])
        self.assertEqual(roles[-1], "full_cadence")

    def test_empty_piece(self):
        self.assertEqual(label_piece([]), ([], []))


if __name__ == "__main__":
    unittest.main()
