"""Back up the taste event log (data/taste/events.jsonl), verified, outside the repo.

    .venv/bin/python tools/backup_taste.py [--src data/taste] [--dest ~/backups/spark-music-taste] [--keep 48]
    .venv/bin/python tools/backup_taste.py --check      # verify the newest backup, copy nothing
    ... --remote spark-taste:spark-music-taste          # also upload to Google Drive (rclone)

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

--remote uploads the newest snapshot with rclone, to <remote>/events.jsonl and
to <remote>/daily/events-YYYYMMDD.jsonl, which is overwritten through the day.
Each upload is verified against the file's MD5 on the remote. Nothing is
uploaded when the remote copy already matches, and nothing on the remote is
ever deleted. The rclone config is private (~/.config/spark-music/rclone.conf,
mode 0600, outside any repo). On Drive the remote uses the drive.file scope,
so it can only see files rclone created.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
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


def rclone(binary: str, config: Path, *args: str) -> str:
    r = subprocess.run([binary, "--config", str(config), "--contimeout", "30s", "--timeout", "120s",
                        "--retries", "3", *args], capture_output=True, text=True, timeout=600)
    if r.returncode:
        raise RuntimeError((r.stderr or r.stdout).strip().splitlines()[-1] if (r.stderr or r.stdout).strip()
                           else f"rclone exited {r.returncode}")
    return r.stdout


def md5(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def remote_md5(binary: str, config: Path, target: str) -> str | None:
    try:
        out = rclone(binary, config, "md5sum", target).split()
    except RuntimeError as e:
        if "not found" in str(e):  # first upload: the file or its folder isn't there yet
            return None
        raise
    return out[0] if out else None


def upload_one(snap: Path, remote: str, binary: str, config: Path) -> tuple[bool, str]:
    remote = remote.rstrip("/")
    latest = f"{remote}/{NAME}"
    daily = f"{remote}/daily/events-{time.strftime('%Y%m%d')}.jsonl"
    want = md5(snap)
    if remote_md5(binary, config, latest) == want:
        return True, f"{remote}: unchanged"
    # Publish the daily copy before latest, which marks the upload complete.
    for target in (daily, latest):
        rclone(binary, config, "copyto", "--checksum", str(snap), target)
        got = remote_md5(binary, config, target)
        if got != want:
            return False, f"{target}: uploaded copy's md5 {got} != {want}"
    return True, f"{remote}: uploaded {snap.name} ({snap.stat().st_size} bytes), verified"


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--src", default="data/taste", help="folder holding events.jsonl")
    ap.add_argument("--dest", action="append", help="backup folder (repeatable); default ~/backups/spark-music-taste")
    ap.add_argument("--keep", type=int, default=48, help="snapshots to keep per destination")
    ap.add_argument("--check", action="store_true", help="verify the newest backups; copy nothing")
    ap.add_argument("--remote", action="append", default=[], help="rclone destination, e.g. spark-taste:spark-music-taste")
    ap.add_argument("--rclone-config", default="~/.config/spark-music/rclone.conf")
    ap.add_argument("--rclone", default=shutil.which("rclone") or str(Path("~/.local/bin/rclone").expanduser()))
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
    if a.remote and not a.check:
        snaps = snapshots(dests[0])
        config = Path(a.rclone_config).expanduser()
        for r in a.remote:
            try:
                if not snaps:
                    raise RuntimeError("no local snapshot to upload")
                if not config.is_file():
                    raise RuntimeError(f"no rclone config at {config}")
                good, msg = upload_one(snaps[-1], r, a.rclone, config)
            except (RuntimeError, OSError, subprocess.SubprocessError) as e:
                good, msg = False, f"{r}: upload failed: {e}"
            ok &= good
            print(("" if good else "PROBLEM: ") + msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
