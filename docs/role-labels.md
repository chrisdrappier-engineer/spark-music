# Role labels: every training bar gets a role, by rule

The studio asks for a bar by role: opening, half cadence, full cadence and so on (see
[bar-roles.md](bar-roles.md)). Until now the model never saw roles in training. It
wrote bars blind, and the studio ranked them afterwards. These labels are the training
side of that vocabulary. Each bar of the training data gets one role, so the model can
learn what a half cadence bar looks like in real music. The studio can then ask for one
directly, using the same roles as `spark_music/roles.json`.

The labels come from rules, not from hand labelling. The rules turn the books'
definitions into checks on notes:

- the English textbooks' 8-bar period;
- Koch's *Einschnitt*, *Absatz*, *Cadenz*, *Wiederholung*, *Anhang* and *Trugschluss*.

They are rough on purpose: every bar gets a role, and the evidence is kept so the rules
can be checked.

## How a piece is labelled (`spark_music/labels.py`)

1. **One time line.** Bars are laid end to end, with each bar's length taken from its
   metre, so a note held over a bar line still sounds in the next bar.
2. **Key.**
   - The key signature allows a major key and its relative minor. The minor wins when
     the final bass note, the opening bass note and the raised leading tone point to it.
   - If the piece ends on a chord that is on neither key, the final chord names the key.
     This catches modal pieces, Renaissance and early Baroque, which often end on the
     signature's V, ii or IV.
3. **Cadences.** Every bass onset in a bar is a possible arrival.
   - From the arrival to the bar line, the bass must stay on the chord and the sounding
     notes must be mostly chord tones.
   - The arrival has to stop the music. Its longest note must be clearly longer than
     the notes that led to it, or nothing must move for a while after it. One more
     crotchet in a run of crotchets is not a stop, but a held note over a moving
     accompaniment is.

   | Cadence | Before | Arrival |
   |---|---|---|
   | **full_cadence** | V in the bass | tonic triad over the tonic |
   | | IV in the bass (plagal, counted weaker) | tonic triad over the tonic |
   | | V of the dominant or of the relative key | that key's tonic (Koch's first period ends in V) |
   | **half_cadence** | not already on V | V triad over the dominant, on a strong beat, held |
   | **deceptive** | V in the bass | VI |

   A half cadence is not counted when the V resolves to I on the very next downbeat;
   that V is the approach, not a pause.
4. **Phrases.** A dynamic programme splits the piece into phrases that end on cadences.
   It prefers 4-bar phrases (Koch's *enger Satz*) and then 8, 6 and 5. A phrase with no
   cadence at its end costs extra. This keeps a stray V chord mid-phrase from being
   taken for a close.
5. **Roles inside a phrase.**

   | Role | Rule |
   |---|---|
   | opening | first bar of a phrase |
   | answer | first bar of a phrase after a half cadence (the consequent) |
   | incision | second bar of a phrase of 4+ bars (Koch's *Einschnitt*) |
   | approach | bar before a full cadence |
   | half_cadence / full_cadence / deceptive | the phrase's last bar, by its cadence |
   | extension | a bar that repeats the bar before exactly (*Wiederholung eines Tactes*) |
   | appendix | after a full close: a short phrase that closes again, or bars that only hold the tonic chord or rest (*Anhang*) |
   | continuation | everything else |

Run over a dataset with `tools/label_roles.py <dataset> <summary.json>`. It writes
`<dataset>/roles.jsonl`, one line per piece in `pieces.jsonl` order, holding the roles
and the cadences found. Tests: `tests/test_labels.py`, which covers an 8-bar period,
the appendix, the deceptive close, extension, V in motion and a relative-minor ending.

## Dataset v3.1, 2026-12-11

`data/role_labels_v3_1_summary.json`: 13,641 pieces, 940,600 bars, about 2 minutes on 8
cores.

**Role shares**

| Role | Share of bars |
|---|---|
| continuation | 35.9% |
| incision | 20.7% |
| opening | 15.0% |
| answer | 9.3% |
| full cadence | 5.7% |
| approach | 5.0% |
| half cadence | 4.6% |
| appendix | 2.0% |
| deceptive | 1.0% |
| extension | 0.7% |

**Pieces ending on a full close** (a full cadence in the last 6 bars with notes, or an
appendix after one):

| Source | Share |
|---|---|
| All | 77% |
| PDMX (hymns, songs, short keyboard pieces) | 81% |
| Mutopia | 72% |
| NIFC Polish | 65% |
| OpenScore Lieder | 61% |
| OpenScore Orchestra | 59% |
| NIFC Chopin | 51% |
| OpenScore Quartets | 49% |

The rules work best on short, plainly cadenced pieces. They miss the most in long,
continuous movements, where the texture keeps moving through the close.

**Phrases.** About 240,000 phrases, of which 169,000 are 4 bars long. Only about 107,000
phrases end on a detected cadence, and 53,000 of those cadences fall on bar 4 of the
phrase.

**Most "phrases" are really 4-bar groups.** Where no cadence is found, the dynamic
programme still cuts the music every four bars, because of its length preference. In
those groups opening, incision and continuation are positions in a 4-bar unit
(hypermeter), not heard phrase functions. That is still useful to the model, since bar
weight in 4s is real (bar-roles.md, "bar-weight check"). But the roles are only as good
as the cadences.

## Known limits and next checks

- **Cadences inside moving textures** (quartets, orchestra, Chopin) are often missed.
  The closure test needs a held arrival or a gap.
- **Modulation.** Only closes in the dominant and relative keys are tried. A piece's
  middle section in another key is read against the home key.
- **Pickups.** A pickup bar is counted as bar 1 of the first phrase.
- **Ear spot check.** A listening page plays short excerpts and asks plain questions
  ("how does it feel when it stops: finished / paused / surprised / nothing?"). The
  answers measure how often the rules match what a listener hears, per role. It is not
  built yet.
- **Use in training.** A `ROLE_x` token after each `BAR` in dataset v4, or in the early
  retrain if it is ready in time. In the studio, the slot's role is then given to the
  model instead of only ranking its bars afterwards.
