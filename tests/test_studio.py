"""The studio (compose bar by bar) without torch: a fake bar writer and silent clips."""
import http.client
import json
import shutil
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from spark_music import studio as ST
from spark_music import web as W
from spark_music.taste import TasteLog
from spark_music.tokens import Vocab

from tests.test_web import tiny_wav

V = Vocab(["Wolfgang_Amadeus_Mozart"], instruments=["piano"])


def bar(*onsets):
    """Tokens for one bar: onsets are (pos, [pitches], dur)."""
    out = []
    for pos, pitches, dur in onsets:
        out += [V[f"POS_{pos}"]] + ([V["INST_piano"]] if not out else [])
        for p in pitches:
            out += [V[f"PITCH_{p}"], V[f"DUR_{dur}"]]
    return out


C_CHORD = bar((0, [48, 64, 67], 24), (24, [36, 64, 67, 72], 24))     # C major throughout, C in the bass and on top
G_CHORD = bar((0, [43, 59, 62], 24), (24, [43, 62, 67, 71], 24))     # G major throughout, G in the bass
F_BASS = bar((0, [48, 64], 24), (24, [41, 57, 65], 24))              # ends with F in the bass (IV)
A_MINOR = bar((0, [43, 59, 62], 24), (24, [45, 60, 64, 69], 24))     # V then vi: a deceptive close in C


class FakeWriter:
    def __init__(self):
        self.v, self.ck, self.calls = V, {"step": 1, "val_loss": 1.0}, []
        self.queue = [G_CHORD, C_CHORD, F_BASS, C_CHORD, G_CHORD, F_BASS]

    def bars(self, prefix, body, head, n, seed):
        self.calls.append({"prefix": prefix, "body": body, "head": head, "n": n})
        return [self.queue[i % len(self.queue)] for i in range(n)]


class RoleFitTest(unittest.TestCase):
    def fit(self, check, toks, key=0):
        return ST.role_fit(check, ST.bar_notes(V.itos, toks), key)

    def test_cadences(self):
        self.assertEqual(self.fit("full_cadence", C_CHORD), 1.0)
        self.assertEqual(self.fit("half_cadence", G_CHORD), 1.0)
        self.assertEqual(self.fit("half_cadence", C_CHORD), 0.0)
        self.assertLess(self.fit("full_cadence", G_CHORD), 0.3)

    def test_other_checks(self):
        self.assertEqual(self.fit("opening", C_CHORD), 1.0)
        self.assertGreaterEqual(self.fit("approach", F_BASS), 0.6)
        self.assertIsNone(self.fit("none", C_CHORD))
        self.assertIsNone(self.fit("full_cadence", []))

    def test_minor_key(self):
        a_minor = bar((0, [45, 60, 64], 48))                         # A C E, A in the bass
        self.assertEqual(self.fit("full_cadence", a_minor, key=9 + 12), 0.8)  # top note E, not A

    def test_rank(self):
        cands = [{"sig": 1, "fit": 0.2}, {"sig": 2, "fit": 0.9}, {"sig": 1, "fit": 0.2},
                 {"sig": 3, "fit": 0.5}, {"sig": 0, "fit": 1.0}]
        self.assertEqual([c["sig"] for c in ST.rank(cands, "full_cadence", None, 4)], [2, 3, 1])
        self.assertEqual([c["sig"] for c in ST.rank(cands, "none", None, 4)], [1, 2, 3])
        self.assertEqual([c["sig"] for c in ST.rank(cands, "none", 2, 4)], [1, 3])   # no copy of the last bar
        self.assertEqual([c["sig"] for c in ST.rank(cands[:1], "none", 1, 4)], [1])  # unless nothing else is left

    def test_roles_data(self):
        for frame in ST.ROLES["frames"].values():
            for role in frame["slots"]:
                self.assertIn(role, ST.ROLES["roles"])
        for r in ST.ROLES["roles"].values():
            self.assertIn(r["fit"], ("none", "opening", "half_cadence", "approach", "full_cadence", "deceptive"))
        for r in ST.ROLES["write_extra"]:
            self.assertTrue(ST.ROLES["roles"][r].get("extra"))

    def test_deceptive(self):
        self.assertEqual(self.fit("deceptive", A_MINOR), 1.0)
        self.assertEqual(self.fit("deceptive", C_CHORD), 0.0)
        self.assertGreater(self.fit("deceptive", bar((0, [44, 60, 63], 48)), key=12), 0.9)   # Ab in C minor


class StudioTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.log = TasteLog(self.tmp / "taste")
        self.writer = FakeWriter()
        self.st = ST.Studio(self.tmp / "renders", self.log, ckpt=str(self.tmp / "none.pt"), writer=self.writer)
        self.st._render_clip = lambda w, prefix, head, ctx, cand, d, path, first: (path.write_bytes(tiny_wav()), 1.5)[1]

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def events(self):
        return list(self.log.events())

    def test_flow(self):
        d = self.st.new({"tonic": "C", "mode": "major", "metre": "3/4", "tempo": 100,
                         "composer": "Wolfgang_Amadeus_Mozart"})
        v = self.st.candidates(d["id"], "s1234")
        self.assertEqual(v["pending"]["slot"], 1)
        self.assertEqual(self.writer.calls[0]["head"], [V["TS_3/4"], V["KEY_0"], V[f"TEMPO_{Vocab.tempo_bin(100)}"]])
        cands = v["pending"]["candidates"]
        self.assertEqual(len(cands), 3)           # 12 written, 3 distinct
        self.assertEqual(cands[0]["fit"], 1.0)    # the C chord ranks first for an opening
        self.assertTrue((self.tmp / "renders" / "_studio" / d["id"] / cands[0]["url"].split("/")[-1].split("?")[0]).is_file())
        v = self.st.choose(d["id"], 0, "s1234", heard=[0, 2, 9])
        self.assertEqual(v["next"], 2)
        self.assertIsNone(v["pending"])
        e = self.events()[-1]
        self.assertEqual((e["type"], e["verdict"], e["chosen"], e["heard"], e["role"]), ("bar.choice", "pick", 0, [0, 2], "opening"))
        self.assertEqual(len(e["candidates"]), 3)
        self.assertEqual(e["candidates"][0]["tokens"], C_CHORD)
        # Second bar: the head is not repeated, and the context carries the first bar.
        self.st.candidates(d["id"], "s1234")
        self.assertEqual(self.writer.calls[1]["head"], [])
        self.assertEqual(self.writer.calls[1]["body"], [V["BAR"]] + self.writer.calls[0]["head"] + C_CHORD)
        # None of these: logged, and a new round comes back.
        v = self.st.choose(d["id"], None, "s1234")
        self.assertEqual(v["pending"]["round"], 3)
        self.assertEqual(self.events()[-1]["verdict"], "none")
        # Asking again without answering logs the round as skipped.
        self.st.candidates(d["id"], "s1234")
        self.assertEqual(self.events()[-1]["verdict"], "skipped")
        # Repeat and undo.
        v = self.st.edit(d["id"], "repeat", "s1234", bar=1)
        self.assertEqual(v["slots"][1]["source"], "repeat of bar 1")
        v = self.st.edit(d["id"], "undo", "s1234")
        self.assertEqual(v["next"], 2)
        with self.assertRaises(ValueError):
            self.st.edit(d["id"], "repeat", "s1234", bar=5)
        self.assertEqual([x["id"] for x in self.st.drafts()], [d["id"]])

    def test_extra_bars(self):
        d = self.st.new({"tonic": "C"})
        did = d["id"]
        for _ in range(4):
            self.st.candidates(did, "s1234")
            v = self.st.choose(did, 0, "s1234")
        self.assertEqual([s["role"] for s in v["slots"][:5]], ["opening", "incision", "continuation", "half_cadence", "answer"])
        # Extend after the half cadence: two extra bars (an appendix), the frame waits.
        v = self.st.edit(did, "extend", "s1234", bar=2)
        self.assertEqual([s["role"] for s in v["slots"][4:7]], ["appendix", "appendix", "answer"])
        self.assertEqual(v["slots"][5]["source"], "repeat of bar 4")
        self.assertTrue(v["slots"][4]["extra"])
        self.assertEqual(len(v["slots"]), 10)       # 6 bars, then the 4 slots left in the frame
        # An extension in mid-phrase.
        self.st.candidates(did, "s1234"); self.st.choose(did, 0, "s1234")   # answer
        v = self.st.edit(did, "extend", "s1234", bar=1)
        self.assertEqual(v["slots"][7]["role"], "extension")
        self.assertEqual(v["slots"][8]["role"], "incision")
        # Write a deceptive close instead: ranked by its own check; "none" keeps the role.
        v = self.st.candidates(did, "s1234", extra="deceptive")
        self.assertEqual(v["pending"]["role"], "deceptive")
        v = self.st.choose(did, None, "s1234")
        self.assertEqual(v["pending"]["role"], "deceptive")
        v = self.st.choose(did, 0, "s1234")
        self.assertEqual(v["slots"][8]["role"], "deceptive")
        e = self.events()[-1]
        self.assertTrue(e["extra"])
        self.assertEqual(e["role"], "deceptive")
        # The deceptive close rewinds one slot: incision was due, so the answer comes back.
        self.assertEqual(v["slots"][9]["role"], "answer")
        with self.assertRaises(ValueError):
            self.st.candidates(did, "s1234", extra="opening")
        d2 = self.st.new({})
        self.st.candidates(d2["id"], "s1234"); self.st.choose(d2["id"], 0, "s1234")
        with self.assertRaises(ValueError):
            self.st.edit(d2["id"], "extend", "s1234", bar=1)   # not the first bar

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            self.st.load("../../etc")
        with self.assertRaises(ValueError):
            self.st.load("20261210-1200-abcdef")
        d = self.st.new({"tonic": "H", "metre": "7/9", "tempo": 999, "composer": "<b>"})
        self.assertEqual((d["settings"]["tonic"], d["settings"]["metre"], d["settings"]["tempo"], d["settings"]["composer"]),
                         ("C", "4/4", 96, None))
        with self.assertRaises(ValueError):
            self.st.choose(d["id"], 0, "s1234")   # nothing pending
        self.st.candidates(d["id"], "s1234")
        with self.assertRaises(ValueError):
            self.st.choose(d["id"], 7, "s1234")

    def test_no_model(self):
        st = ST.Studio(self.tmp / "renders", self.log, ckpt=str(self.tmp / "none.pt"))
        d = st.new({})
        with self.assertRaises(RuntimeError):
            st.candidates(d["id"], "s1234")
        self.assertFalse(st.options()["available"])


class StudioHttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        log = TasteLog(self.tmp / "taste")
        st = ST.Studio(self.tmp / "renders", log, ckpt=str(self.tmp / "none.pt"), writer=FakeWriter())
        st._render_clip = lambda w, prefix, head, ctx, cand, d, path, first: (path.write_bytes(tiny_wav()), 1.5)[1]
        handler = W.make_handler(self.tmp / "renders", log, st)
        handler.log_message = lambda *a: None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        shutil.rmtree(self.tmp)

    def post(self, action, body):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        c.request("POST", "/api/studio/" + action, json.dumps(body), {"Content-Type": "application/json"})
        r = c.getresponse()
        out = (r.status, json.loads(r.read()))
        c.close()
        return out

    def get(self, path):
        c = http.client.HTTPConnection("127.0.0.1", self.httpd.server_address[1], timeout=10)
        c.request("GET", path)
        r = c.getresponse()
        out = (r.status, r.read())
        c.close()
        return out

    def test_round_trip(self):
        code, v = self.post("new", {"session": "s1234", "settings": {"tonic": "D", "mode": "minor"}})
        self.assertEqual(code, 200)
        code, v = self.post("candidates", {"session": "s1234", "draft": v["id"]})
        self.assertEqual(code, 200)
        code, wav = self.get(v["pending"]["candidates"][0]["url"])
        self.assertEqual((code, wav[:4]), (200, b"RIFF"))
        code, v2 = self.post("choose", {"session": "s1234", "draft": v["id"], "pick": 0})
        self.assertEqual((code, v2["next"]), (200, 2))
        code, got = self.get("/api/studio/draft?id=" + v["id"])
        self.assertEqual(json.loads(got)["next"], 2)
        code, page = self.get("/api/renders")
        self.assertEqual(json.loads(page), [])       # drafts don't show up as pieces

    def test_errors(self):
        self.assertEqual(self.post("new", {"session": "x"})[0], 400)
        self.assertEqual(self.post("candidates", {"session": "s1234", "draft": "nope"})[0], 400)
        self.assertEqual(self.post("bogus", {"session": "s1234"})[0], 404)
        self.assertEqual(self.get("/api/studio/draft?id=../x")[0], 404)


if __name__ == "__main__":
    unittest.main()
