# OMR pilot: can printed public-domain scores become training data?

Written 2026-12-11. Status: planned, not started.

## Why

The v3.1 model writes simple, thin music because that is mostly what it was
trained on, and there isn't enough of anything better:

- **Small:** 46 M tokens (13,641 pieces). The 50M model's validation loss
  stopped improving around step 10,000 of 16,000 (0.568 → 0.576) while
  training loss kept falling. It saw the data about 11 times and began to
  memorize it. A bigger model or longer run on the same data won't help.
- **Thin:** 60% of tokens are PDMX (user-entered MuseScore files), and 43% of
  those pieces average under 12 notes per bar. 22% of all tokens have no
  composer (traditional tunes and hymns). Bach, Beethoven and Mozart together
  are about 24%. The densest source, OpenScore Orchestra (34 notes per bar),
  is only 90 movements.

The real repertoire exists in print, in public-domain editions, as scans.
Optical music recognition (OMR) reads scans into notes. The pilot finds out
whether that is accurate enough, and fast enough, to grow the training set
several times over with real compositions.

## Source: the IMSLP mirror on the Internet Archive

- The Internet Archive's `imslp` collection holds a 2012 mirror of IMSLP:
  **27,526 works**, 600 ppi PDFs, each file named after its edition (for
  example `PMLP01969-FChopin_Etudes,_Op.10_ReineckeEd.pdf`). Standard archive.org
  downloads, the same route `read_books.py` already uses: no bot check involved.
- IMSLP itself puts a bot check on bulk downloads. We don't go around it. Any
  file needed only from IMSLP is downloaded by hand, as with DTA.
- About 13,700 more pre-1926 scores sit in other archive.org collections
  (University of Toronto Faculty of Music, Boston Public Library and others).
  These are a later source, not part of the pilot.

**Provenance rule** (the same as for the books, so the model stays releasable):
the edition was published before 1931, and its editor died before 1956.
IMSLP hosts some editions that are public domain only in Canada, so each file
is checked. The archive item gives the IMSLP page (`source`), and the file name
gives the editor. Edition years come from that IMSLP page, looked up a few at a
time. A file whose edition can't be dated is left out.

## OMR tools to compare

| Tool | How it works | Licence | Notes |
| --- | --- | --- | --- |
| **Audiveris** 5.x | classical pipeline (staff and symbol detection), MusicXML out | AGPL-3.0, actively maintained | needs Java 21; the Spark has Java 8 |
| **homr** | staff detection plus a transformer per staff, MusicXML out | AGPL-3.0, actively maintained | Python; piano capable |
| **LEGATO** (v1) | end-to-end transformer for the whole page, ABC out | code MIT, weights MIT (trained on PDMX-Synth) | Hugging Face access is gated with automatic approval; LEGATO-2 is gated with a non-standard licence, so it's not used |
| **SMT++** | end-to-end full-page transformer, piano-form | MIT | open weights are only for single systems and string quartets; full-page weights are gated with manual approval |

AGPL only matters if we distribute the tool. Running it locally to read scans
is fine, and its output (notes from public-domain scores) isn't covered.
oemer (MIT) is left out: it has had no updates since April 2025.

## Answer keys

The pilot needs scans for which we already know the right notes:

1. **OpenScore Lieder and Quartets:** every score records the IMSLP file it was
   copied from (for example `IMSLP #603446`), so we have the exact edition the
   transcriber read. Pick about 20 songs (voice and piano) and 5 quartet
   movements. Their scans are downloaded by hand from IMSLP if they aren't in
   the archive mirror.
2. **NIFC Chopin:** the Chopin Institute encodings have named first editions.
   Add about 5 piano pieces whose editions are in the mirror.
3. **Mutopia:** each LilyPond file names its source edition. Add about 5 dense
   piano pieces (Bach, Beethoven).

That's about 35 works, roughly 150 pages, mostly the piano-heavy textures the
model lacks.

## What we measure

Everything goes through our own path: OMR output → `score.py` → REMI tokens.
That way the numbers describe what the model would actually see.

- **Note accuracy:** per bar, align the OMR bar with the answer-key bar and take
  the F1 of (onset, pitch) pairs. Report it per tool and per texture (piano,
  voice and piano, quartet).
- **Structure:** whether the bar count matches, and whether the time and key
  signatures are right.
- **Self-check without an answer key:** the share of bars whose durations add up
  to the time signature. This is what lets us filter the large unchecked set
  later, so we see how well it predicts errors on the answer-key set.
- **Throughput:** pages per hour on the Spark, for each tool, alongside the
  Assistant's Gemma model and on its own.
- **Yield:** tokens per page that pass the existing dataset filters, and notes
  per bar, to confirm this material is denser than what we have.

## Decision

- **Go**: if the best tool gets ≥ 90% note F1 on piano pages and throughput
  allows the whole mirror in a few weeks. Then build the full pipeline:
  provenance check, OMR, self-check filter, dedupe against the existing
  sources, and a v4 dataset.
- **Use with filtering**: if the best tool gets 75–90% and the self-check
  reliably separates good pages from bad ones. Keep only pages that pass.
- **Stop**: below 75%, or if the self-check can't tell good pages from bad. We
  write up what failed, and look at fine-tuning an OMR model on our own
  rendered scores instead.

Rough upside if it works: 27,500 works at about 20 pages each, perhaps half
passing provenance and the checks. At a few thousand tokens per page that is
several hundred million tokens, around 10× the current set, and almost all
of it real composition. The pilot replaces this guess with measured numbers.

## What the user needs to do

- Install Java 21 for Audiveris (needs sudo):
  `sudo apt install openjdk-21-jre-headless`. Or skip Audiveris and run the
  pilot with the Python tools only.
- Accept LEGATO's terms on Hugging Face (automatic approval). The access token
  goes through `spark-secrets`, not into a file here.
- Download the answer-key scans that aren't in the archive mirror (around 25
  PDFs) by hand from IMSLP. I'll list the exact IMSLP numbers.

## Steps

1. Build the answer-key list (OpenScore, NIFC, Mutopia) and find each source
   scan in the mirror. List the rest for manual download.
2. Install homr and LEGATO in their own virtual environments (`tools/omr/`),
   plus Audiveris if Java is there.
3. Write `tools/omr_pilot.py`: run each tool on each page, convert the output to
   tokens, score it against the answer key, and write a report (JSON plus a short
   Markdown summary).
4. Run it, then read the worst pages by eye to see what kind of mistakes each
   tool makes.
5. Decide (go / filter / stop) using the thresholds above, and record why.

## Results: homr, 2026-12-11

Run: `tools/omr_pilot.py keys|fetch|run|score data/raw/omr/pilot --tool homr` (report in
`data/raw/omr/pilot/report-homr.json`, not committed).

- **Keys.** 20 OpenScore Lieder songs had a scan in the archive.org mirror, at most 30
  pages long, from an edition that is clearly public domain. Most of the songs we skipped
  sit in large collections, or their edition could not be dated.
- **Pages and speed.** 155 pages at 9.8 s per page on CPU, which is about 8,800 pages a
  day on the Spark.
  - 24 pages gave no output. Those we checked were title or blank pages.
  - homr read 6 pages whose staves disagree on the number of bars. `parse_mxl` rejects
    these ("parts disagree on measure count").
- **Accuracy.** Note F1 (onset + pitch, over the aligned span) has a mean of 0.885 over
  all 20 songs, or 0.894 weighted by notes. Pitch-only F1 is 0.91.
- **The self-check that works.** The bar-length check never fired: every OMR bar fitted.
  The rejected-page check does work as a self-check:

  | Songs | Count | Mean F1 |
  |---|---|---|
  | No page rejected | 15 | 0.936 |
  | Any page rejected | 5 | 0.73 |

  The worst clean song is k011 (0.72). Its scan is the SATB + piano version and the key
  is not, so the low score is an edition mismatch, not an OMR error. Without it, the
  clean songs average 0.952.
- **Decision: go, with the filter.** We drop every piece in which any page is rejected,
  which keeps about 75% of pieces at about 94% note F1.
- **Caveats.**
  - The sample is small (20 songs), all voice + piano, mostly from the 19th century.
  - F1 checks onsets and pitches only, not durations, ties or voices.
  - Piano solo, chamber music and orchestral scores are untested.
  - LEGATO, Audiveris and SMT++ were not run; their steps in "What the user needs to
    do" still stand.
