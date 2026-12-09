# Player upgrade: report (2026-12-09, headless session)

**Status: done and deployed.** The upgraded player is running from `main` on
http://100.117.217.58:8770 (HTTPS: https://spark-664c.tail4bf051.ts.net:8771).
**Not pushed:** GitHub answers "Repository not found" for
`git@github.com:chrisdrappier-engineer/spark-music.git`. SSH auth itself works,
and this repo has never been pushed (no remote branches). Creating the GitHub
repo is your call, so I didn't. Both `main` and `claude/player-improvements`
exist only locally.

## What changed

All five things you asked for, built in commit f998014 (now b422c77 after the
rebase) and finished tonight:

1. **Ratings and notes.** 1–5 stars and a free-text note per piece. Clicking
   the same star again clears it. They're saved through `POST /api/opinion`
   to `renders/<piece>/opinion.json` (`{"rating", "note", "updated"}`,
   written atomically). The file sits in the piece's folder, so it travels
   with the render dir. The keys 1–5 rate what's playing and 0 clears.
2. **Continuous playback.** One sticky bar holds previous, play/pause, next,
   seek, the piano choice and an auto-advance toggle. It plays through the
   filtered list, and "Play these" starts at the top. Keys: space, n/p,
   ←/→ (10 s).
3. **Cleaner cards.** Model, sampling, stats and downloads sit behind
   "Details", which stays open across the 15 s refresh. A key mismatch is
   spelled out, e.g. "Written in D major, but the notes fit F major better
   (92% of notes)". Relative major/minor keys aren't flagged.
4. **Filters and grouping.** Era chips, a composer list that follows the
   era, and a rating filter (unrated, ★3+, ★4+, ★1–2). Sort by batch (with
   batch headers), rating, length or number. Choices are remembered in the
   browser.
5. **PWA.** Manifest, service worker (caches only the page shell and icons;
   audio and the list always come live) and icons from
   `tools/make_player_icons.py`. Media Session gives lock-screen and headset
   play, pause, next, previous and seek, with the title and batch on the
   lock screen.

Tonight's fixes on top of the WIP:

- `read_opinion` tolerates a damaged or hand-edited `opinion.json`. Before,
  a bad rating value made the whole piece disappear from the list.
- Star hover only applies under `@media (hover: hover)`, so a tap doesn't
  leave stars lit on phones.
- Phone layout, found from screenshots:
  - section labels show the start bar ("17") instead of a clipped "9…"
  - an empty save-status span no longer indents "Details"
  - the auto-advance toggle says "Auto" instead of an emoji
  - the now-playing title has more room
  - no blue tap flash on "Details"
- README: a new "Web player" section (ratings and notes, PWA install, lock
  screen, shortcuts, icon script).

### A conflict on main, resolved

While I worked, another session committed **d53e605 "Player: installable
PWA"** to `main`. It added a simpler manifest, service worker and per-request
Pillow icon to the *old* inline page in `web.py`. This branch replaces that
page and covers all of it, so:

- I rebased the branch onto `main` and kept the branch's `web.py`.
- I carried over the one route it lacked, `/favicon.ico`.
- The new `sw.js` deletes d53e605's `sm-shell-v1` cache on any phone that
  already installed that version.

The other new main commits (3463cfc attribution, 338ec5a instruments,
9e80e87 overnight brief) don't touch the player and were left as they are.
After that, `main` fast-forwarded cleanly. The other session's untracked
files in the main checkout weren't touched.

## What was tested

**Unit and HTTP tests** (`tests/test_web.py`, 16 tests):

- `key_set` / `key_check`: E major vs C# minor is fine; E major vs A major
  is flagged; bad names return None.
- `batch_of`: the meta field, a "Batch N" note, and the date fallback.
- `write_opinion`: rejects an unknown id, `..`, `../x`, `p1/../../x`,
  absolute paths, rating 6, -1, `True`, 2.5, "3" and None, and non-text
  notes. Long notes are truncated to 4000 characters. No temp file is left
  behind.
- `read_opinion`: copes with a missing, corrupt or wrong-typed file.
- `list_renders`: includes opinions, batches and key checks, and skips
  folders without a `mix.wav` or with broken meta.
- A real `ThreadingHTTPServer` on port 0 over fake pieces:
  - `/` (data inlined, version substituted, cookie), `/api/renders`
  - the manifest and every icon it lists, `/favicon.ico`
  - `sw.js` (version substituted, `no-cache`)
  - `POST /api/opinion`: 200, then 400 for bad ids, ratings, notes, non-objects and bad JSON
  - Range requests: 206 for `0-99` and suffix `-10`, 416 past the end
  - `/files/` traversal returns 404

The full suite gives `Ran 60 tests … OK`. The csound test needs the GM
soundfont, which isn't in the worktree's `data/`. It passes with
`SPARK_MUSIC_SOUNDFONT` pointed (read-only) at the main checkout's copy.

**Headless Chromium** (Playwright 1.x in a throwaway venv in
`/tmp/claude-player-check/`; script `check.py` there). It drove copies of 6
real render dirs from 3 batches, served on 127.0.0.1:18771. Nothing was
written to the real `renders/`. All 36 checks pass:

- no console errors on desktop or phone
- 6 cards under "Batch 3 / Batch 2 / Batch 1"
- key-mismatch flag shown
- era filter, a composer list that follows the era, composer filter, clear
  filters
- sort by length, number and rating, and the rating filter
- play loads the Kawai take, metadata loads, and the sticky bar appears
- next, previous, auto-advance on a fired `ended`, auto-advance off is
  respected, n/p keys, switching piano
- a star click POSTs, the rating survives a reload, and clicking the same
  star clears it
- a note saves to `opinion.json` and shows on the card
- Details opens and stays open across a forced refresh plus the real 15 s
  timer
- `navigator.mediaSession.metadata.title` equals the piece title
- the service worker registers on localhost
- at 390×844: no horizontal overflow, nothing sticks out, and the sticky bar
  clears the last card (65 px gap)

Screenshots (desktop, phone top, bottom and details) are in
`/tmp/claude-player-check/shots/`.

**After deploy:**

- curl on `/`, `/api/renders` (35 pieces), `/manifest.webmanifest`,
  `/sw.js`, `/icon-192.png` and `/favicon.ico`: all 200 with the right
  types.
- The HTTPS address works.
- A read-only headless load of https://spark-664c.tail4bf051.ts.net:8771 at
  phone size showed 35 cards, the service worker registered, and no errors.

**Not tested (needs your phone):**

- real lock-screen and Control Center behaviour on iOS and Android
  (artwork, next/previous buttons, scrubbing)
- background playback continuing through auto-advance with the screen
  locked
- the install flow itself
- the upgrade path from the d53e605 service worker on a phone that installed it
- real audio output: headless Chromium loaded and "played" the files but
  nobody listened

## How to install the app

Use the **HTTPS** address, https://spark-664c.tail4bf051.ts.net:8771. The
plain :8770 address plays but can't install, because service workers need
HTTPS.

- **iPhone:** Safari → Share → Add to Home Screen.
- **Android:** Chrome → ⋮ menu → Install app (or the install prompt).

Then play something and lock the phone. The lock screen should show the
piece title with play/pause, next/previous and a scrubber.

## Left undone / notes

- **Push:** see the top. Once the GitHub repo exists, run
  `git -C ~/opencode/spark-music push -u origin main claude/player-improvements`.
- Ratings aren't read by training or sampling yet. The data is in place
  (`renders/*/opinion.json`) for a later step.
- Small things I noticed but left alone:
  - On phones the stars wrap onto their own line when the composer tag is
    long. It's usable, just roomy.
  - The phone piano picker is narrow ("Kawai uprigh…").
- While restarting, I found that `pgrep -f "spark_music serve"` also matches
  the shell running it and this session's own command line. I picked the
  PID by its exact command line, `^\.venv/bin/python -m spark_music serve
  --host 100.117.217.58 --port 8770$`, and killed only 748002. The new
  server is PID 755529.
