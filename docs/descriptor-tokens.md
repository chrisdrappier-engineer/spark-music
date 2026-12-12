# Descriptor tokens (design, for dataset v4)

**Status (2026-12-11):** the rules are built (`spark_music/descriptors.py`,
15 tests) and every v3.1 bar is labelled (`descriptors.jsonl` next to the
dataset). The tokens, training, generation and studio parts are not built.

## Why

Era and composer tokens help the model learn: they tell it which world a
piece comes from. But they are poor controls for a listener. "Romantic" or
"Palestrina" only means something if you already know the music. What a
listener can ask for, and hear, are properties of the notes: how busy, how
many voices, how high, how smooth, how tense, and where the phrase is.

So v4 adds **descriptor tokens**, computed by rule from each bar, the same
way `spark_music/labels.py` computes phrase roles. The model learns what
each one sounds like from real music, and the studio can ask for them.

## Measurements on v3.1

From 171,000 bars of 2,500 random v3.1 pieces:

| Candidate | Median | Middle 80% | Variation inside a piece |
|---|---|---|---|
| Activity (note onsets per beat) | 1.7 | 0.5–4.0 | 23% |
| Voices (average notes sounding) | 3.9 | 2.0–6.5 | 23% |
| Register (average pitch, MIDI) | 62 (D above middle C) | 56–69 | 38% |
| Span (lowest to highest, semitones) | 27 | 15–43 | |
| Leaps (top line, share of moves over a whole tone) | 0.50 | 0.0–1.0 | |
| Tension (share of onsets with a semitone, tritone or major-7th clash) | 0.11 | 0.0–0.57 | 61% |
| Dynamics (a marking in the bar) | | only 8% of bars | |

"Variation inside a piece" is the share of the variance that comes from bar
to bar within pieces, not from piece to piece.

- **The candidates are mostly independent.** Correlations are all below
  0.45, so each says something the others don't. Span is the most redundant:
  it follows voices (0.43) and activity (0.34).
- **Activity and voices mostly describe a whole piece**, but a quarter of
  their variation is bar to bar, enough for build-ups and thinning out.
- **Tension changes mostly bar to bar**, so it needs per-bar tokens to be
  controllable at all.
- **Dynamics are too sparse.** Most sources have none, so a loudness token
  would mostly mean "unmarked". Left out.

## The tokens

Each bar gets six tokens after `BAR` (and after any `TS`, `KEY` or `TEMPO`
change), before its notes, in a fixed order:

```
BAR ROLE_half_cadence ACT_2 VOI_3 REG_2 MOT_smooth TEN_some POS_0 ...
```

| Kind | Levels | Rule (per bar) |
|---|---|---|
| `ROLE` | 10 | the role labeller's phrase role ([role-labels.md](role-labels.md)) |
| `ACT` activity | 0 held (under 0.75 onsets per beat), 1 one per beat (to 1.5), 2 two per beat (to 2.5), 3 busy (to 4), 4 running (over 4) | distinct onsets ÷ beats |
| `VOI` voices | 1, 2, 3, 4 (4–5), 5 (6 or more) | total sounding time ÷ bar length, rounded |
| `REG` register | 0 low (under 55), 1 low-middle (to 60), 2 middle (to 64), 3 high-middle (to 68), 4 high (68 and up) | duration-weighted average pitch |
| `MOT` motion | smooth (under 30% leaps), mixed, leaping (over 70%) | top line, moves larger than a whole tone |
| `TEN` tension | none (no clashes), some (up to a third of onsets), high | onsets where a semitone, tritone or major 7th sounds |

The levels are fixed thresholds with plain meanings, not quantiles, so
"two per beat" always means two per beat. They give 31 new tokens. Bars
with no notes get `ACT_0 VOI_0`-style rests (`VOI_0` = silence) and no
`MOT`/`TEN`.

**Cost:** about 6 tokens on bars that average about 49 tokens, so sequences
get about 12% longer. A 2,048-token window covers about 11% fewer bars, and
training takes about 12% longer per pass. Writing them only when they change
would be cheaper, but a window starting at any bar would then lack them; the
same reason `INST` is repeated in every bar.

## The rules on v3.1

All 13,641 pieces (940,600 bars) take 19 seconds.

| Descriptor | Share of bars per level |
|---|---|
| `ACT` | held 15%, one per beat 29%, two per beat 32%, busy 11%, running 14% |
| `VOI` | silence 1%, 1: 4%, 2: 16%, 3: 20%, 4–5: 45%, 6+: 16% |
| `REG` | low 8%, low-middle 26%, middle 32%, high-middle 21%, high 13% |
| `MOT` | smooth 23%, mixed 35%, leaping 29%, not enough moves 13% |
| `TEN` | none 48%, some 31%, high 21% |

Every level is used; the four-or-five-voice level is the largest because
hymns, part-songs and quartets dominate the data.

**A musical sanity check:** tension falls where the music comes to rest.
Bars without a clash are 69% of full-cadence bars and 67% of codetta
(appendix) bars, against 42–49% of bars in the middle of a phrase. That is
partly built in, because the role labeller requires a cadence's arrival to
be mostly chord tones, but the full-cadence bar also includes what leads up
to the arrival, so it isn't only circular.

Details of the rules:
- a beat is a quarter note in every time signature;
- notes held over from the previous bar count for voices, register and
  tension, not for activity or motion, so a bar of held chords is
  `ACT_0 VOI_3`;
- motion needs at least two moves in the top line, otherwise it is left
  out for that bar;
- a silent bar is `VOI_0` with no register, motion or tension.

## Training: every descriptor is optional

In training, each descriptor token in each bar is dropped with probability
0.3, and composer and era are replaced by `COMP_other` and no era with
probability 0.3. The model therefore learns to write well both with and
without each one.

At generation:
- **A descriptor you set is forced:** the grammar mask allows only that
  token in its slot.
- **A descriptor you leave open is written by the model itself,** before
  the bar's notes. That is the model planning the bar, and the studio can
  show you what it chose.
- **Composer and era stop being asked for** in the studio by default. They
  remain available.

## How we check it works

1. **Obedience:** for each level of each descriptor, generate bars with it
   forced and measure the result with the same rule. Target: at least 70%
   land on the requested level, and at least 95% within one level.
2. **No loss of quality:** validation loss on the notes only (descriptor
   tokens excluded) must be no worse than the same data without
   descriptors.
3. **Your ears:** blind pairs from the studio, "which is busier / higher /
   tenser", to confirm the labels match what you hear.

## Order of work

1. **Early retrain (about 18 December): data only.** It tests whether more
   data fixes the thin writing, so it keeps v3.1's tokens. Changing the
   tokens at the same time would make the result impossible to read.
2. **Then a second retrain on the same data with roles and descriptors.**
   The difference between the two models is the effect of the tokens alone.
   About half a day each with the Assistant down.

Code to write:
- `spark_music/tokens.py`: a vocabulary version with `ROLE`, `ACT`, `VOI`,
  `REG`, `MOT`, `TEN`, and the bar prefix;
- the dataset build: label roles and descriptors after encoding, then
  insert them;
- `tools/train.py`: descriptor and composer dropout;
- `spark_music/generate.py`: the slots in the grammar mask, forcing;
- the studio: controls for each descriptor, and showing what the model chose;
- `tools/eval_descriptors.py`: the obedience check.
