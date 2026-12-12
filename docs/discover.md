# Discover: building a piece by choosing (design)

**Status (2026-12-12):** step 1 of the build order is live in the player's
Discover tab: solo piano, one row of sections, four options per section from
today's model. How to use it is in [player.md](player.md#discover); what's
built and what isn't is under "What's built" below.

## The concept (the user's)

Discover music by choosing, with as little text as possible. The piece sits
in the middle, shaped by what kind of piece it is: solo piano, a quartet, a
band, an orchestra. Around it is a ring of a few options, each pulling the
piece a different way. You drag the ones you like into place, and the piece
grows as you go. How the parts relate over time is a matter of layers, not a
fixed progression.

Everything below is design and engineering decisions made from that, with the
reasons. The user judges by using it and listening, not by reading this.

## Decisions

### 1. The piece is a grid: sections across, layers down

- **Columns are sections,** in time order. A new column appears at the end as
  the piece grows.
- **Rows are layers,** the simultaneous parts. The form sets the rows:

  | Form | Layers |
  |---|---|
  | Solo piano | tune, accompaniment |
  | String quartet | violin 1, violin 2, viola, cello |
  | Band | lead, chords, bass, drums |
  | Orchestra | winds, brass, strings, low strings |

- **A cell** is one layer in one section, a phrase of 2 bars (4 was the
  plan; 2 keeps each round short to listen to and fast to write). Cells can be
  empty. Which layers are on in each section is how the piece builds up, thins
  out and peaks. This is "layers, not progression": there's no separate
  intensity curve to set; the arc is visible in which cells are filled.
- **Why a grid:** it's the one picture that shows time, parts and the piece's
  shape at once, needs no words, and is how arrangers and producers already
  lay out a piece.

### 2. The ring offers four options for the selected cell

Tapping a cell selects it, and the ring fills with four options for it.
Tapping an option plays it in place, with whatever else is in that section, so
you hear it in context. Dragging it into the cell (or tapping the option, then
the cell) places it, and the ring refreshes.

The four are always one of each kind, so every round is a real choice, not
four near-copies:

| Option | What it is |
|---|---|
| Echo | a variation of material already in the piece |
| New | contrasting material, far from what's placed |
| Lens 1 | the current direction pushed one step (busier, higher, tenser…) |
| Lens 2 | a different direction, one step |

The kinds are never labelled. They show as colour: an echo shares the colour
of the material it comes from; new material gets a new colour. Over time the
colours show the piece's families at a glance.

**Why four, not two:** two (the strict eye test) is too slow for building a
whole piece; more than four takes too long to listen to. Four phrases is about
a minute of listening per round.

**Directions are learned, not named.** Which lenses are offered comes from
your history: a direction you keep picking is offered again one step further;
one you keep passing over rests.

### 3. Reuse is a drag, and it gives the piece long-range shape

Dragging a placed cell to another cell copies it: an exact return, the chorus
coming back, the opening theme at the end. The model can't plan structure
across minutes; letting you place returns gives the piece shape without it.
(Later: a modifier on the drop makes it an echo instead of a copy.)

### 4. The pictures

Each option and cell is a small picture of its notes: time across, pitch up,
one mark per note, in its family colour. Enough to recognise a phrase again
and see at a glance whether it's busy, high or sparse.

### 5. Almost no text

Icons for the form, play, stop and clear. No labels on options or cells. A
`?` opens a short help panel. Every control and tile has a hover tooltip.

### 6. One clock

Everything plays on one shared clock, scheduled ahead in the audio engine,
never from button presses:
- **The piece plays on a loop** (play turns into stop).
- **While it plays, tapping an option swaps it into the selected cell in
  time,** from the current beat if that section is playing now, otherwise
  when the loop reaches it. Placing, copying and clearing work the same way,
  so you hear every change in context without the piece stopping.
- **While stopped, tapping an option or a cell plays that one section once.**
  Tapping again, even quickly, replaces it; two sounds never pile up.

### 7. Any option fits any layer

An option is written for the selected cell's layer, but can be dropped on
any cell. If it lands in another layer it's moved by octaves into that
layer's range (or turned into a rhythm for a drum layer). The same applies
when copying a placed cell to another row.

## How it works underneath

### Writing options with today's model

- **Context:** a cell's options are written with the sections before it as
  context.
- **Candidates:** the model writes a batch of about 24 phrases, and
  `spark_music/descriptors.py` measures each.
- **Picking the four:**
  - Echo: rewritten from the opening of a placed cell, then the most similar
    candidate.
  - New: the candidate furthest from everything placed.
  - Lens 1 and 2: one level away from the current or neighbouring cell on one
    descriptor, closest on the others.

### What needs model work

| Capability | Needed for | When |
|---|---|---|
| Write forward from what's placed | solo piano, sections in order | works today |
| Write one layer to fit the others | separate layer rows | retrain with part infilling |
| Write a gap between placed sections | placing into the middle | retrain with fill-in-the-middle |
| Lenses written directly | faster, reliable lenses | retrain with descriptor tokens |
| Band material | band form | needs data we don't have |

The three model capabilities go into one retrain after the 18 December
data-only one: descriptor tokens, plus training examples where some bars or
some parts are given and the model writes the rest.

### Speed

Four 4-bar phrases should be ready within a couple of seconds of selecting a
cell. Today (homr sharing the GPU), 24 one-bar candidates take 2.1 s and
longer contexts much more. Needed:
- a key-value cache in `BarWriter`, and the grammar mask done as a batch;
- start writing options for the next empty cell as soon as one is placed;
- render only the four shown.

### What gets logged

Every placement is a choice among four in a known context. Taste-log events:
`discover.place` (the four offered, their kinds and lens directions, what was
picked, what was played and how often), `discover.copy`, `discover.clear`,
`discover.form`. They drive the direction choice in §2 now, and a ranker
later.

## What's built (step 1)

- **One row** (solo piano), sections of 2 bars, at least 4 shown, up to 32.
  Each piece gets a random key, metre (4/4, 3/4, 6/8) and tempo when it's
  started.
- **Options** (`Discover._write`): the model writes 10 two-bar phrases
  continuing the placed sections before the selected one. From them, one
  `new`, up to two `lens`, and an `echo` (a placed section's first bar with a
  newly written second bar). When a kind can't be filled, the most varied
  remaining phrase (`more`) takes its place. Before anything is placed, all
  four are simply varied.
- **Lenses** use the descriptor rules (`act`, `voi`, `reg`, `ten`, averaged
  over the phrase) against the reference section (the selected one if filled,
  else the nearest filled one before it). Each piece keeps a weight per
  direction: picking a lens option adds 1; a lens offered and passed over is
  multiplied by 0.8.
- **Speed:** a round takes about 1 s to write and render (key/value cache in
  `BarWriter`), and the next empty section's options are written in the
  background after each placement.
- **Not yet:** layers, forms other than piano, real fill-in-the-middle (a
  section placed between others is written from the sections before it
  only), learned directions across pieces, the `?` help panel, touch
  dragging (tap-then-tap works on phones).

## Build order

1. **Solo piano, sections in order,** with reuse, on today's model. Done.
2. **Speed work** in `BarWriter`. Done (cache); the grammar mask is still a
   per-row Python loop.
3. **The retrain** with descriptor tokens and infilling; then separate
   layers, placing into the middle, and directly written lenses.
4. **More forms:** quartet first (data exists), orchestra next, band when
   there's data.
