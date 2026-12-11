# The web player

`spark_music/web.py` serves the page in `spark_music/player/`. Use it to
listen to pieces, rate them and take notes, from a browser or as an installed
app.

## Running it

```bash
.venv/bin/python -m spark_music serve --host 100.117.217.58   # on the tailnet, port 8770
```

HTTPS on the tailnet is a one-time setup that needs root. Port 8443 is taken
by ntfy, so the player uses 8771:

```bash
sudo tailscale serve --bg --https=8771 http://100.117.217.58:8770
# -> https://spark-664c.tail4bf051.ts.net:8771
```

The server binds to 127.0.0.1 unless `--host` is given. It has no login, so
keep it on localhost or the tailnet.

To deploy a new player, find the running server's PID with
`pgrep -f "spark_music serve"` and kill that PID alone (never `pkill` by
pattern). Then start it again from the main checkout. The page version is a
hash of the files in `spark_music/player/`, so browsers pick up the new
player after the restart.

## What the page does

- **The list.** Every piece appears under its batch, with era and composer
  tags, length, star rating and an 8-bar timeline you can click to jump to.
  When the notes fit a different scale than the written key, the card says
  so in plain words (relative major and minor keys don't count). A "Details"
  toggle shows the key, stats, model, sampling settings and download links.
- **Filters.** Filter by era, composer (the list follows the era) and rating.
  Sort by batch, rating, length or number. Filters are saved in the browser.
- **Playback.** One sticky bar at the bottom plays everything: play/pause,
  previous, next, a seek bar, the choice of piano, and auto-advance through
  the filtered list. "Play these" starts at the top of the list.
- **Keyboard.** <kbd>space</kbd> play/pause, <kbd>n</kbd>/<kbd>p</kbd>
  next/previous, <kbd>←</kbd>/<kbd>→</kbd> 10 s back/forward,
  <kbd>1</kbd>–<kbd>5</kbd> rate what's playing, <kbd>0</kbd> clears the
  rating.

## Compose (the studio)

The Compose tab writes a piece bar by bar with you (`spark_music/studio.py`).
- **Draft settings:** era, composer, key, metre and tempo, plus a frame of
  slots. The default frame is the 8-bar period from
  [bar-roles.md](bar-roles.md): opening, incision, continuation, half
  cadence, answer, incision, approach, full cadence.
- **Each slot:** the model writes about 24 candidate bars, and rough
  harmonic checks rank them for the slot's role. You get the best four, each
  played after the two bars before it, and pick one or "none of these".
- **Edits:** repeat a bar; **Extend** (repeat the last one or two bars as
  Koch's *Wiederholung*, or an *Anhang* after a close); **Write instead**
  (an extra bar: deceptive close, insertion or appendix); undo.
- **Saving:** a draft is saved as an ordinary render. Every choice and edit
  goes to the taste log.

## Ratings, notes and the taste log

Click 1–5 stars, or the same star again to clear it. Click "Add a note" to
write what you hear. The player appends each change to
`data/taste/events.jsonl` as an event, through `POST /api/events`. It also
logs play, pause, seek, skip, ended and piano changes.

The log is append-only. A piece's current stars and note are folded from it,
latest first, and nothing is written into `renders/`.

Each event about a piece carries a `ref`: title, checkpoint, step, seed,
conditioning and the sha1 of `piece.mid`. So a judgement still points at
reproducible music after its render folder is trashed.

- **Event shapes:** described in `spark_music/taste.py`.
- **The design they follow:** [taste-data.md](taste-data.md).
- **Moving the log:** `serve --taste <dir>`.

The log is gitignored and personal; [backups.md](backups.md) covers how it
is backed up.

## Installing it as an app (PWA)

Open the HTTPS address, https://spark-664c.tail4bf051.ts.net:8771. Service
workers need HTTPS, so the plain :8770 address plays but can't be installed.
- **iPhone:** Safari → Share → Add to Home Screen.
- **Android:** Chrome → Install app.

The installed app gets lock-screen and headset controls through the Media
Session API (play, pause, next, previous, seek), and shows the piece title on
the lock screen.

The service worker caches only the page shell and icons. Audio and the piece
list always come from the server.

`tools/make_player_icons.py` draws the icons with Pillow. Run it again to
change them, and commit the PNGs.
