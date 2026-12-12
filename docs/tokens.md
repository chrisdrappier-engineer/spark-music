# Tokens: the model's whole vocabulary

The music model reads and writes nothing but these tokens. The rules are in
`spark_music/tokens.py` (the comment block at the top); this page lists what
each kind means. Counts are for dataset v3.1 (591 tokens).

## How a score becomes tokens

1. A reader turns the file into bars and notes: `parse_mxl` (MusicXML, also
   homr's output), `parse_midi` (Mutopia) or `parse_kern` (Chopin
   Institute). Time is a grid of 1/12 of a quarter note; ties are merged;
   transposing instruments are written at sounding pitch. Slurs,
   articulation, lyrics, note spelling and layout are dropped.
2. Each part gets one of 28 instrument classes from its name
   (`spark_music/instruments.py`), or failing that its MIDI program.
3. The header comes from what's known about the piece: era from the
   composer's dates, style from a texture rule, composer if they have at
   least 15 pieces.
4. Bars are written in order: `BAR`, then `TS`/`KEY`/`TEMPO` when they
   change, then for each onset `POS`, and for each note `[INST] PITCH DUR`.

```
BOS ERA_classical STYLE_ensemble COMP_other INST_violin INST_cello
BAR TS_3/4 KEY_5 TEMPO_120 POS_0 INST_violin PITCH_72 DUR_12 INST_cello PITCH_41 DUR_36 POS_12 ...
```

## The tokens

| Kind | Count | Values | Meaning |
|---|---|---|---|
| `PAD` `BOS` `EOS` `CONT` `BAR` | 5 | | padding; start of piece; end; window continues an earlier part of the piece; new bar |
| `ERA` | 6 | renaissance, baroque, classical, romantic, modern, folk | from the composer's death year; folk = traditional |
| `STYLE` | 3 | keyboard, hymn, ensemble | idiomatic keyboard writing; block-chord hymn or part-song; ensemble score |
| `COMP` | 173 | `other` + composers with 15+ pieces | the composer |
| `INST` | 28 | piano … timpani, soprano, alto, tenor, bass, voice, other | in the header: the lineup; in a bar: which instrument the next notes belong to |
| `TS` | 63 | n/2, n/4, n/8 (1–12), n/16 (1–24), 1/1–3/1 | time signature |
| `KEY` | 24 | 0–23 | tonic pitch class, +12 for minor: `KEY_0` C major, `KEY_5` F major, `KEY_21` A minor |
| `TEMPO` | 16 | 40 … 208 | quarter notes per minute, log-spaced (~10% apart) |
| `POS` | 144 | 0–143 | onset within the bar in twelfths of a quarter: 0 downbeat, 12 second beat, 6 the "and" |
| `DYN` | 8 | ppp … fff | a dynamic marking |
| `PITCH` | 88 | 21–108 | MIDI note number: 21 the piano's lowest A, 60 middle C, 108 top C |
| `DUR` | 33 | 1 … 192 | length in twelfths of a quarter: 3 sixteenth, 6 eighth, 12 quarter, 18 dotted quarter, 24 half, 48 whole; others are triplets and long ties |

## Composer names

Composer tokens are named by `composer_label` in
`tools/build_dataset_v3.py`, from the spellings in the sources: dates,
brackets and titles removed, a full given name preferred over initials, a
plain form over an inverted one. Pieces credited to someone who wrote hymn
texts, not tunes (Fanny Crosby, John Newton, Charles Wesley, Augustus
Toplady; `TEXT_WRITERS`), are left out: the tune's real composer, and so its
copyright status, is unknown.

These fixes take effect at the next dataset build. Dataset v3.1 and the
`v3_1-50m` model keep their old names, such as `COMP_Czerny_C`, because a
model's vocabulary is fixed when it is trained.

Known remaining doubts: Elisha A. Hoffman wrote both texts and tunes, so
some of his 62 pieces may be text credits. "Samuel Wesley" in PDMX is
matched to Samuel Sebastian Wesley, though it may sometimes mean his father.
