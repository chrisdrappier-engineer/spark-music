# Discover: finding music by choosing (design)

**Status:** design, 2026-12-11. Nothing built yet.

## The idea

Discover is a new tab in the player for finding music by choosing between
fragments. You never describe or name anything. It works like an eye test:
the optometrist never asks you to describe your sight, only "one or two?",
and each answer narrows the next pair.

Principles:
- **No words on screen.** Pictures of the notes, play, pick, keep, arrange.
- **Every choice moves you.** The next pair grows out of what you picked,
  so a run of choices walks through the music the model can make toward
  what you like.
- **Discovery over control.** The model's variety matters more than exact
  obedience. You find; you don't specify.
- **Every tap is data.** Each pick is a preference pair (this over that, in
  this context), which feeds the taste work later.

## The screen

```
 ┌──────────────────────┐   ┌──────────────────────┐
 │  ·  ··   ·    ··  ·  │   │ ··· ·· ··· ·· ··· ·· │      tap a picture: hear it
 │ ·  ·  ·   ·  · ·  ·  │   │  ·   ·   ·   ·   ·   │
 │ ▬▬▬    ▬▬▬    ▬▬▬    │   │ ▬▬▬▬▬▬  ▬▬▬▬▬▬       │
 └──────────────────────┘   └──────────────────────┘
            ◯                          ◯                 tap a circle: pick this one
                   ✕   neither             ♡  keep

 shelf:  [▦] [▦] [▦]                                      kept fragments
 lane:   [▦]─•─[▦]─•─[ + ]                    ▶          drag from the shelf; • = a join
```

- **A tile** is a short fragment, 2 bars by default, drawn as a piano-roll
  picture: time left to right, pitch bottom to top, one mark per note, its
  length as a bar. Tapping the picture plays it; the picture lights up as
  it plays.
- **Picking:** tap the circle under a tile (keys: `1`/`2` play, `←`/`→`
  pick).
- **✕ neither:** throw both away and get a wildcard pair.
- **♡ keep:** put the current favourite on the shelf.
- **The lane:** drag kept fragments into order. Between two fragments is a
  join (•): tapping it runs the same "one or two?" for the bar that links
  them. `▶` plays the whole lane.
- **"What comes next?":** tapping the `+` at the end of the lane runs the
  eye test for a fragment that continues the lane so far.

The only words anywhere are in a help panel behind a `?`.

## How a round works

The eye test keeps a **favourite** and shows it against a **challenger**:

1. **Start:** two wildcards, two unrelated fragments. The one you pick
   becomes the favourite.
2. **Each round:** the favourite against a challenger made from it through
   one **lens**: the same music nudged one way (busier, calmer, higher,
   lower, fuller, thinner, smoother, jumpier, more or less tense), or "same
   but different" (other notes, same character). Which side the favourite
   is on is random.
3. **If you pick the challenger,** it becomes the favourite, and the next
   challenger tries the same direction again, one step further. If you keep
   the favourite, that lens rests and another is tried. As in an eye test,
   steps get smaller once you stop moving.
4. **About every sixth round, the challenger is a wildcard,** so you don't
   get stuck circling one corner.
5. **✕ neither** starts again from two wildcards.

Each session keeps one key, metre and tempo, set by the first wildcard you
pick, so kept fragments fit together in the lane. A "new session" icon
starts fresh.

## Making a challenger

**With today's model (no retrain needed): lenses by selection.**
- The model writes a batch of fragments in the same context as the
  favourite: some fresh, some keeping the favourite's first beat or first
  bar and rewriting the rest, so variations share material.
- `spark_music/descriptors.py` measures each one.
- The challenger is the one that differs from the favourite by one level on
  the lens's descriptor and is closest on all the others. When nothing in
  the batch fits, the round uses "same but different".

**After the second retrain (descriptor tokens): lenses by writing.** The
challenger is written with the lens descriptor set one level away, the
others set to the favourite's levels. This is faster and more reliable;
nothing else on the screen changes.

**Joins:** candidates for the linking bar continue the left fragment and are
ranked by how smoothly they lead into the right one (bass, register and key
at the seam). You choose between the top ones, the same way.

## Speed

You'll answer every few seconds, so a new pair must be ready in about a
second. Measured on 2026-12-11, with homr sharing the GPU:

| Step | Time |
|---|---|
| 24 one-bar candidates | 2.1 s |
| 24 second bars (longer context) | 10.5 s |
| Rendering one clip | 0.3 s |

What that requires:
- **Prepare both outcomes while you listen.** As soon as a pair appears,
  the next challenger is made for "favourite wins" and for "challenger
  wins", so either answer is ready.
- **A key-value cache in `BarWriter`.** It recomputes the whole context for
  every token; caching makes long contexts cheap. The grammar mask also
  loops over rows in Python, which should be done as a batch.
- **Render only what will be shown,** two clips per round, in the
  background.

## What gets logged

Taste-log events (`spark_music/taste.py`, source `discover`):
- `discover.pick`: context, favourite and challenger tokens, the lens and
  its direction, which side each was on, what was picked, and listening
  (which tiles were played, how often);
- `discover.neither`, `discover.keep`, `discover.lane` (the arrangement
  whenever it changes), `discover.join`.

Each pick is a preference pair, the data for a later ranker that puts
likely favourites forward, and eventually for tuning the model toward your
taste.

## Build order

1. **The eye test for single fragments:** tiles with pictures, wildcards,
   lenses by selection on the current model, keep and shelf, prefetching,
   logging.
2. **Lane, joins and "what comes next?".**
3. **Speed:** the cache and batched grammar in `BarWriter`.
4. **Lenses by writing,** after the retrain with descriptor tokens.
5. **A ranker from your picks,** once there are a few hundred.

## Open questions

- **Fragment length:** 2 bars to start; 1 bar may be too short to judge,
  and 4 bars slows each round.
- **Two tiles or three?** Two is the eye test; three gives more choice per
  round but is harder to compare.
- **Instruments:** piano only at first. Ensembles later, with the lineup
  as one more thing a wildcard can vary.
