"""Instrument tokens, the lineup grammar and the MIDI reader."""

import struct
import unittest

from spark_music.instruments import INSTRUMENTS
from spark_music.midi import parse_midi
from spark_music.score import Bar, Note, Score
from spark_music.tokens import Vocab, transpose


def trio() -> Score:
    """Two bars of 4/4: violin (part 0), cello (part 1), a second violin part (2)."""
    bars = [Bar(4, 4, 0, 100.0, 48), Bar(4, 4, 0, 100.0, 48)]
    notes = [
        Note(0, 0, 76, 12, 0, 0), Note(0, 0, 48, 48, 1, 1), Note(0, 0, 72, 12, 2, 2),
        Note(0, 0, 76, 6, 2, 2),  # unison with violin I: same instrument class, merges
        Note(0, 12, 74, 12, 0, 0),
        Note(1, 0, 72, 48, 0, 0), Note(1, 24, 43, 24, 1, 1),
    ]
    return Score(bars, notes, [], 3, 0, [{"name": "Violin I", "program": 40},
                                         {"name": "Cello", "program": 42},
                                         {"name": "Violin II", "program": 40}])


class TestInstrumentTokens(unittest.TestCase):
    def setUp(self):
        self.v = Vocab(["X"], instruments=INSTRUMENTS)
        self.classes = ["violin", "cello", "violin"]

    def test_encode_layout(self):
        v, s = self.v, trio()
        body, bars = v.encode(s, self.classes)
        toks = [v.itos[t] for t in body]
        b0 = toks[: bars[1]]
        self.assertEqual(b0[:5], ["BAR", "TS_4/4", "KEY_0", "TEMPO_96", "POS_0"])
        # Within POS 0: violin notes (low to high, unison merged), then cello.
        self.assertEqual(b0[5:12], ["INST_violin", "PITCH_72", "DUR_12", "PITCH_76", "DUR_12",
                                    "INST_cello", "PITCH_48"])
        # POS 12: instrument changes back to violin -> INST token again.
        i = b0.index("POS_12")
        self.assertEqual(b0[i + 1], "INST_violin")
        # A new bar always restates its first note's instrument.
        b1 = toks[bars[1]:]
        self.assertEqual(b1[:3], ["BAR", "POS_0", "INST_violin"])
        self.assertEqual(v.lineup_of(s, self.classes), ["violin", "cello"])

    def test_prefix_and_decode(self):
        v = self.v
        pre = v.prefix("classical", "X", "ensemble", ["cello", "violin", "violin"])
        self.assertEqual([v.itos[t] for t in pre],
                         ["BOS", "ERA_classical", "STYLE_ensemble", "COMP_X", "INST_violin", "INST_cello"])
        self.assertEqual([v.itos[t] for t in v.prefix("romantic", None)][-1], "INST_piano")
        body, _ = v.encode(trio(), self.classes)
        d = v.decode(pre + body)
        self.assertEqual(d["lineup"], ["violin", "cello"])
        by = {(n["pitch"], n["inst"]) for n in d["notes"]}
        self.assertIn((48, "cello"), by)
        self.assertIn((74, "violin"), by)
        self.assertEqual(len(d["notes"]), 6)
        with self.assertRaises(ValueError):
            Vocab(["X"], instruments=["piano"]).prefix("romantic", None, None, ["violin"])

    def test_old_vocab_unchanged_and_loadable(self):
        old = Vocab(["X"])
        self.assertFalse(any(t.startswith("INST_") for t in old.itos))
        d = old.to_json()
        del d["instruments"]
        self.assertEqual(Vocab.from_json(d).itos, old.itos)
        # Without instruments, unisons merge across parts and no INST appears.
        body, _ = old.encode(trio())
        self.assertNotIn("INST", {old.kind(t) for t in body})
        new = Vocab.from_json(self.v.to_json())
        self.assertEqual(new.itos, self.v.itos)
        # Body token ids are the same as the old vocabulary's up to the INST block.
        self.assertEqual(new.itos[: new["INST_piano"]], old.itos[: new["INST_piano"]])

    def test_whole_note_metres_only_in_new_vocabularies(self):
        from spark_music.tokens import TIME_SIGS, TIME_SIGS_WHOLE
        old = Vocab(["X"], instruments=INSTRUMENTS)
        new = Vocab(["X"], instruments=INSTRUMENTS, time_sigs=TIME_SIGS_WHOLE)
        self.assertNotIn("TS_2/1", old.stoi)
        self.assertIn("TS_2/1", new.stoi)
        self.assertNotIn("time_sigs", old.to_json())
        self.assertEqual(Vocab.from_json(new.to_json()).itos, new.itos)
        self.assertEqual(Vocab.from_json(old.to_json()).time_sigs, TIME_SIGS)
        s = trio()
        for b in s.bars:
            b.num, b.den, b.length = 2, 1, 96
        with self.assertRaises(ValueError):
            old.encode(s, ["violin", "cello", "violin"])
        body, _ = new.encode(s, ["violin", "cello", "violin"])
        self.assertEqual(new.itos[body[1]], "TS_2/1")

    def test_transpose_leaves_inst(self):
        import numpy as np
        v = self.v
        body = np.array(v.encode(trio(), self.classes)[0])
        up = transpose(body, 3, v)
        inst = [i for i, t in enumerate(body) if v.kind(t) == "INST"]
        self.assertTrue((up[inst] == body[inst]).all())


class TestLineupGrammar(unittest.TestCase):
    def test_untrained_model_obeys_lineup(self):
        import torch
        from spark_music.generate import generate
        from spark_music.model import Config, MusicLM
        if not torch.cuda.is_available():
            self.skipTest("generation uses CUDA autocast")
        v = Vocab(["X"], instruments=INSTRUMENTS)
        torch.manual_seed(0)
        model = MusicLM(Config(vocab=len(v), ctx=256, d=64, layers=2, heads=2)).to("cuda").eval()
        lineup = ["violin", "viola", "cello"]
        for seed in (1, 2):
            body = generate(model, v, "classical", "X", seconds=20, seed=seed, device="cuda",
                            style="ensemble", lineup=lineup)
            toks = [v.itos[t] for t in body]
            insts = {t[5:] for t in toks if t.startswith("INST_")}
            self.assertTrue(insts <= set(lineup), insts)
            cur, prev = None, None
            for t in toks:
                k = t.split("_")[0]
                if t == "BAR":
                    cur = None
                elif k == "INST":
                    self.assertNotEqual(t[5:], cur)
                    if prev == "DUR":  # same onset: instruments in score order
                        self.assertGreater(INSTRUMENTS.index(t[5:]), INSTRUMENTS.index(cur))
                    cur = t[5:]
                elif k == "PITCH":
                    self.assertIsNotNone(cur)
                prev = k


def smf(tracks, tpq=384, fmt=1) -> bytes:
    """Build a MIDI file from per-track lists of (delta, raw event bytes)."""
    def vl(n):
        out = [n & 0x7F]
        n >>= 7
        while n:
            out.insert(0, (n & 0x7F) | 0x80)
            n >>= 7
        return bytes(out)
    data = b"MThd" + struct.pack(">IHHH", 6, fmt, len(tracks), tpq)
    for evs in tracks:
        body = b"".join(vl(d) + e for d, e in evs) + b"\x00\xff\x2f\x00"
        data += b"MTrk" + struct.pack(">I", len(body)) + body
    return data


def meta(ty, payload):
    return bytes([0xFF, ty, len(payload)]) + payload


class TestMidiReader(unittest.TestCase):
    def build(self):
        q = 384
        control = [(0, meta(0x03, b"control track")), (0, meta(0x58, bytes([3, 2, 24, 8]))),
                   (0, meta(0x51, (500000).to_bytes(3, "big")))]
        # Violin: pickup of one quarter (D5), then a 3/4 bar of G5 half + B5 quarter,
        # the B written with running status and a note-on velocity 0 as note-off.
        vln = [(0, meta(0x03, b"violin")), (0, meta(0x59, bytes([1, 0]))), (0, bytes([0xC0, 40])),
               (0, bytes([0x90, 74, 80])), (q, bytes([0x80, 74, 0])),
               (0, bytes([0x90, 79, 80])), (2 * q, bytes([79, 0])),
               (0, bytes([83, 80])), (q, bytes([83, 0]))]
        for _ in range(3):  # three more bars of a dotted half A5
            vln += [(0, bytes([0x90, 81, 70])), (3 * q, bytes([0x80, 81, 0]))]
        cello = [(0, meta(0x03, b"cello")), (0, bytes([0xC1, 42])),
                 (q, bytes([0x91, 43, 80])), (3 * q, bytes([0x81, 43, 0])),
                 (0, bytes([0x99, 36, 100])), (q, bytes([0x89, 36, 0]))]  # drums: skipped
        return smf([control, vln, cello], tpq=q)

    def test_parse_with_pickup(self):
        s = parse_midi(self.build(), pickup=12)
        self.assertEqual(len(s.bars), 5)
        self.assertEqual((s.bars[0].num, s.bars[0].den, s.bars[0].key, s.bars[0].tempo), (3, 4, 7, 120.0))
        self.assertEqual([p["name"] for p in s.parts], ["violin", "cello"])
        self.assertEqual([p["program"] for p in s.parts], [40, 42])
        first = s.notes[0]
        self.assertEqual((first.bar, first.pos, first.pitch, first.dur, first.part), (0, 24, 74, 12, 0))
        bar1 = sorted((n.pos, n.pitch, n.dur, n.part) for n in s.notes if n.bar == 1)
        self.assertEqual(bar1, [(0, 43, 36, 1), (0, 79, 24, 0), (24, 83, 12, 0)])
        self.assertNotIn(36, [n.pitch for n in s.notes])
        self.assertEqual(s.dynamics, [])

    def test_parse_without_pickup_and_errors(self):
        from spark_music.score import ScoreError
        s = parse_midi(self.build())
        self.assertEqual(s.notes[0].pos, 0)
        with self.assertRaises(ScoreError):
            parse_midi(b"RIFF....")
        with self.assertRaises(ScoreError):
            parse_midi(self.build()[:60])

    def test_time_signature_change(self):
        q = 384
        control = [(0, meta(0x58, bytes([4, 2, 24, 8]))), (8 * q, meta(0x58, bytes([3, 2, 24, 8])))]
        notes = []
        for i in range(14):
            notes += [(0, bytes([0x90, 60, 80])), (q, bytes([0x80, 60, 0]))]
        s = parse_midi(smf([control, notes], tpq=q))
        self.assertEqual([(b.num, b.length) for b in s.bars], [(4, 48), (4, 48), (3, 36), (3, 36)])
        self.assertEqual([(n.bar, n.pos) for n in s.notes][8:11], [(2, 0), (2, 12), (2, 24)])


if __name__ == "__main__":
    unittest.main()
