import http.client
import json
import shutil
import struct
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

from spark_music import web as W
from spark_music.taste import NOTE_MAX, TasteLog


def tiny_wav(n: int = 2000) -> bytes:
    """A valid mono 16-bit WAV of silence."""
    data = b"\0\0" * n
    return (b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt "
            + struct.pack("<IHHIIHH", 16, 1, 1, 8000, 16000, 2, 16)
            + b"data" + struct.pack("<I", len(data)) + data)


def fake_piece(root: Path, name: str, **meta) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "mix.wav").write_bytes(tiny_wav())
    base = {"title": name, "created": "2026-12-08T10:00:00", "order": 1, "seconds": 12, "bars": 8,
            "summary": "E major · 4/4", "stats": {"best_key": "C# minor", "scale_consistency": 0.9},
            "model": {"name": "piano-v2", "checkpoint": "best.pt"},
            "conditioning": {"era": "romantic", "composer": "chopin"}}
    base.update(meta)
    (d / "meta.json").write_text(json.dumps(base))
    (d / "sections.json").write_text(json.dumps([{"from": 1, "to": 8, "start_sec": 0, "end_sec": 12}]))
    return d


class KeyTest(unittest.TestCase):
    def test_key_set(self):
        self.assertEqual(W.key_set("C major"), W.key_set("A minor"))
        self.assertEqual(W.key_set("E major"), W.key_set("C# minor"))
        self.assertNotEqual(W.key_set("E major"), W.key_set("A major"))
        self.assertEqual(bin(W.key_set("Bb major")).count("1"), 7)
        for bad in ("", "H major", "C dorian", None, "E"):
            self.assertIsNone(W.key_set(bad))

    def test_key_check(self):
        self.assertIsNone(W.key_check("E major", {"best_key": "C# minor"}))
        self.assertIsNone(W.key_check("E major", {"best_key": "E major"}))
        self.assertIsNone(W.key_check("E major", {}))
        self.assertIsNone(W.key_check("", {"best_key": "A major"}))
        kc = W.key_check("E major", {"best_key": "A major", "scale_consistency": 0.81})
        self.assertEqual(kc, {"written": "E major", "fits": "A major", "share": 0.81})


class BatchTest(unittest.TestCase):
    def test_lineup(self):
        self.assertEqual(W.lineup_of({}), "Solo piano")
        self.assertEqual(W.lineup_of({"conditioning": {"lineup": ["piano"]}}), "Solo piano")
        self.assertEqual(W.lineup_of({"title": "No. 14 · String quartet · C major, 4/4",
                                      "conditioning": {"lineup": ["violin", "viola", "cello"]}}), "String quartet")
        self.assertEqual(W.lineup_of({"title": "No. 3",
                                      "conditioning": {"lineup": ["piano", "violin"]}}), "Piano, violin")

    def test_batch_field_wins(self):
        b = W.batch_of({"batch": 3, "note": "Batch 9: x", "model": {"name": "m"}})
        self.assertEqual(b, {"key": "m|3", "label": "Batch 3", "model": "m"})

    def test_batch_from_note(self):
        b = W.batch_of({"note": "batch 12 — longer pieces", "model": {"name": "m"}})
        self.assertEqual((b["key"], b["label"]), ("m|12", "Batch 12"))

    def test_no_batch_uses_day(self):
        b = W.batch_of({"created": "2026-12-01T09:00:00"})
        self.assertEqual(b, {"key": "?|2026-12-01", "label": "2026-12-01", "model": "?"})
        self.assertEqual(W.batch_of({})["label"], "Unbatched")


class TasteLogTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "renders"
        fake_piece(self.root, "p1", model={"name": "piano-v2", "checkpoint": "best.pt", "step": 6000},
                   sampling={"seed": 42})
        (self.root / "p1" / "piece.mid").write_bytes(b"MThd fake")
        self.log = TasteLog(self.tmp / "taste")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def ev(self, *events, session="s_test1"):
        return self.log.validate({"session": session, "events": list(events)}, self.root, "pv1")

    def test_rating_and_note_fold(self):
        self.assertEqual(self.log.opinions(), {})  # no log yet
        self.log.append(self.ev({"type": "session.start", "device": "UA"},
                                {"type": "rating.point", "piece": "p1", "value": 4},
                                {"type": "note.set", "piece": "p1", "text": "  nice cadence  "}))
        self.assertEqual(self.log.opinion("p1")["rating"], 4)
        self.assertEqual(self.log.opinion("p1")["note"], "nice cadence")
        self.log.append(self.ev({"type": "rating.point", "piece": "p1", "value": 2}))
        self.assertEqual(self.log.opinion("p1")["rating"], 2)
        self.log.append(self.ev({"type": "rating.clear", "piece": "p1"}))
        self.assertEqual(self.log.opinion("p1")["rating"], 0)
        self.assertEqual(self.log.opinion("p1")["note"], "nice cadence")
        self.assertEqual(self.log.opinion("nope"), {"rating": 0, "note": "", "updated": None})

    def test_events_are_append_only_and_carry_ref(self):
        self.log.append(self.ev({"type": "session.start", "device": "UA"}))
        self.log.append(self.ev({"type": "rating.point", "piece": "p1", "value": 5}))
        lines = self.log.path.read_text().splitlines()
        self.assertEqual(len(lines), 2)
        start, rating = (json.loads(x) for x in lines)
        self.assertEqual((start["type"], start["page"], start["session"]), ("session.start", "pv1", "s_test1"))
        self.assertEqual((rating["level"], rating["dimension"], rating["scale"]), ("piece", "overall", "stars5"))
        ref = rating["ref"]
        self.assertEqual((ref["checkpoint"], ref["seed"], ref["step"]), ("best.pt", 42, 6000))
        self.assertEqual(len(ref["midi_sha1"]), 40)
        self.assertEqual(ref["title"], "p1")

    def test_playback(self):
        evs = self.ev({"type": "playback", "piece": "p1", "event": "seek", "at": 30.5, "from": 10, "take": "upright_kw"},
                      {"type": "playback", "piece": "p1", "event": "skip", "at": 31, "duration": 92.5},
                      {"type": "playback", "piece": "p1", "event": "pause", "at": 3})
        self.assertEqual((evs[0]["from"], evs[0]["take"]), (10.0, "upright_kw"))
        self.assertNotIn("ref", evs[0])     # seeks and pauses are frequent: no ref
        self.assertEqual(evs[1]["duration"], 92.5)
        self.assertIn("ref", evs[1])        # a skip is a judgement: keep what made the piece
        self.log.append(evs)
        self.assertEqual(self.log.opinion("p1")["rating"], 0)

    def test_rejects(self):
        (self.tmp / "x").mkdir()
        (self.tmp / "x" / "mix.wav").write_bytes(b"")
        bad_events = [
            *({"type": "rating.point", "piece": pid, "value": 3} for pid in ("nope", "", "..", "../x", "p1/..", "/etc", None)),
            *({"type": "rating.point", "piece": "p1", "value": v} for v in (6, 0, -1, True, 2.5, "3", None)),
            {"type": "rating.point", "piece": "p1", "value": 3, "level": "bar"},
            {"type": "rating.point", "piece": "p1", "value": 3, "level": "galaxy"},
            {"type": "rating.point", "piece": "p1", "value": 3, "dimension": "vibes"},
            *({"type": "note.set", "piece": "p1", "text": t} for t in (None, 3, ["a"])),
            {"type": "playback", "piece": "p1", "event": "dance", "at": 1},
            {"type": "playback", "piece": "p1", "event": "seek", "at": -1},
            {"type": "playback", "piece": "p1", "event": "seek", "at": "1"},
            {"type": "made.up", "piece": "p1"},
            "not an object",
        ]
        for e in bad_events:
            with self.assertRaises(ValueError, msg=repr(e)):
                self.ev(e)
        for body in ([1], {"session": "s_ok1", "events": []}, {"session": "bad id!", "events": [{"type": "session.start"}]},
                     {"session": "s_ok1", "events": [{"type": "session.start"}] * 201}, {"events": [{"type": "session.start"}]}):
            with self.assertRaises(ValueError, msg=repr(body)[:80]):
                self.log.validate(body, self.root)
        self.assertFalse(self.log.path.exists())

    def test_long_note_truncated(self):
        e, = self.ev({"type": "note.set", "piece": "p1", "text": "a" * (NOTE_MAX + 500)})
        self.assertEqual(len(e["text"]), NOTE_MAX)

    def test_torn_line_is_skipped(self):
        self.log.append(self.ev({"type": "rating.point", "piece": "p1", "value": 3}))
        with open(self.log.path, "a") as f:
            f.write('{"type": "rating.point", "piece": "p1", "val')  # a write cut short
        self.assertEqual(self.log.opinion("p1")["rating"], 3)

    def test_list_renders(self):
        fake_piece(self.root, "p2", order=2, batch=5)
        (self.root / "empty").mkdir()            # no mix.wav: skipped
        bad = self.root / "bad"
        bad.mkdir()
        (bad / "mix.wav").write_bytes(tiny_wav())
        (bad / "meta.json").write_text("{broken")  # unreadable meta: skipped, not fatal
        self.log.append(self.ev({"type": "rating.point", "piece": "p2", "value": 5},
                                {"type": "note.set", "piece": "p2", "text": "best so far"}))
        rs = W.list_renders(self.root, self.log)
        self.assertEqual([r["id"] for r in rs], ["p1", "p2"])
        by = {r["id"]: r for r in rs}
        self.assertEqual(by["p2"]["opinion"]["rating"], 5)
        self.assertEqual(by["p2"]["opinion"]["note"], "best so far")
        self.assertEqual(by["p1"]["opinion"], {"rating": 0, "note": "", "updated": None})
        self.assertEqual(by["p2"]["batch"]["label"], "Batch 5")
        self.assertIsNone(by["p1"]["key_check"])  # E major vs C# minor: relative keys
        self.assertEqual(by["p1"]["composer"], "chopin")
        self.assertTrue(by["p1"]["files"]["mix"].startswith("/files/p1/mix.wav?v="))
        self.assertEqual(W.list_renders(self.tmp / "missing"), [])
        self.assertEqual(W.list_renders(self.root)[0]["opinion"]["rating"], 0)  # no log given


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.root = cls.tmp / "renders"
        fake_piece(cls.root, "p1")
        fake_piece(cls.root, "p2", order=2,
                   stats={"best_key": "A major", "scale_consistency": 0.8})
        cls.log = TasteLog(cls.tmp / "taste")
        handler = W.make_handler(cls.root, cls.log)
        handler.log_message = lambda *a: None
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        shutil.rmtree(cls.tmp)

    def req(self, method, path, body=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request(method, path, body=body, headers=headers or {})
        r = c.getresponse()
        data = r.read()
        c.close()
        return r, data

    def post(self, obj, ctype="application/json"):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        return self.req("POST", "/api/events", raw, {"Content-Type": ctype})

    def test_page(self):
        r, body = self.req("GET", "/")
        self.assertEqual(r.status, 200)
        page = body.decode()
        self.assertIn('<link rel="manifest"', page)
        self.assertNotIn("/*INITIAL*/null", page)
        self.assertNotIn("__VERSION__", page)
        self.assertIn(W.PAGE_VERSION, page)
        self.assertIn('"id": "p1"', page)
        self.assertIn(f"sm_page={W.PAGE_VERSION}", r.getheader("Set-Cookie"))
        r, _ = self.req("GET", "/", headers={"Cookie": f"sm_page={W.PAGE_VERSION}"})
        self.assertIsNone(r.getheader("Clear-Site-Data"))

    def test_api_renders(self):
        r, body = self.req("GET", "/api/renders")
        rs = {x["id"]: x for x in json.loads(body)}
        self.assertEqual(set(rs), {"p1", "p2"})
        self.assertEqual(rs["p2"]["key_check"]["fits"], "A major")

    def test_pwa_files(self):
        r, body = self.req("GET", "/manifest.webmanifest")
        self.assertEqual(r.status, 200)
        self.assertEqual(r.getheader("Content-Type"), "application/manifest+json")
        m = json.loads(body)
        self.assertEqual(m["display"], "standalone")
        for icon in m["icons"]:
            ri, png = self.req("GET", icon["src"])
            self.assertEqual(ri.status, 200, icon["src"])
            self.assertTrue(png.startswith(b"\x89PNG"))
        r, body = self.req("GET", "/sw.js")
        self.assertEqual(r.status, 200)
        self.assertIn("javascript", r.getheader("Content-Type"))
        self.assertEqual(r.getheader("Cache-Control"), "no-cache")
        self.assertIn(f"spark-music-{W.PAGE_VERSION}", body.decode())
        self.assertNotIn("__VERSION__", body.decode())
        r, _ = self.req("GET", "/apple-touch-icon.png")
        self.assertEqual(r.status, 200)
        r, png = self.req("GET", "/favicon.ico")
        self.assertEqual((r.status, png[:4]), (200, b"\x89PNG"))
        r, _ = self.req("GET", "/index.htm")
        self.assertEqual(r.status, 404)

    def test_events_post(self):
        r, body = self.post({"session": "s_http1", "events": [
            {"type": "session.start", "device": "test"},
            {"type": "rating.point", "piece": "p1", "value": 3},
            {"type": "note.set", "piece": "p1", "text": "ok"},
            {"type": "playback", "piece": "p1", "event": "play", "at": 0}]})
        self.assertEqual(r.status, 200, body)
        out = json.loads(body)
        self.assertEqual(out["saved"], 4)
        self.assertEqual((out["opinions"]["p1"]["rating"], out["opinions"]["p1"]["note"]), (3, "ok"))
        self.assertFalse((self.root / "p1" / "opinion.json").exists())
        _, body = self.req("GET", "/api/renders")
        self.assertEqual({x["id"]: x for x in json.loads(body)}["p1"]["opinion"]["rating"], 3)
        # sendBeacon posts text/plain
        r, _ = self.post({"session": "s_http1", "events": [{"type": "rating.clear", "piece": "p1"}]}, "text/plain")
        self.assertEqual(r.status, 200)
        self.assertEqual(self.log.opinion("p1")["rating"], 0)
        before = self.log.path.read_text()
        for bad in ({"session": "s_http1", "events": [{"type": "rating.point", "piece": "p1", "value": 6}]},
                    {"session": "s_http1", "events": [{"type": "rating.point", "piece": "../x", "value": 1}]},
                    # one bad event refuses the whole batch
                    {"session": "s_http1", "events": [{"type": "rating.point", "piece": "p1", "value": 2},
                                                      {"type": "note.set", "piece": "p1", "text": 4}]},
                    [1, 2], b"{nope"):
            r, body = self.post(bad)
            self.assertEqual(r.status, 400, bad)
            self.assertIn("error", json.loads(body))
        self.assertEqual(self.log.path.read_text(), before)
        r, _ = self.req("POST", "/api/opinion", b"{}")
        self.assertEqual(r.status, 410)
        r, _ = self.req("POST", "/api/other", b"{}")
        self.assertEqual(r.status, 404)

    def test_range(self):
        _, body = self.req("GET", "/api/renders")
        url = json.loads(body)[0]["files"]["mix"]
        r, full = self.req("GET", url)
        self.assertEqual(r.status, 200)
        self.assertIn("immutable", r.getheader("Cache-Control"))
        r, part = self.req("GET", url, headers={"Range": "bytes=0-99"})
        self.assertEqual(r.status, 206)
        self.assertEqual(part, full[:100])
        self.assertEqual(r.getheader("Content-Range"), f"bytes 0-99/{len(full)}")
        r, tail = self.req("GET", url, headers={"Range": "bytes=-10"})
        self.assertEqual((r.status, tail), (206, full[-10:]))
        r, _ = self.req("GET", url, headers={"Range": f"bytes={len(full) + 5}-"})
        self.assertEqual(r.status, 416)

    def test_file_traversal(self):
        (self.tmp / "secret.txt").write_text("no")
        for p in ("/files/../secret.txt", "/files/%2e%2e/secret.txt", "/files/p1/../../secret.txt"):
            r, _ = self.req("GET", p)
            self.assertEqual(r.status, 404, p)


if __name__ == "__main__":
    unittest.main()
