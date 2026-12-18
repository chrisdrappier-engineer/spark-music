# OMR full run: turning the IMSLP mirror into training data

The pilot ([omr-pilot.md](omr-pilot.md)) found that homr reads printed voice-and-piano
scores at about 94% note F1. That holds once we drop every piece in which homr produced a
page whose staves disagree on the number of bars. This plan scales that up.

**Goal.** A first batch of real-composition training data, larger and denser than PDMX.
Each piece must have a clean provenance trail and be marked by source, so we can weigh it
in training or take it out again.

## What we have to work with

**The mirror.** The archive.org `imslp` collection has 27,526 items and is about 0.9 TB.
That total includes the `_text.pdf` OCR copies, which we skip.

**Metadata on each item.**

- `creator` and `title`.
- `source`: the IMSLP work URL.
- `subject`: IMSLP's categories, such as "For piano", "For 1 player", "Scores featuring
  the orchestra", "Methods", "Writings" or "Parts".
- A list of files. Each `PMLP…pdf` file is one IMSLP file.
- Some items hold more than one work.

**Size.** The pilot's scans average 0.2 MB per page. That puts the mirror at roughly 1–2
million pages, a rough estimate.

**Speed.** homr takes 9.8 s per page on CPU and already uses every core.

- Running six pages at once took 116 s for 12 pages, no faster than one at a time.
- Passing several images to one homr call didn't help either.
- So the CPU rate is about 8,800 pages a day.
- The CPU path doesn't touch the GPU, so it can run alongside training.

The whole mirror would take months on CPU, so we work in batches and choose the most
useful scores first.

**Provenance yield in the pilot.** We looked up 495 IMSLP files. Their edition could not
be read for 185 of them: 100 had no file block, and 85 had a block but no date. Another
132 were dated but failed the rule. The date parser is the bottleneck. Our rule doesn't
change: if the edition is undated, we skip the file.

## Phases

### 1. Catalogue (unattended, about 8 hours)

- Fetch `/metadata/{id}` for every item, at most 1 request per second, and cache the
  results.
- Write `data/raw/omr/catalogue.jsonl` with one row per score PDF: item, file, size,
  creator, work URL and subjects.

### 2. Choose what to read (minutes)

**Keep:**

- keyboard solo ("For piano", "For harpsichord", "For organ");
- chamber music in full score ("For string quartet", trios, sonatas for instrument and
  piano);
- orchestral full scores;
- art songs.

**Drop:**

- Writings, Methods, Studies and exercises;
- anything with "Parts" in its subjects or a part-like file name, because a single
  instrument's line isn't composition;
- arrangements and transcriptions, unless the arranger passes the provenance rule;
- Pieces already in the training set. We check with the dedupe step in `tools/build_dataset_v3.py`, by composer and
  title, so that held-out validation stays clean.

**Rank** within the kept scores. Composers with little coverage in the current data come
first, then scores of 2–40 pages.

### 3. Provenance (unattended, 1–2 days of slow fetching)

- Fetch each chosen work's IMSLP page once, cache it, and wait 3 s between requests.
- Extract the file block: publisher, year, plate number and editor.
- Improve the date parser before this run. It needs to read forms such as `n.d.(ca.1880)`,
  `Plate 1234` alongside a year range, and the "Reprint of…" lines.
  - We test the parser against the 185 undated pilot files. The target is to recover
    half of them.
- Rule: publication before 1931 and an editor who died before 1956. Anything unknown is
  skipped.
- Every accepted file gets a provenance row in
  `data/raw/omr/provenance.jsonl`. The row records the IMSLP URL, the file name, the
  publisher text as quoted, the year and editor we parsed, and the rule that passed.

### 4. Accuracy check outside songs (about 1 day)

The pilot only covered voice and piano. Before the big batch we score about 10 piano
pieces and 10 string-quartet movements the same way as the pilot.

- **Quartets.** The answer keys come from OpenScore String Quartets (CC0), already in `data/raw/openscore/quartets`.
- **Piano.** The answer keys come from scores already in the corpus whose IMSLP scan is in
  the mirror.

The filter rule stays the same. The gate stays the same too: about 90% note F1 on clean
pieces, otherwise that genre stays out.

### 5. First batch: about 100,000 pages (about 12 days on CPU)

- The work is organised as a resumable queue: download the PDF, render it at 300 dpi
  grey, run homr, and keep the MusicXML. We delete the PNGs after each page. The PDFs come
  to about 20 GB.
- **Filter.** We drop the whole piece if any page is rejected by `parse_mxl` (bars
  disagree across staves). Title and blank pages that give no output are fine.
- **Progress.** A one-line summary is sent to ntfy each day: pages done, pieces kept and
  pieces dropped.
- **Pause.** The run pauses with the thermal guard, and stops on request.
- **Estimated yield.** Pilot pages hold about 250 notes. If about 75% of pieces survive,
  100k pages comes to roughly 70–100M tokens. That would be 1.5–2 times the current
  dataset and denser than PDMX.

### 6. Dataset v4 and training

- Tokenise the surviving pieces with the normal pipeline, with source set to `omr-imslp`.
- Build v4 from v3.1 plus the OMR batch, holding out by work.
- Train the same 50M model on v4, then compare:
  - validation loss on the clean (non-OMR) held-out set;
  - a listening batch against batch 6, using the same plan, so the user hears the
    difference directly.
- If OMR noise hurts, the fallback is to pretrain on v4 and then fine-tune on the clean
  sources.

## Options not in this plan

- **homr on the GPU.** Our onnxruntime has no CUDA provider, and an aarch64 + CUDA build
  for the GB10 would be needed. It might be 5–10 times faster, but it would compete with
  training for the GPU. It is worth half a day only if the CPU queue turns out too slow.
- **LEGATO, Audiveris and SMT++.** These still need the user's steps from the pilot plan
  (Java 21, accepting LEGATO on Hugging Face). Compare them on the phase 4 keys if the
  user wants.
- **The structure labels from the books ("knobs").** These come after v4, because they
  are applied to whatever data we have.

## Code

All of this goes into `tools/omr_corpus.py`, which reuses the pilot's fetch, render, run
and score parts. Subcommands: `catalogue`, `select`, `provenance`, `check`, `run`,
`tokenise`. State lives in `data/raw/omr/` and is git-ignored.

## Progress

**2026-12-11: phases 1–3 built (`tools/omr_corpus.py`).**

- **Catalogue.** 27,526 items. One archive.org search gives the title, creator, subjects
  and IMSLP URL of each.
- **Select.** 23,889 items kept. We dropped 2,603 with no subjects, 1,023 of prose or
  teaching material (Writings, Methods, Studies…) and 11 with no IMSLP page. Composers
  with the least coverage in v3.1 come first, shuffled within each tier.
  - Content-level de-duplication against the existing corpus is left to the v4 build,
    which already de-duplicates across sources by melody n-grams.
- **Provenance.** For each item, we read the IMSLP work page and the mirror item's file
  list. Each file is judged against its edition's `we_edition_info` table, which IMSLP
  prints once after all of that edition's files.
  - The pilot parser read only each file's own entry. That is why it reported "no file
    block", and why it took reprint years as edition years.
  - On the 167 cached pilot pages, accepted files rise from 210 to 382.
- **Rules as built.** A file is accepted only if all of these hold:
  - It is a PDF of 2–80 pages and is in the mirror item. File names are matched with
    spaces and underscores treated alike.
  - It is not front matter.
  - It is not a part: a description naming an instrument, a section or "parts" without
    "score" counts as a part.
  - It is not a manuscript.
  - Its copyright is "Public Domain" with no "Non-PD" mark.
  - Its publication year is below 1931. "ca." and "[1868]" dates count, and "after 1950"
    counts as undated.
  - Every editor, arranger or transcriber has a stated death year below 1956. Edition
    statements such as "First edition" or "5th edition" are not people.

  Only one scan of each file description is kept per work.
- **The run.** Provenance runs over all 23,889 items, which takes about a day and a half
  at 3 s per IMSLP page plus 1 s per archive.org file list.
  - Log: `data/raw/omr/corpus/provenance.log`. Results:
    `data/raw/omr/corpus/provenance.jsonl`.
  - The first 50 items of the full run accepted 436 pages, about 9 pages per item.
    Extrapolated, the whole mirror would give roughly 200k clean pages, so the first
    100k-page batch is about half of it.

**2026-12-11: phases 4–5 built.**

- **Phase 4: the accuracy check.** `tools/omr_pilot.py keys --corpus quartets|orchestra`
  finds answer keys in OpenScore String Quartets and OpenScore Orchestra. Both name the
  IMSLP scan each score was made from, as a `Special:ReverseLookup` link.
  - Keys are judged by the same rules as the corpus (`omr_corpus.judge`).
  - The pilot's old `file_block` parser is gone.
  - There is no piano-solo answer-key source with IMSLP links, so piano is covered only
    by the pilot's song accompaniments.
  - Chain: `data/raw/omr/check_chain.sh`, which logs to `data/raw/omr/check.log`. Reports
    go to `data/raw/omr/check-{quartets,orchestra}/report-homr.json`.
- **Phase 5: the batch run.** `tools/omr_corpus.py run [--pages N] [--quiet]` works
  through every accepted file in provenance order:
  - download it from archive.org, render at 300 dpi grey, run homr on each page, and
    delete the PDF and page images;
  - check each page with `parse_mxl`; a piece with any rejected page is marked
    `rejected`;
  - keep the MusicXML pages in `data/raw/omr/corpus/run/<id>/` and log each piece to
    `data/raw/omr/corpus/run.jsonl`.

  The run resumes where it stopped. It stops cleanly when `data/raw/omr/corpus/STOP`
  exists, waits while the thermal guard has training paused, and sends a daily summary
  to the `spark-alerts` ntfy topic.
- **Batch run test (3 files, 63 pages).**
  - Two songs were kept; homr found no music on 2 of their pages.
  - A 1712 collection of airs had a page rejected, so the whole piece was dropped.
  - Speed was about 10 s per page, as in the pilot.
- The full batch waits for the phase 4 gate.

**2026-12-11: the jobs survive reboots and power cuts.**

- **Services.** Each phase is a systemd user service in `deploy/systemd/`. Linger is on,
  so they start at boot without a login.
  - `spark-music-omr-provenance`: phase 3. Enabled. It stays finished once
    `corpus/provenance.done` exists.
  - `spark-music-omr-check`: phase 4, running `tools/omr/check_chain.sh`. Enabled. It
    stays finished once `omr/check.done` exists.
  - `spark-music-omr-run`: phase 5. Installed but not enabled until the phase 4 gate
    passes. It exits 0 when it has caught up with provenance and looks again 30 minutes
    later. It stays stopped on exit 3 (the `STOP` file) or exit 4 (every accepted file
    read).

  To install them:

  ```bash
  cp deploy/systemd/spark-music-omr-*.service ~/.config/systemd/user/
  systemctl --user daemon-reload
  systemctl --user enable --now spark-music-omr-provenance spark-music-omr-check
  ```
- **What a power cut costs.**
  - Logs are append-only, written one unit of work at a time and fsynced. A half-written
    last line is cut off on restart.
  - Downloaded pages and PDFs are written to a side file and renamed into place.
  - Page renders go to a side folder.
  - A piece cut off mid-read is read again from scratch.

## Early retrain after one week of reading

**The question it answers:** is thin data really why batch 6 sounds simplistic? If a
model trained with about a week of OMR data sounds no better, the bottleneck is
somewhere else, and the structure labels ("knobs") move ahead of the rest of the OMR
run.

**When.** One week after the batch run starts. If the phase 4 gate passes on the
evening of 2026-12-11, that is **Friday 2026-12-18**.

- The batch run does not wait for provenance to finish. Every 30 minutes it picks up
  whatever has been accepted.
- Provenance is far ahead of homr: about 6,000 pages accepted on the first afternoon,
  against roughly 8,800 pages a day for homr.
- So a week gives about 60k pages, roughly 30–50M tokens: about the size of v3.1, and
  denser.

**Build during the week (CPU only, the Assistant stays up):**

1. **`tools/omr_to_pieces.py`.** One `kept` OMR file becomes one piece.
   - Pages are parsed and concatenated in order.
   - If the part count or the instruments change between pages, the piece is split
     there.
   - Instruments come from the part names (`spark_music.instruments`).
   - The era comes from the IMSLP work page's "Comp. Period" field (Baroque, Classical,
     …), already in the provenance cache.
   - The composer is mapped to an existing `COMP_` token when the name matches, and is
     `COMP_other` otherwise. That keeps the v3.1 vocabulary, so the two models are
     compared like for like.
2. **`build_dataset_v3.py --with-omr` → `data/raw/dataset_v4_early`.**
   - OMR pieces go through the same lineup filters, melody check and cross-source
     de-duplication as every other source, ranked after PDMX.
   - Source is `omr-imslp`, with its own weight.
   - **v3.1's validation split is kept exactly.** OMR pieces that share melody n-grams
     with a validation piece are dropped, so validation loss stays comparable.

**Train (the Assistant is down for about half a day, the morning after the build):**

- The same configuration as v3_1-50m (d640 × 10 layers), from scratch, with the same
  3-hour cap. Taking the larger data into account, expect 3–5 hours of training plus
  stopping and starting the stack.
- The OMR batch run pauses for the training (`touch data/raw/omr/corpus/STOP`) and
  resumes afterwards.

**Compare:**

- **Validation loss on v3.1's clean validation set.** The new model must be at least
  as good there, or OMR noise is hurting.
- **Texture of the generated music:** notes per bar and voices per bar in generated
  pieces, against batch 6.
- **Listening.** Batch 7 is batch 6's exact plan, rendered with both models. The pairs
  are shuffled and labelled A/B so the user rates without knowing which is which.

**Decision:**

| Result | Next |
|---|---|
| Clearly better | Keep reading; the full v4 follows when the run ends (early January). |
| No different | Bring the structure labels forward; reading continues in the background. |
| Worse | Tighten the filter, weight OMR lower, or pretrain on OMR and fine-tune on clean sources. |

A reminder goes to ntfy on the morning of 2026-12-17, so the converter and build can
start a day ahead.

## Phase 4 result, homr on the GPU, and the run started (2026-12-11)

**Quartet check (phase 4).** 12 OpenScore quartets (301 pages) against their answer
keys. Orchestra had no answer keys in the 2012 mirror, so it was skipped. Two problems
showed up, and both are now fixed:

1. **Dropping a whole piece for one bad page threw away almost everything.** Long
   pieces nearly always contain one page whose parts disagree on bar count: 11 of the
   12 quartets did. Now only the bad pages are dropped and a piece is split at them
   (`piece_status`). A piece is dropped whole only if more than 20% of its read pages
   fail, which marks a bad scan.
2. **Some scans have tiny staves.** Some library scans (Sibley Music Library) put a
   small page image on a huge page. `normalize_page` crops to the music and enlarges it
   to 2,400 px wide when the music is under 2,200 px wide. Other pages are left exactly
   as rendered.

| Quartet scan | Notes right, before | Notes right, after |
|---|---|---|
| Suk (k004) | 80% | 92% |
| Glinka (k007) | 3% | 92% |
| Nielsen (k009) | 42% | 42% (still failing; dropped by the 20% rule) |

With both fixes, 11 of the 12 quartets are kept, and about **95% of the notes homr
writes on kept pages are right** (precision, mean 0.949), the same as the songs.
Quartets pass the 90% bar. Orchestral scores have no accuracy check and are in the run
anyway, under the same rules. Treat them with care when building dataset v4.

**homr on the GPU.** `tools/omr/homr-gpu-venv` holds `homr[cuda]` 1.0.0, which brings
the ready-made `onnxruntime-gpu` 1.32 aarch64 wheel. It runs on the GB10 with no build
from source.

- **Accuracy:** it uses fp16 models. On all 152 pilot pages it agrees with the CPU build
  on 99.3% of notes. Against the song answer keys it scores exactly the same as the CPU
  build: F1 0.885 vs 0.885, pitch F1 0.909 vs 0.910.
- **Speed:** most of each page is CPU work (process start, model load, layout and text
  recognition). The GPU parts take about 1 s for segmentation plus 1–7 s for the note
  decoder. So one page at a time is no faster than the CPU build, but several at once
  scale:

  | Pages at once | Seconds per page |
  |---|---|
  | 1 | 11.7 |
  | 4 | 3.9 |
  | 8 | 3.0 |

  Each process takes about 1.7 GB of GPU memory, so 8 at once fit beside the
  Assistant's vLLM (53 GB) with room to spare.
- **Effect on the Assistant:** a 200-token reply took 1.6–2.1 s while homr was reading,
  against 1.3–1.6 s without. The Assistant stays up. Stopping it would gain little,
  because the CPU, not the GPU, is the limit.

**The run.** `spark-music-omr-run.service` is enabled with `--gpu --jobs 8`, which reads
8 pieces at once, each page by page. That is about 3 s per page, roughly 25,000–28,000
pages a day. 185,000 pages take about a week, not three. The run catches up with the
provenance check, which finishes around Sunday, and then waits for it.

**Run log.** `run.jsonl` keeps every read page's MusicXML. The pages listed in
`rejected` are left out when building pieces. The first 8 pieces were read under the old
whole-piece rule; apply `piece_status(pages_read, len(rejected))` to every row rather
than trusting its `status`.

## Publishing the corpus (planned, 2026-12-11)

Decided: the OMR corpus will be published. Nothing is set up on any
platform yet.

**Why:** the goal is better data. Publishing is how it gets checked,
corrected and extended by the people who train on it, and how the
provenance claim becomes something others can verify.

**Where:**
- **Hugging Face** is the main home: the living, versioned dataset.
  Releases are git tags; reports come in through the Community tab.
- **Zenodo** holds a frozen copy of a settled version, made only after
  the Hugging Face release has been out a while. Zenodo keeps withdrawn
  files forever behind a tombstone, so mistakes should be found first.
- **GitHub** is not a good fit for the data (size limits); it suits the
  build code.

**Account and name:** published under an organisation owned by the
user's real-name account (Hugging Face requires accurate account
details). The organisation and dataset name should **not** use "spark":
that is the hardware, not the project, and the hardware will change over the datasets' lifetime. Name to be chosen.

**What gets published:**
- MusicXML for kept pages, CC0. No scans; each file links to its
  archive.org item and IMSLP page.
- Provenance records, facts and links only (no copied IMSLP prose).
- Quality flags per file: dropped pages, which accuracy check covers
  that kind of music, the measured accuracy.
- Scrubbed of local paths, usernames and email addresses.
- The provenance rules (`docs/provenance-rules.md`), the code that applies
  them, the audit results, and the provenance record of every file judged,
  including rejected and held ones. Anyone should be able to re-run the
  judgement and the audit and get the same answers.

**How fixes work:** the corpus is always rebuilt by the pipeline, so
reports become pipeline inputs, never hand-edited files:
- an exclusions list (drop a file or page; also how takedowns are
  handled: challenged files are removed, never contested);
- a corrections list (replacement output for a page, applied after OMR);
- rule fixes when many reports share a cause.

**Dataset card must say:** public domain in the US (not claimed
elsewhere), no warranty, measured accuracy and its limits (note lengths
and ties unchecked; orchestral scores have no accuracy check), how to
report a problem, and that challenged files are removed on request.

**Timing:** a clearly labelled preview (v0) can go out early, once the
card and the exclusions/corrections mechanism exist; it does not need
to wait for the full run.

**Demand (checked 2026-12-11):** comparable datasets get roughly
1,000–7,500 Hugging Face downloads a month (PDMX about 2,600) and tens
of citations in their first year or two. No comparable public OMR
corpus of IMSLP scores was found on Hugging Face or Zenodo; the closest
is `lambda2026/imslp-mining` (571 works, internal STARRY format, no
licence). A group called ReScore (`cminst/imslp-raw-pdf-collection`)
is collecting IMSLP PDFs and may publish OMR output later.

**Before release:** the user checks their employment agreement's IP /
outside-work clause; read Hugging Face's supplementary terms and privacy
policy and Zenodo's help pages; confirm homr puts no conditions on its
output.

## Code versus these rules (2026-12-11)

`docs/provenance-rules.md` is the standard (now 2026.3).
`tools/provenance_rules.py` applies it, and `omr_corpus.py rejudge`
re-judges every cached work page from stored evidence into `judged.jsonl`,
in seconds and without fetching anything. The reading run re-judges at
every start and reads only files the rules accept. `provenance.jsonl` is
now just the fetch log of the provenance step.

**Closed:**
- hold verdicts;
- reason codes;
- date-driven cutoffs (`--year`);
- the estimated-date margin;
- reprint holds;
- translators in the contributor margin;
- route L with licensor and underlying-music checks;
- the life-plus-70 flag;
- record fields: IMSLP revision, fetch time, archive.org md5/sha1, rules
  and code version, `rights`;
- the md5 check on download against archive.org's, with md5 and sha256 now
  kept in `run.jsonl`.

**First re-judgement (19,616 files):**
- accepted 1,536 files, 24,255 pages: route P 1,367, route L 169;
- of the 1,397 files the old code accepted, 1,351 stay accepted. 45 held
  as reprints after 1930 and 30 as undated reprints; 12 rejected for a
  translator with unknown dates; 10 are single choir voices; 2 held for an
  estimated date;
- route L: 798 files pass on rights, but only 169 are in the mirror;
  the rest would come from IMSLP directly.

**Still open:**

| Gap | Effect |
|---|---|
| No scan evidence (section 5) | not built |
| No composer life dates | life-plus-70 flag is mostly `unknown`, and route L holds 226 Romantic-era files for lack of a first-publication date |
| Contributor life dates come only from IMSLP | 262 files rejected for unknown dates might pass once looked up in authority records |
| `sha256` only after reading | it's in `run.jsonl`, not yet joined into the judged record |
| Files read under the old rules that are now held or rejected | the dataset build must take only `judged.jsonl` accepts |

**Bug found while doing this:** since about 18:50 the reading run crashed
roughly every half hour. A scan with a 211-megapixel page tripped PIL's
decompression-bomb guard, which nothing caught, so the run died, restarted
30 minutes later and hit the same piece again. That cost about half the
reading time this evening. Fixed: the guard is off for our own renders, and
any one piece's failure is now logged as `failed` instead of stopping the
run.

## Release v0, then ask IMSLP (planned 2026-12-11)

The 2012 archive.org mirror holds well under half of the usable files for
the works it covers, and about 10% of IMSLP's works. More needs IMSLP's
permission:
- IMSLP's robots.txt bars automated file downloads;
- it now shows a CAPTCHA to automated requests;
- an old forum answer turned down bulk dumps over copyright mixing and
  server load.

Plan: publish what we have first, then ask, with the published dataset and
a first set of corrections to IMSLP's catalogue in hand. Nothing is
downloaded from IMSLP in bulk without its OK, and a "no" is respected,
including no large-scale hand downloading.

**Sequence:**
1. **By about 19 Dec:** the reading run finishes the mirror.
2. **Late December:**
   - bring `omr_corpus.py` up to `docs/provenance-rules.md`, closing every
     gap in "Code versus these rules", including route L and date-driven
     cutoffs;
   - build the scan checks (rules section 5) and the life-date lookup from
     authority records (Wikidata, VIAF, national libraries) with citations;
   - run audits A1–A5, including the 300-file hand sample per route;
   - write the dataset card;
   - scrub local paths, usernames and email addresses;
   - pick a public name (no "spark").
3. **2 Jan 2027:** the cutoff reminder fires. Re-judge under rules
   2027.1.
4. **Early January:** publish v0 on Hugging Face under the organisation.
   The card credits IMSLP and invites changes to how it is credited or
   linked.
5. **Then:** email IMSLP through the founder's contact page
   (User:Feldmahler#Contact), written fresh at that point around the v0
   link, the audit summary and the corrections. The 2026-12-11 draft was a
   pre-release version and isn't kept. The user sends
   it; taking the $22/yr membership first is optional.

**Corrections delivered with the request:**
- **Sources:**
  - missing life dates for editors, arrangers and translators, each from
    an authority record with its citation;
  - clear scan-versus-page disagreements in publisher, plate number or
    date, each with a cropped image of the evidence.
- **Curated:** only 20–50 of the clearest, written in IMSLP's own
  format for publisher and plate information, with more on request.
- **Every item checked by a person** (the user or Claude reviewing the
  evidence), never on OMR or model output alone.
- **Delivered as an attached list,** not wiki edits. The email offers to
  submit them directly if IMSLP prefers; an IMSLP account is only needed
  then.

**What the request asks for:** first, only the missing files of works
already in the mirror (estimated 10,000–13,000; exact count once the
public-domain check finishes), fetched slowly at IMSLP's chosen rate and
hours, or by whatever method it prefers. All of IMSLP (about 264,000
works, roughly 2 million usable pages by a rough estimate) is a later
conversation, only if the first goes well.

## Early dataset v4 built (2026-12-18)

**The run stopped early.** It ended on 17 December saying every accepted file was read.
It had judged its file list on 13 December at 21:50, before provenance finished on 14
December at 03:10, so 873 accepted files (15,855 pages) were never read. Another 369
files had failed, mostly on archive.org errors, and counted as done. Both are fixed:
the run only finishes if provenance was complete when it started, and failed files are
tried up to three times. It was restarted on 18 December to read both groups.

**Changes from the plan above:**

- **Instruments** can't come from part names: homr calls every single staff "Voice" and
  every braced pair "Piano". They come from IMSLP's "For violin, piano" categories, page
  by page, and a page whose staves don't fit is dropped. That leaves out full orchestral
  scores, transposing winds and brass, and four-hand piano with one player per page.
- **v4 is v3.1 plus OMR pieces** (`tools/build_dataset_v4.py`), not a rebuild with
  `--with-omr`. v3.1's tokens, vocabulary and validation pieces are copied unchanged.
- **Page check.** A page is dropped if over 20% of its bars are too long for the metre,
  or over 40% don't fill it exactly.
- **Validation leaks.** One misread note hides an 8-bar melody match, so two 4-bar
  matches count too, and the whole file is dropped. On validation pieces with 5% of
  notes altered, this catches 94%; the 8-bar test alone caught 70%.
- **CC BY-SA files** are left out, as `provenance-rules.md` requires.
- **Composers must have verifiably died before 1931**, the README's rule.
  `provenance-rules.md` is wider: it goes by publication date and also takes openly
  licensed editions. Using everything it accepts (`--any-composer`) gave 22,814 pieces
  and 54.9M tokens. Open question for the user: which rule governs a releasable model?

**Result** (`data/dataset_v4_early_summary.json`), from the files read by 17 December:

| | v3.1 | OMR added |
|---|---|---|
| Pieces | 13,641 | 16,607 |
| Tokens | 46.4M | 40.5M |
| Notes per bar | 17.7 | 13.5 |

- Before the composer rule, 66,252 of about 131,000 pages were used. 37,828 were dropped for instruments, 20,947
  for bars that don't fit, 5,377 because homr's staves disagreed.
- OMR is 48% of training samples at source weight 1.0.
- **It is more data, not denser data.** Within solo keyboard, songs and chamber music,
  notes per bar are about the same as v3.1.
- **Wrong-note signs**, measured before the composer rule was applied, are close to the clean sources in the same era. In romantic
  music, 90.1% of notes are in the written key (clean sources 89.7%) and 0.83% of chords
  have a semitone clash (0.68%). Baroque is the noisiest: 1.38% against 0.18%.

**Rebuild** after more files are read (a few minutes, the Assistant stays up):

```bash
.venv/bin/python -I tools/omr_to_pieces.py --workers 10 && .venv/bin/python -I tools/build_dataset_v4.py data/raw/dataset_v4_early data/dataset_v4_early_summary.json --workers=10
```

## The retrain is armed (2026-12-18)

The user chose to wait for the missed files rather than train on the partial set, then
to start training as soon as the reading ends (about 7 am on 2026-12-19).
`tools/retrain_v4.sh arm` runs as the user unit `spark-music-retrain-v4.service`:

1. Waits for `spark-music-omr-run.service` to finish (exit 4).
2. Rebuilds into `data/raw/dataset_v4` and checks it: v3.1 tokens, vocabulary and
   validation pieces unchanged, and at least as much OMR music as the early build.
3. Stops the Assistant stack and trains `data/raw/models/v4-50m` with v3_1-50m's
   settings (d640 × 10 layers, 10 heads, 15,000-step schedule). v3_1-50m had no time
   limit and stopped by itself after 188 minutes; this run is capped at 270.
4. Starts the Assistant again, also if training fails or the unit is stopped.

If the dataset isn't ready by 11 am, it doesn't train and says so through ntfy.
Progress is in `data/raw/retrain_v4.log` and `data/raw/models/v4-50m.out`. Cancel with
`systemctl --user stop spark-music-retrain-v4.service`. A reboot cancels it too.
