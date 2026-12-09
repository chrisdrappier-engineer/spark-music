# Taste data: design note

Status: draft for discussion (2026-12-09). Shapes the data first; how the
player collects it comes later and is built to fit this.

## Why

The foundation model learns from public-domain scores. On its own that gives
music that is plausible but nobody's in particular. Taste data adds the
user's own judgement on top: which moments work, which don't, what they would
change, organised by areas of interest that the user defines. It should be
far better than steering by random seeds.

## Principles

- **The user defines the categories.** Genres here are personal and need not
  match commercial or textbook genres. They are defined by examples
  (groupings of sessions), not by rules, and named afterwards.
- **Fine-grained, continuous judgements** at several levels, from a single
  chord to a whole piece, beat a single score per piece.
- **Exploration is part of the data.** Branching, rewriting and editing are
  how the user digs into a concept, and each operation is itself a signal.
- **Everything is reproducible.** Any stretch of music can be regenerated or
  re-rendered from what is stored.
- **IP stays clean.** Taste data contains only our own model's output, the
  user's ratings and edits, and the user's own music. Optional reference
  excerpts come from the same cleared public-domain training data.

## Core objects

### Session

One exploration, the basic unit. It holds:

- the starting request: the controls it began from (see Controls);
- the **tree** of musical stretches it grew (below);
- every rating and edit made in it;
- start and end times, and the device.

### Node: a stretch of music in the tree

- `id`, `parent` (none for a root), `session`
- `span`: the bars this node adds, relative to the piece it continues
- `tokens`: the node's own tokens; the full piece is the path root → node
- `origin`: how it came to exist
  - `generated`: model, checkpoint, sampling settings, seed, loop-guard
    settings, controls in force
  - `branched`: as generated, plus the bar it branched from
  - `rewritten`: a span regenerated in place, plus which bars were locked
  - `edited`: by the user; the exact operations (below)
  - `reference`: an excerpt of a real training piece, with its provenance
- `renders`: which sound takes exist (piano bank or instruments, performance
  settings), each with its bar timing map (when each bar sounds)

Siblings share their past exactly and differ from one point on. That makes
them the cleanest possible comparisons: same music so far, then a different
choice.

### Rating

A judgement of part of a node, by the user, in a session.

- **Level** (granularity):

  | level | about | located by |
  |---|---|---|
  | note / chord | one sound | bar + onset (+ pitch) |
  | beat | under a second | bar + onset |
  | bar | 2–4 s | bar |
  | phrase | 4–8 bars | bar range |
  | section | 16–64 bars | bar range (marked by hand until the model knows form) |
  | piece | 1–3 min | the root → node path |

- **Dimension**: overall, or one of melody, harmony, rhythm, texture, mood,
  sound (the render, not the notes), plus free tags.
- **Kind**:
  - `continuous`: a curve sampled while listening, with time, value and
    whether the control was touched. It is stored raw against audio time
    together with the render's timing map. Conversion to bars happens later
    (see Using it), so the conversion can improve without re-collecting.
  - `point`: a value attached to a located span (tap, mark, star, 👍/👎).
  - `choice`: an A/B preference between two nodes or excerpts.
  - `reason`: one-tap tags such as repetitive, wandering, wrong feel, harsh,
    dull rhythm, great melody, great ending.
- **Context**: the render take that was playing, and the playback events
  (play, pause, seek, replay, skip). A replay is an implicit positive and a
  skip an implicit negative, but both are stored as events, not ratings.

### Edit

A user operation that makes a new node from an existing one. It is stored
as an operation, not only as the result:

- note edits: add, delete, move (time or pitch), change duration or dynamic;
- passage edits: transpose, copy or move bars (for example, bringing a theme
  back), delete bars, repeat bars;
- control changes imposed at a bar: key, metre, tempo, instrument entering or
  leaving, a mid-piece change of style or composer;
- performance and sound: tempo and rubato, dynamics, pedal, instrument or
  piano take.

An edit gives three things at once: a preference (the user's version beat
the model's), a precise location of what was wrong (the changed notes), and
the user's own music (clean to train on).

### Compendium (the user's genre)

A user-made grouping of sessions. Once labelled, it constitutes a genre.

- Defined extensionally: it means whatever its sessions contain.
- A session may belong to several compendia. Compendia may nest and overlap,
  and can be split, merged and renamed.
- Membership changes are kept as history, so a genre can evolve without
  losing what it meant before.
- The system may **suggest** groupings and memberships, but the user decides.

Derived from a compendium (recomputed as it changes):

- **Portrait**: what it turns out to consist of (tempo, metre, instruments,
  harmony, texture, register, density), and the traits rated up or down in
  it. It shows the user what they implicitly defined.
- **Defaults**: the controls the user actually used in its sessions.
- **Taste model**: trained only on its sessions' ratings, choices and edits
  (below). A thin compendium can borrow a broader parent's model until it has
  enough data of its own.
- **Adapter** (later): a small fine-tune of our own model on the
  compendium's preferred and edited material.

Ratings are scoped by session, and so by compendium. The same bars may rate
high in one compendium and low in another without contradiction.

## Controls the user can reach

Existing (the model is conditioned on them, or they are tokens):

- era, style, composer tag, instrument lineup;
- key, time signature, tempo, imposed at any bar as tokens;
- adventurousness (temperature, top-p), loop-guard strictness, length, seed.

Operations on the tree:

- **branch**: continue from the end of any bar, k times (cheap: the model
  writes left to right from any prefix);
- **rewrite a span**: regenerate bars i–j with the past fixed, keeping the
  candidates that lead back into bar j+1 smoothly. A left-to-right model
  can't see the future, so this is generate-and-select for now; training the
  model to fill gaps would make it direct;
- **lock** bars while others are rewritten;
- **switch** controls mid-piece (key, instruments, composer, style);
- **steer toward a concept**: among candidates, prefer those that resemble a
  rated-up passage in the tagged dimension. Later the taste model does the
  ranking;
- **ask where it's unsure** (later): generate where the compendium's taste
  model is least certain, so each rating teaches it the most.

## Using it in training

- **Curves to bar scores**: shift each curve back by the reaction delay
  (start at about 1.5 s, then calibrate per user), map audio time to bars
  using the render's timing map, then normalise within the session. What
  matters is changes and relative highs and lows, not the absolute level,
  which drifts between days.
- **Preference pairs** from sibling nodes, A/B choices, edits (edited beats
  original, located at the changed span) and high versus low stretches of
  the same node.
- **Passage weights for the foundation**: rated reference excerpts, and the
  taste model's scores of every training passage, raise or lower how often
  training samples those passages, per compendium.
- **Taste model per compendium**: a small model predicting the user's rating
  of an 8-bar window (with context) from tokens. It ranks candidates during
  generation, steers branching, and scores the training set.
- **Fine-tuning**: preference fine-tuning on pairs, then per-compendium
  adapters, once each has a few hundred judgements.

## Storage sketch

Append-only event log (JSON lines), never edited in place. Everything else
(trees, compendia, bar scores, portraits) is derived from it and can be
rebuilt.

```json
{"t": "2026-12-12T21:04:11", "type": "session.start", "session": "s_81f2", "controls": {"era": "romantic", "style": "keyboard", "lineup": ["piano"], "temperature": 0.95}}
{"t": "...", "type": "node.create", "session": "s_81f2", "node": "n_a1", "parent": null, "origin": {"kind": "generated", "checkpoint": "piano-v3/best.pt", "seed": 4411, "sampling": {"temperature": 0.95, "top_p": 0.95, "loop_guard": true}}, "span": [1, 32], "tokens_sha1": "…"}
{"t": "...", "type": "render", "node": "n_a1", "take": "upright_kw", "bar_times": [0.0, 2.1, 4.3]}
{"t": "...", "type": "rating.continuous", "session": "s_81f2", "node": "n_a1", "take": "upright_kw", "dimension": "overall", "hz": 10, "samples": [[0.0, 0.5, false], [0.1, 0.5, false]]}
{"t": "...", "type": "playback", "node": "n_a1", "event": "seek", "from": 31.2, "to": 24.0}
{"t": "...", "type": "rating.point", "session": "s_81f2", "node": "n_a1", "level": "phrase", "bars": [17, 24], "dimension": "harmony", "value": 1, "tags": ["great modulation"]}
{"t": "...", "type": "node.create", "session": "s_81f2", "node": "n_b2", "parent": "n_a1", "origin": {"kind": "branched", "from_bar": 24, "seed": 7}, "span": [25, 40]}
{"t": "...", "type": "edit", "session": "s_81f2", "node": "n_c3", "parent": "n_b2", "ops": [{"op": "transpose", "bars": [25, 28], "semitones": -3}]}
{"t": "...", "type": "compendium.assign", "compendium": "c_dusk", "session": "s_81f2"}
{"t": "...", "type": "compendium.label", "compendium": "c_dusk", "name": "dusk"}
```

Lives under `data/taste/` (gitignored: it is personal, and it is
regenerable from nothing else, so it needs its own backup).

### What the player writes today

The web player (2026-12-09) is the first writer. It covers only the
simplest rows of this design:

- `session.start`: one per page load, with the browser and page version.
- `rating.point` / `rating.clear`: level `piece`, dimension `overall`,
  `value` 1–5, `scale: "stars5"`.
- `note.set`: the piece's whole note as it now reads. This is a free-text
  stand-in until reasons and tags exist.
- `playback`: `play`, `pause`, `seek` (with `from`), `skip` (left before the
  end, with `duration`), `ended`, and `take` (piano changed), each with `at`
  in audio seconds.

Player pieces are renders, not tree nodes yet, so events name a `piece` (the
render id) instead of a `node`. Each carries `ref` (title, checkpoint, step,
seed, conditioning, sha1 of `piece.mid`) so it stays tied to reproducible
music. The server stamps `t`, and the browser's own time is kept as `ct`.
Validation and the fold live in `spark_music/taste.py`.

## Buildable now vs. later

| | now | needs |
|---|---|---|
| sessions, nodes, events log | yes | — |
| branch from a bar, impose key/tempo/metre at a bar | yes | small `generate()` changes |
| rewrite a span (generate-and-select) | yes | a "connects into the next bar" check |
| switch instruments mid-piece | after dataset v3 | the multi-instrument tokens (in progress) |
| note and passage edits | yes | an editor in the player |
| continuous rating curves, bar timing maps | yes | the player control; renders already know bar times |
| compendia, labels, history | yes | — |
| portraits | yes | statistics already in `analysis.py` |
| taste models | after a few hundred judgements | — |
| gap filling | later | training the model to infill |
| adapters | later | enough data per compendium |
| modern areas (e.g. hip hop, prog) | partly | clean data for them: open-licensed music, the user's own music and edits; drums in the token format; sound-level work |

## Open questions

- Which dimensions are fixed and which are free tags?
- How are sections marked before the model knows form: by hand, or
  suggested from repetition?
- Should a session belong to a compendium from the start (a working label)
  or only after the fact?
- How much should one compendium's taste borrow from a parent or a sibling?
- How are reference excerpts chosen: random, by taste-model uncertainty, or
  on request?
