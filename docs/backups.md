# Backups

Most of `data/raw/` can be downloaded again; [data.md](data.md) and
[data/ATTRIBUTION.md](../data/ATTRIBUTION.md) say from where. Three things
can't, or are expensive to recreate:

| what | where | why it matters |
|---|---|---|
| the taste log | `data/taste/` | your ratings, notes and listening history; nothing regenerates it |
| model checkpoints | `data/raw/models/` | hours of GPU time each, and ratings refer to the checkpoint that made each piece |
| renders | `renders/` | can be rendered again from a checkpoint and seed, if the checkpoint is kept |

The code itself is on GitHub.

## The taste log

`tools/backup_taste.py` runs hourly from
`deploy/systemd/spark-music-taste-backup.timer`. On each run it:
- copies the log to `~/backups/spark-music-taste/` (outside the repo), only
  when it has changed;
- checks each copy byte for byte;
- checks that the log is still append-only. If it isn't, the last good copy
  is kept for good under `kept/`, and the run fails so systemd shows it.

`--remote <rclone remote>` also uploads the newest copy, for example to Google
Drive, and verifies it by MD5. It uploads the dated daily copy first and the
`latest` copy last, so `latest` only changes once the upload is complete. It
never deletes anything remotely. The installed unit adds
`--remote spark-music:spark-music-backup/data/taste` whenever
`~/.config/spark-music/rclone.conf` exists.

Install the timer:

```bash
cp deploy/systemd/spark-music-taste-backup.* ~/.config/systemd/user/
systemctl --user daemon-reload && systemctl --user enable --now spark-music-taste-backup.timer
```

Check the newest backup:

```bash
.venv/bin/python tools/backup_taste.py --check
```

To restore, copy the newest `events-*.jsonl` back to
`data/taste/events.jsonl`. The player reads the log on every request, so it
needs no restart.

## Models and renders on Google Drive

`deploy/systemd/spark-music-drive-backup@.service` copies a folder to the
`spark-music` rclone remote under `spark-music-backup/<folder>` with
`rclone copy --checksum`, then checks it with `rclone check --one-way`. It
only adds and updates files, so Drive keeps copies of files deleted locally.
Two timers use it:

| Timer | Folder | When (Central time) |
|---|---|---|
| `spark-music-models-backup.timer` | `data/raw/models` | daily at 4:00 a.m. |
| `spark-music-renders-backup.timer` | `renders` | Sundays at 4:30 a.m. |

On the Spark both timers are installed but deliberately left off (2026-12-11),
so models and renders aren't on Drive. Install and enable them:

```bash
cp deploy/systemd/spark-music-drive-backup@.service deploy/systemd/spark-music-*-backup.timer ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now spark-music-models-backup.timer spark-music-renders-backup.timer
```

After authorizing the remote, run all three backups at once:

```bash
systemctl --user start spark-music-taste-backup.service \
  spark-music-drive-backup@data-raw-models.service spark-music-drive-backup@renders.service
```
