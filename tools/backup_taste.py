"""Back up the taste event log (data/taste/events.jsonl), verified, outside the repo.

    .venv/bin/python tools/backup_taste.py [--src data/taste] [--dest ~/backups/spark-music-taste] [--keep 48]
    .venv/bin/python tools/backup_taste.py --check      # verify the newest backup, copy nothing

Run hourly by deploy/systemd/spark-music-taste-backup.timer. Standard library only.

The log is append-only, so each backup should be a prefix of the next one.
Every run does the following:
  - copies the log only if it changed since the newest snapshot;
  - checks the copy byte-for-byte against the source and that every line parses;
  - checks the new copy starts with the previous snapshot's bytes. If not
    (the log shrank or was rewritten), it keeps that older snapshot forever,
    under kept/, and exits non-zero so the failure shows in systemd;
  - prunes to the newest --keep snapshots. Under append-only growth the newest
    holds everything, so the older ones guard against a bad write.
Extra destinations (another disk, a synced folder) can be added with
--dest more than once.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
import time
from pathlib import Path

NAME = "events.jsonl"


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def count_lines(path: Path) -> tuple[int, int]:
    """(events, unparseable lines). A torn final line is tolerated by readers, so only count it."""
    good = bad = 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                json.loads(line)
                good += 1
            except ValueError:
                bad += 1
    return good, bad


def is_prefix(old: Path, new: Path) -> bool:
    n = old.stat().st_size
    if new.stat().st_size < n:
        return False
    with open(old, "rb") as a, open(new, "rb") as b:
        while True:
            x = a.read(1 << 20)
            if not x:
                return True
            if b.read(len(x)) != x:
                return False


def snapshots(dest: Path) -> list[Path]:
    return sorted(dest.glob("events-*.jsonl"))


def backup_one(src: Path, dest: Path, keep: int) -> tuple[bool, str]:
    dest.mkdir(parents=True, exist_ok=True)
    os.chmod(dest, 0o700)  # personal data
    snaps = snapshots(dest)
    newest = snaps[-1] if snaps else None
    if newest and newest.stat().st_size == src.stat().st_size and sha256(newest) == sha256(src):
        return True, f"{dest}: unchanged ({newest.name})"

    stamp = time.strftime("%Y%m%d-%H%M%S")
    tmp = dest / f".events-{stamp}.tmp"
    shutil.copy2(src, tmp)
    os.chmod(tmp, 0o600)
    with open(tmp, "rb") as f:
        os.fsync(f.fileno())
    # The source may have grown during the copy; the copy must still be a prefix of it.
    if not is_prefix(tmp, src):
        tmp.unlink()
        return False, f"{dest}: copy doesn't match the source (changed mid-copy?); will retry next run"
    good, bad = count_lines(tmp)
    ok, msgs = True, []
    if newest and not is_prefix(newest, tmp):
        # Not append-only any more: keep the old snapshot out of rotation for good.
        kept = dest / "kept"
        kept.mkdir(exist_ok=True)
        shutil.copy2(newest, kept / newest.name)
        ok = False
        msgs.append(f"the log no longer starts with {newest.name} (shrunk or rewritten); "
                    f"kept that snapshot in {kept}")
    final = dest / f"events-{stamp}.jsonl"
    os.replace(tmp, final)
    sidecar = {"source": str(src.resolve()), "bytes": final.stat().st_size, "sha256": sha256(final),
               "events": good, "unparseable_lines": bad, "made": time.strftime("%Y-%m-%dT%H:%M:%S")}
    final.with_suffix(".json").write_text(json.dumps(sidecar, indent=1) + "\n")
    for old in snapshots(dest)[:-keep]:
        old.unlink()
        old.with_suffix(".json").unlink(missing_ok=True)
    msgs.insert(0, f"{dest}: {final.name}, {good} events, {sidecar['bytes']} bytes"
                   + (f", {bad} unparseable line(s)" if bad else ""))
    return ok, "; ".join(msgs)


def check_one(src: Path, dest: Path) -> tuple[bool, str]:
    snaps = snapshots(dest)
    if not snaps:
        return False, f"{dest}: no backups yet"
    newest = snaps[-1]
    meta = json.loads(newest.with_suffix(".json").read_text())
    if sha256(newest) != meta["sha256"]:
        return False, f"{dest}: {newest.name} doesn't match its recorded sha256"
    age_h = (time.time() - newest.stat().st_mtime) / 3600
    behind = src.exists() and not (newest.stat().st_size == src.stat().st_size or is_prefix(newest, src))
    if behind:
        return False, f"{dest}: newest backup isn't a prefix of the live log"
    return True, f"{dest}: {newest.name} ok, {meta['events']} events, written {age_h:.1f} h ago"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default="data/taste", help="folder holding events.jsonl")
    ap.add_argument("--dest", action="append", help="backup folder (repeatable); default ~/backups/spark-music-taste")
    ap.add_argument("--keep", type=int, default=48, help="snapshots to keep per destination")
    ap.add_argument("--check", action="store_true", help="verify the newest backups; copy nothing")
    a = ap.parse_args(argv)
    src = Path(a.src).expanduser() / NAME
    dests = [Path(d).expanduser() for d in (a.dest or ["~/backups/spark-music-taste"])]
    if not src.exists() and not a.check:
        print(f"no taste log yet at {src}; nothing to back up")
        return 0
    ok = True
    for d in dests:
        try:
            good, msg = check_one(src, d) if a.check else backup_one(src, d, max(a.keep, 1))
        except OSError as e:
            good, msg = False, f"{d}: {e}"
        ok &= good
        print(("" if good else "PROBLEM: ") + msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
