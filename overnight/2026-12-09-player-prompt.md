# Headless task: finish the spark-music player upgrade (2026-12-09)

You are a headless Claude Code session on the DGX Spark. The user started this
work in the desktop app and handed it off so it can finish without their
laptop. Nobody can answer questions: make sensible calls, write them down, and
keep going.

Work in the worktree `/home/cdrappier/opencode/spark-music-player` on branch
`claude/player-improvements`. Another session is organizing training data in the
main checkout `/home/cdrappier/opencode/spark-music`. Don't edit files there,
and don't touch `data/`.

## What the user asked for

Improve the music web player (`spark_music/web.py`, served on the tailnet at
https://spark-664c.tail4bf051.ts.net:8771 → http://100.117.217.58:8770). The user
chose all of these:

1. **Ratings and notes:** 1–5 stars plus a free-text note per piece, saved
   server-side so listening feedback can steer training and sampling.
2. **Continuous playback:** one sticky player bar with play all, next and
   previous, auto-advance through the filtered list, and keyboard shortcuts.
3. **Cleaner cards:** model, sampling and stats go behind a "Details" toggle,
   and a key mismatch is flagged in plain words.
4. **Filters and grouping:** filter by era, composer and rating; group by
   batch; sort by batch, rating, length or number.
5. **A PWA with lock-screen controls:** installable (manifest, service worker,
   icons), with Media Session play, pause, next, previous and seek, and the
   title shown on the lock screen.

## What is already built (commit f998014, untested)

- `spark_music/web.py`: serves `spark_music/player/index.html`, plus
  `manifest.webmanifest`, `sw.js` and the icons, from that folder.
  `POST /api/opinion {id, rating 0-5, note}` writes
  `renders/<id>/opinion.json` atomically. Each piece now carries `opinion`,
  `batch` ({key, label, model}, taken from meta "batch" or the "Batch N"
  prefix of its note) and `key_check` (relative major/minor counts as a
  match). `PAGE_VERSION` hashes every player file, and `sw.js` gets it
  substituted in.
- `spark_music/player/index.html`: the whole new page (one `<audio>`, sticky
  bar, cards, filters saved in localStorage, Media Session, service worker
  registration only over HTTPS or localhost).
- `tools/make_player_icons.py`: draws the icons with Pillow. The PNGs are
  committed.

## What's left

1. **Tests:** add `tests/test_web.py` using unittest, the repo's style. Cover
   `key_set`/`key_check` (E major vs C# minor is not a mismatch; E major vs A
   major is), `batch_of`, `write_opinion` validation (bad id, path traversal
   like `../x`, rating 6, bool rating, non-text note, long notes truncated),
   and `list_renders` including the opinion. Also an HTTP round trip on a
   `ThreadingHTTPServer` on port 0 over a temporary renders dir with fake
   pieces (tiny mix.wav, meta.json and sections.json): GET `/`, manifest,
   sw.js (version substituted), an icon, POST `/api/opinion` (ok and 400),
   and a Range request still returning 206. Run
   `../spark-music/.venv/bin/python -m unittest discover tests` from the worktree.
   Any test needing csound or soundfonts that can't run is fine. Make sure
   nothing you changed breaks.
2. **Browser check:** node and Chromium aren't installed. Make a throwaway venv
   in `/tmp/claude-player-check/` (not the repo), pip install playwright, and
   run `playwright install chromium` (no `--with-deps`, no sudo). Serve a copy
   of a few real render dirs (copy 4–6 dirs from
   `../spark-music/renders/` into `/tmp/claude-player-check/renders/`; never
   write opinions into the real renders while testing) on a spare port bound
   to 127.0.0.1. Then drive the page headless and check:
   - no console errors
   - cards render, grouped under batch headers
   - the filters and sort work, and the composer list follows the era
   - clicking a card's play loads audio and the sticky bar appears
   - next/prev and auto-advance (fire `ended` on the audio element) work
   - clicking a star POSTs and the rating persists after reload; clicking the
     same star clears it
   - adding a note saves
   - Details opens and stays open across the 15 s refresh
   - `navigator.mediaSession.metadata.title` is set
   - the service worker registers on localhost
   - the layout at a 390×844 viewport is usable: nothing overflows
     horizontally and the sticky bar doesn't cover the last card
   Take screenshots at desktop and phone sizes, look at them, and fix what
   looks wrong. Known nit to fix: the star hover CSS should only apply under
   `@media (hover: hover)`, so the hover state doesn't stick on phones.
   If Playwright can't be installed, fall back to: parse the inline script
   with a JS parser from pip (e.g. `esprima`), curl every endpoint, and say
   in the report that no real browser was used.
3. **Docs:** update the README section about the web player. Cover ratings and
   notes (where `opinion.json` lives, and that it travels with each render
   dir), the PWA (install from the :8771 HTTPS address; lock-screen controls),
   the keyboard shortcuts, and `tools/make_player_icons.py`.
4. **Commit, merge, deploy:**
   - Commit on the branch and push it (`git push -u origin claude/player-improvements`).
   - Then fast-forward main in the main checkout:
     `git -C /home/cdrappier/opencode/spark-music merge --ff-only claude/player-improvements`.
     If that fails because main moved or files there are dirty, don't force
     it, and don't touch the other session's files. Rebase the branch on main
     if main simply moved; otherwise leave it unmerged and say so.
   - Once main has it, push main.
   - Restart the player from the main checkout. Find the PID with
     `pgrep -f "spark_music serve"` and kill only that PID (never pkill by
     pattern). Relaunch from `/home/cdrappier/opencode/spark-music` with
     `setsid nohup .venv/bin/python -m spark_music serve --host 100.117.217.58 --port 8770 > /dev/null 2>&1 &`.
     Then confirm with curl on `/`, `/api/renders`, `/manifest.webmanifest`
     and `/sw.js`.
   - Never deploy uncommitted work.
5. **Report:** write `overnight/2026-12-09-player-report.md` in the worktree,
   saying:
   - what changed
   - what the tests and browser checks covered, and what they couldn't
     (real lock-screen behaviour on iOS and Android needs the user's phone)
   - how to install the PWA: on iPhone, Safari → Share → Add to Home Screen;
     on Android, Chrome → Install app
   - anything left undone
   Commit it, push it, and fast-forward main again.

## Rules

- No sudo. Don't touch other repos, Assistant or spark-voice services,
  `data/`, or the real `renders/` contents (the restart only reads them).
- Never put the user's name or email in requests to outside services.
- End commit messages with:
  `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`
- If something blocks a step, take the best fallback, record it in the
  report, and continue.
