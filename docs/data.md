# Training data and datasets

The model trains only on scores whose composition is verifiably out of
copyright. This page covers how scores are selected and turned into tokens.
Where each source comes from, and the credit it asks for, is in
[data/ATTRIBUTION.md](../data/ATTRIBUTION.md).

## Selecting scores from PDMX

[PDMX](https://arxiv.org/abs/2409.10831) (CC BY 4.0) holds about 254k
MuseScore scores in MusicXML. Uploaders' "public domain" tags cover their
engravings, not the compositions, and include pop, film and game
arrangements. So the composer decides:

- `tools/fetch_composers.py` pulls every composer on Wikidata (CC0) with life
  dates.
- `tools/filter_pdmx.py` keeps a score only if its composer died before 1931
  (`safe`) or it is a traditional tune (`trad`). It first drops modern-genre
  scores, media, franchise and jazz titles, scores naming an arranger who
  isn't out of copyright, and lyricist-only credits.
- Names are matched in several ways:
  - in full;
  - by initials ("J. S. Bach");
  - with 19th-century abbreviations expanded ("Chas.", "Wm.") or dropped
    ("Rev.");
  - by partial given names ("J. Lincoln Hall" = Joseph Lincoln Hall).

  Every person a name could mean must be out of copyright.
- Scores with no composer stay out. Few of them have two-hand texture, and
  they include film, game and musical arrangements.

Counts are in `data/pdmx_selection_summary.json`.

## Datasets v1 and v2

`tools/build_dataset.py` takes keyboard scores: piano, or up to two
harpsichord, organ or piano parts. From `safe` composers only, it also takes
ensemble scores of 2–6 parts (quartets, choirs, songs, trios) and folds them
onto the keyboard. It keeps scores with real two-hand texture and reads them
with `spark_music/score.py`, a fast MusicXML reader on a 1/12-quarter grid
that sounds transposing instruments at concert pitch. It writes REMI-style
tokens (`spark_music/tokens.py`): `BAR`, time signature, key, tempo, `POS`
(onset in the bar), dynamics, `PITCH` and `DUR`.

Each piece starts with up to three tags:
- an **era** tag from the composer's death year: renaissance before 1630,
  baroque before 1770, classical to 1820, romantic to 1900, early modern to
  1930, folk for trad;
- a **style** tag:
  - `keyboard`: idiomatic piano writing;
  - `hymn`: hymns, chorales and part-songs in block chords, found by a
    texture classifier fitted on 19 known hymn writers vs. 7 piano composers
    (97% accurate);
  - `ensemble`;
- a **composer** tag, for composers with 15 or more pieces.

`KEY` tokens say major or minor, using `analysis.label_modes`, because the
score's key signature rarely says which.

Training samples pieces by length × style weight: keyboard 1, ensemble 0.5,
hymn 0.35. Hymns were a quarter of the first model's data; they are now 6% of
what it sees.

**Copyright melody check.** Some pieces are weakly attributed: `trad`, or a
name matched only by abbreviation or partial given names. The top line of
each of these is compared with every score by a composer who is or may be in
copyright, and an 8-bar match drops the piece.

**Provenance.** Each piece gets a manifest entry (PDMX path and id, composer
string, status, Wikidata id, style) in `data/raw/dataset_v2/pieces.jsonl`.
Counts go to `data/dataset_v2_summary.json`, and the first model's set is in
`data/dataset_summary.json`.

| | first model | v2 |
|---|---|---|
| pieces | 4,838 | 9,858 |
| tokens | 8.2M | 16.9M |
| classical era | 0.43M | 1.09M |
| idiomatic keyboard / hymn / ensemble tokens | 6.1M / 2.0M / 0 | 6.2M / 2.0M / 8.7M |
| pieces labelled minor | (not labelled) | 1,373 |

## Dataset v3: real instruments

`tools/build_dataset_v3.py` builds v3, with counts in
`data/dataset_v3_summary.json`. Provenance per piece, with `source`,
`licence` and credit, goes to `data/raw/dataset_v3/pieces.jsonl`.

v3 has 12,561 pieces and 40.4M tokens from five sources:
- PDMX;
- OpenScore Lieder, String Quartets and Orchestra (CC0);
- Mutopia (public domain and CC BY). Its MIDI is read by `spark_music/midi.py`,
  with bar lines taken from the LilyPond sources by `tools/scan_mutopia.py`.

Ensembles keep their real instruments:
- each part gets one of about 28 instrument classes
  (`spark_music/instruments.py`);
- the piece's lineup goes into its prefix (`INST_violin INST_viola INST_cello`);
- an `INST` token names the instrument whenever it changes, and at the start
  of every bar.

Pieces are de-duplicated across sources by 8-bar melody passages.

**v3.1** (`--with-nifc`, counts in `data/dataset_v3_1_summary.json`) adds the
Chopin Institute's CC BY 4.0 Humdrum collections, read by
`spark_music/kern.py`. It has 13,641 pieces and 46.4M tokens.

**Role labels.** `tools/label_roles.py` gives every bar of a dataset a role
(`<dataset>/roles.jsonl`); see [role-labels.md](role-labels.md). They aren't
tokens yet.

**Next: OMR data.** Public-domain IMSLP scans from the archive.org mirror,
read with homr, are being added as source `omr-imslp`; see
[omr-full-run.md](omr-full-run.md).

## Commands

All downloads go in `data/raw/`, which is gitignored. Extract PDMX to
`data/raw/pdmx/` first.

```bash
.venv/bin/python -I tools/fetch_composers.py data/raw/wikidata/composers.json
.venv/bin/python -I tools/filter_pdmx.py data/raw/pdmx/PDMX.csv data/raw/wikidata/composers.json \
    data/raw/pdmx/selected.csv data/pdmx_selection_summary.json
.venv/bin/python -I tools/build_dataset.py data/raw/pdmx/selected.csv data/raw/dataset_v2 data/dataset_v2_summary.json

# dataset v3 (fetch Mutopia first: tools/fetch_mutopia.py, then tools/scan_mutopia.py)
.venv/bin/python -I tools/build_dataset_v3.py data/raw/dataset_v3 data/dataset_v3_summary.json [--with-nifc]
```
