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


class OpinionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "renders"
        fake_piece(self.root, "p1")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_round_trip(self):
        o = W.write_opinion(self.root, "p1", 4, "  nice cadence  ")
        self.assertEqual((o["rating"], o["note"]), (4, "nice cadence"))
        self.assertEqual(W.read_opinion(self.root / "p1")["rating"], 4)
        self.assertFalse((self.root / "p1" / "opinion.json.tmp").exists())
        W.write_opinion(self.root, "p1", 0, "")
        self.assertEqual(W.read_opinion(self.root / "p1")["rating"], 0)

    def test_missing_or_corrupt_opinion(self):
        self.assertEqual(W.read_opinion(self.root / "p1"), {"rating": 0, "note": ""})
        (self.root / "p1" / "opinion.json").write_text("{not json")
        self.assertEqual(W.read_opinion(self.root / "p1")["rating"], 0)
        (self.root / "p1" / "opinion.json").write_text('{"rating": "lots", "note": 5}')
        self.assertEqual(W.read_opinion(self.root / "p1"), {"rating": 0, "note": "5", "updated": None})

    def test_rejects(self):
        (self.tmp / "x").mkdir()
        (self.tmp / "x" / "mix.wav").write_bytes(b"")
        for rid in ("nope", "", "..", "../x", "p1/..", "/etc", "p1/../../x"):
            with self.assertRaises(ValueError, msg=rid):
                W.write_opinion(self.root, rid, 3, "")
        self.assertFalse((self.tmp / "x" / "opinion.json").exists())
        for rating in (6, -1, True, 2.5, "3", None):
            with self.assertRaises(ValueError, msg=repr(rating)):
                W.write_opinion(self.root, "p1", rating, "")
        for note in (None, 3, ["a"]):
            with self.assertRaises(ValueError):
                W.write_opinion(self.root, "p1", 3, note)
        self.assertFalse((self.root / "p1" / "opinion.json").exists())

    def test_long_note_truncated(self):
        o = W.write_opinion(self.root, "p1", 2, "a" * (W.NOTE_MAX + 500))
        self.assertEqual(len(o["note"]), W.NOTE_MAX)

    def test_list_renders(self):
        fake_piece(self.root, "p2", order=2, batch=5)
        (self.root / "empty").mkdir()            # no mix.wav: skipped
        bad = self.root / "bad"
        bad.mkdir()
        (bad / "mix.wav").write_bytes(tiny_wav())
        (bad / "meta.json").write_text("{broken")  # unreadable meta: skipped, not fatal
        W.write_opinion(self.root, "p2", 5, "best so far")
        rs = W.list_renders(self.root)
        self.assertEqual([r["id"] for r in rs], ["p1", "p2"])
        by = {r["id"]: r for r in rs}
        self.assertEqual(by["p2"]["opinion"]["rating"], 5)
        self.assertEqual(by["p2"]["opinion"]["note"], "best so far")
        self.assertEqual(by["p1"]["opinion"], {"rating": 0, "note": ""})
        self.assertEqual(by["p2"]["batch"]["label"], "Batch 5")
        self.assertIsNone(by["p1"]["key_check"])  # E major vs C# minor: relative keys
        self.assertEqual(by["p1"]["composer"], "chopin")
        self.assertTrue(by["p1"]["files"]["mix"].startswith("/files/p1/mix.wav?v="))
        self.assertEqual(W.list_renders(self.tmp / "missing"), [])


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        cls.root = cls.tmp / "renders"
        fake_piece(cls.root, "p1")
        fake_piece(cls.root, "p2", order=2,
                   stats={"best_key": "A major", "scale_consistency": 0.8})
        handler = W.make_handler(cls.root)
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

    def post(self, obj):
        raw = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        return self.req("POST", "/api/opinion", raw, {"Content-Type": "application/json"})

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

    def test_opinion_post(self):
        r, body = self.post({"id": "p1", "rating": 3, "note": "ok"})
        self.assertEqual(r.status, 200, body)
        self.assertEqual(json.loads(body)["rating"], 3)
        saved = json.loads((self.root / "p1" / "opinion.json").read_text())
        self.assertEqual((saved["rating"], saved["note"]), (3, "ok"))
        _, body = self.req("GET", "/api/renders")
        self.assertEqual({x["id"]: x for x in json.loads(body)}["p1"]["opinion"]["rating"], 3)
        for bad in ({"id": "p1", "rating": 6}, {"id": "../x", "rating": 1}, {"id": "p1", "rating": True},
                    {"id": "p1", "note": 4}, [1, 2], b"{nope"):
            r, body = self.post(bad)
            self.assertEqual(r.status, 400, bad)
            self.assertIn("error", json.loads(body))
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
