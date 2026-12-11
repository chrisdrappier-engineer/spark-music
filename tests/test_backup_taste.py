import importlib.util
import io
import json
import shutil
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location("backup_taste", Path(__file__).parent.parent / "tools" / "backup_taste.py")
B = importlib.util.module_from_spec(spec)
spec.loader.exec_module(B)


class BackupTasteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.src = self.tmp / "taste"
        self.src.mkdir()
        self.log = self.src / "events.jsonl"
        self.dest = self.tmp / "bk"
        self.n = 0

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def add(self, k=1):
        with open(self.log, "a") as f:
            for _ in range(k):
                self.n += 1
                f.write(json.dumps({"type": "rating.point", "value": 3, "i": self.n}) + "\n")

    def run_tool(self, *args, stamp=None):
        out = io.StringIO()
        ctx = mock.patch.object(B.time, "strftime", return_value=stamp) if stamp else mock.patch.object(B, "NAME", B.NAME)
        with redirect_stdout(out), ctx:
            code = B.main(["--src", str(self.src), "--dest", str(self.dest), *args])
        return code, out.getvalue()

    def test_no_log_is_fine(self):
        self.assertEqual(self.run_tool()[0], 0)
        self.assertFalse(self.dest.exists())

    def test_copies_verifies_and_skips_unchanged(self):
        self.add(3)
        code, out = self.run_tool(stamp="20261209-010000")
        self.assertEqual(code, 0, out)
        snap = self.dest / "events-20261209-010000.jsonl"
        self.assertEqual(snap.read_bytes(), self.log.read_bytes())
        meta = json.loads(snap.with_suffix(".json").read_text())
        self.assertEqual((meta["events"], meta["unparseable_lines"]), (3, 0))
        self.assertEqual(oct(self.dest.stat().st_mode & 0o777), "0o700")
        code, out = self.run_tool(stamp="20261209-020000")
        self.assertIn("unchanged", out)
        self.assertEqual(len(B.snapshots(self.dest)), 1)
        self.assertEqual(self.run_tool("--check")[0], 0)

    def test_growth_and_pruning(self):
        for h in range(5):
            self.add()
            self.assertEqual(self.run_tool("--keep", "3", stamp=f"20261209-0{h}0000")[0], 0)
        snaps = B.snapshots(self.dest)
        self.assertEqual([s.name for s in snaps], [f"events-20261209-0{h}0000.jsonl" for h in (2, 3, 4)])
        self.assertEqual(len(list(self.dest.glob("events-*.json"))), 3)  # sidecars pruned too

    def test_rewritten_log_keeps_old_snapshot_and_fails(self):
        self.add(4)
        self.run_tool(stamp="20261209-010000")
        self.log.write_text(json.dumps({"type": "rating.point", "value": 1}) + "\n")  # shrunk
        code, out = self.run_tool(stamp="20261209-020000")
        self.assertEqual(code, 1)
        self.assertIn("PROBLEM", out)
        self.assertTrue((self.dest / "kept" / "events-20261209-010000.jsonl").exists())
        # rotation never removes the kept copy
        for h in range(3, 8):
            self.add()
            self.run_tool("--keep", "1", stamp=f"20261209-0{h}0000")
        self.assertTrue((self.dest / "kept" / "events-20261209-010000.jsonl").exists())

    def test_check_catches_corruption(self):
        self.add(2)
        self.run_tool(stamp="20261209-010000")
        snap = B.snapshots(self.dest)[-1]
        snap.write_text("tampered\n")
        code, out = self.run_tool("--check")
        self.assertEqual(code, 1, out)

    def test_torn_last_line_is_counted_not_fatal(self):
        self.add(2)
        with open(self.log, "a") as f:
            f.write('{"type": "rating.po')
        code, out = self.run_tool(stamp="20261209-010000")
        self.assertEqual(code, 0)
        self.assertIn("1 unparseable", out)


@unittest.skipUnless(shutil.which("rclone") or Path("~/.local/bin/rclone").expanduser().exists(), "rclone not installed")
class RemoteTest(BackupTasteTest):
    """--remote, against rclone's local backend (no network)."""

    def setUp(self):
        super().setUp()
        self.conf = self.tmp / "rclone.conf"
        self.conf.write_text("[fake]\ntype = local\n")
        self.remote = f"fake:{self.tmp / 'drive' / 'spark-music-taste'}"
        self.drive = self.tmp / "drive" / "spark-music-taste"

    def up(self, stamp):
        return self.run_tool("--remote", self.remote, "--rclone-config", str(self.conf), stamp=stamp)

    def test_upload_verify_and_skip(self):
        self.add(3)
        with mock.patch.object(B.time, "strftime", return_value="20261209-010000"):
            code, out = self.run_tool("--remote", self.remote, "--rclone-config", str(self.conf))
        self.assertEqual(code, 0, out)
        self.assertIn("verified", out)
        self.assertEqual((self.drive / "events.jsonl").read_bytes(), self.log.read_bytes())
        self.assertEqual((self.drive / "daily" / "events-20261209-010000.jsonl").read_bytes(), self.log.read_bytes())
        code, out = self.run_tool("--remote", self.remote, "--rclone-config", str(self.conf))
        self.assertEqual(code, 0, out)
        self.assertIn("unchanged", out)
        self.add()
        code, out = self.run_tool("--remote", self.remote, "--rclone-config", str(self.conf))
        self.assertIn("verified", out)
        self.assertEqual((self.drive / "events.jsonl").read_bytes(), self.log.read_bytes())

    def test_missing_config_fails_loudly_but_local_backup_still_made(self):
        self.add()
        code, out = self.run_tool("--remote", self.remote, "--rclone-config", str(self.tmp / "nope.conf"))
        self.assertEqual(code, 1)
        self.assertIn("no rclone config", out)
        self.assertEqual(len(B.snapshots(self.dest)), 1)

    def test_failed_daily_upload_retries_without_advancing_latest(self):
        self.add(3)
        rclone = B.rclone

        def fail_daily(binary, config, *args):
            if args[0] == "copyto" and "/daily/" in args[-1]:
                raise RuntimeError("simulated daily upload failure")
            return rclone(binary, config, *args)

        with mock.patch.object(B, "rclone", side_effect=fail_daily):
            code, out = self.up("20261209-010000")
        self.assertEqual(code, 1, out)
        self.assertFalse((self.drive / "events.jsonl").exists())
        code, out = self.up("20261209-020000")
        self.assertEqual(code, 0, out)
        self.assertEqual((self.drive / "events.jsonl").read_bytes(), self.log.read_bytes())
        self.assertEqual((self.drive / "daily" / "events-20261209-020000.jsonl").read_bytes(),
                         self.log.read_bytes())

    def test_bad_remote_fails(self):
        self.add()
        code, out = self.run_tool("--remote", "nosuchremote:x", "--rclone-config", str(self.conf))
        self.assertEqual(code, 1)
        self.assertIn("upload failed", out)


if __name__ == "__main__":
    unittest.main()
