# Provenance rules

**Rules version:** 2026.3 (written 2026-12-11; valid for judgements made in
calendar year 2026)

This document is the standard every score in the OMR corpus must meet. The
code is judged against this document, not the other way round: if they
disagree, the code is wrong. It is published with the dataset.

This is a careful reading of US copyright rules by the project, not legal
advice. Questions we can't settle ourselves are listed at the end.

## 1. What we claim

A file is accepted by one of two routes, and its record says which.

**Route P, public domain** (section 3):

> The music in this scan was published before 1931, so it is in the public
> domain in the United States as of 2026, and our transcription of it adds
> no new copyright.

**Route L, open licence** (section 3a):

> The rights holder released this score under an open licence that allows
> transcription and redistribution, and we follow its conditions.

For route P we do **not** claim public-domain status anywhere else. A
per-file flag (section 6) gives our best evidence for life-plus-70
countries, as information only. Route L files rely on the licence, which
applies worldwide.

## 2. Verdicts

Every file gets exactly one verdict:

| Verdict | Meaning |
|---|---|
| **accept** | Meets every rule, with the evidence recorded. |
| **hold** | Might qualify, but evidence is missing or conflicting. Not published. Can become accept when new evidence (for example, from the scan itself) settles it. |
| **reject** | Fails a rule, or is out of scope. |

Uncertain means hold, never accept. Every verdict carries a reason code from
section 8.

## 3. The US public-domain rule

**R1. Published long enough ago.** In the US, a work published in year Y
enters the public domain on 1 January of year Y + 96. For judgements in 2026,
the edition must have been published in **1930 or earlier**. The cutoff moves
forward every 1 January (section 10).

Why this is enough: everything printed in that edition was published when
the edition was. That includes the composer's music, the editor's markings,
the arranger's arrangement and the song text with any translation. Works
published anywhere before the cutoff are public domain in the US, including
foreign works: restored foreign copyrights only cover works whose US term
had not already run out.

**R2. The date is the date of the edition in the scan.** It is not the
composition date or the first edition of the work. The date comes from the
IMSLP edition entry for the file (Publisher Info).
- A range ("1926–27") counts as its latest year.
- "after 1920" or no year at all means undated: **hold** (reason
  `edition-undated`).
- **Estimated dates**, such as "n.d. [1888]", "(ca. 1850)" or a date worked
  out from a plate number, must be at least **5 years before the cutoff**: 1925
  or earlier in 2026. A later estimated date gets **hold**
  (`estimated-date-near-cutoff`).

**R3. Reprints.** Some IMSLP entries say the scan is a later reprint of an
older edition, in a "Reprinted" field.
- A **reprint dated before the cutoff** qualifies under R1 by its own date.
- A **reprint after the cutoff, or undated,** gets **hold** (`reprint-after-cutoff`
  or `reprint-undated`). This covers modern reprints such as Dover or Kalmus.
  - The music in an unaltered reprint is still public domain, but a reprint
    may add new material: new editing, prefaces or translations.
  - Release from hold requires evidence from the scan (section 5) that the
    music pages reproduce the original edition without new editorial work.
  - Our transcription only covers music pages; prefaces and front matter are
    never transcribed.

**R4. Published, not manuscript.** Manuscripts, autographs and holographs are
**rejected** (`manuscript`). Unpublished works follow different rules, and a
scan of a manuscript is not a published edition.

**R5. IMSLP agrees.** IMSLP's copyright field for the file must say "Public
Domain", with no "Non-PD" flag for any country.
- Files under a Creative Commons or other licence don't qualify by this
  route (`not-public-domain-on-imslp`). They may qualify by route L
  (section 3a).
- This is corroboration, not the basis of the claim. IMSLP's tag must agree
  with R1–R3, and never overrides them.

**R6. IMSLP still lists it.**
- The file must appear on the work's IMSLP page as it is today. A file or
  page that has since been removed may have been taken down for copyright
  reasons, so it is **rejected** (`removed-from-imslp`).
- The file we transcribe must be the one in the 2012 archive.org mirror that
  matches the listed file (`not-in-mirror` otherwise).

## 3a. The open-licence route

Some scores on IMSLP are recent: new editions of old music, or original
works by living composers. Their rights holders have released them under an
open licence. These can be used if the licence allows it and came from the
right person.

**L1. Allowed licences.**

| IMSLP licence tag | Allowed | Goes into |
|---|---|---|
| Creative Commons Zero 1.0 | yes | the main CC0 corpus |
| Public Domain (dedicated) | yes | the main CC0 corpus |
| Creative Commons Attribution 3.0 / 4.0 | yes | the CC BY subset |
| Creative Commons Attribution-ShareAlike 3.0 / 4.0 | yes | the CC BY-SA subset |
| any NonCommercial or NoDerivs variant, "Performance Restricted", or any other licence | no | rejected (`licence-not-allowed`) |

- NonCommercial conflicts with a possible model release.
- NoDerivs forbids derived works, and a transcription is one.

**L2. The licence came from the rights holder.** A licence only counts if
the person who granted it owned the rights:
- for an original work, the **composer**;
- for a new edition of older music, the **editor or typesetter** of that
  edition, and only for their own edition.

The record must name the licensor, with evidence tying them to the work:
- IMSLP's edition entry naming them as composer, editor or publisher;
- and, where the score prints one, the licence notice on the score itself,
  checked under section 5.

How the tie is shown, from IMSLP's own file entry ("PDF typeset by …,
uploaded by …"):
- the entry declares the uploader's role ("typeset by editor", "by
  arranger", "by composer"), and the edition credits a person in that role;
- or the named maker is a person the edition credits (as editor, arranger,
  translator, or a person named as publisher, as composers publishing
  their own work are);
- or the uploader's user name contains a credited person's name ("Pwesenauer"
  for Peter WesenAuer);
- the composer counts only when named in full as the maker. A user name that
  merely contains a famous surname proves nothing.

If the licensor can't be tied to the work, the verdict is **hold**
(`licensor-unverified`). An uploader applying a licence to someone else's
work proves nothing.

**L3. The underlying music is free too.** An editor can only license their
own contribution. For a new edition of someone else's music, the music
itself must be free by one of:
- the licensor composed it;
- it was first published before the route P cutoff (R1, with R2's rules
  for estimated dates);
- the composer died before 1900. This is a wide margin, used for music
  first published from old manuscripts in modern editions. It's also on the
  lawyer list (question 6). Until composer life dates are looked up, the
  evidence is IMSLP's period for the composer: Medieval, Renaissance,
  Baroque or Classical. Romantic and later composers need a first
  publication date, or their dates.

Arrangers, transcribers and translators credited in the edition, other than
the licensor, must also be shown free: dead before 1900.

Otherwise, **hold** (`underlying-music-unclear`).

**L4. No arrangements of protected music.** An arrangement or translation of
a work that is still protected is **rejected**
(`arrangement-of-protected-work`), whatever licence the arranger chose.

**L5. Credit is carried through.** For CC BY and CC BY-SA files, the record
keeps:
- the licence and version;
- the licensor's name as they give it;
- the source link.

Every transcription carries that credit in its own metadata, and the
subset ships an attribution list.

**L6. The other rules still apply.**
- R4: handwritten manuscripts stay out, for OMR quality as much as law.
- R6: IMSLP still lists the file, and we have the exact file.
- Section 5's scan checks look for the licence notice and for any
  conflicting notice.
- The scope rules apply as for route P.

## 4. Extra margin: contributors

Beyond what US law requires, we reject a file if any named **editor,
arranger, transcriber or translator** died in 1956 or later, or if their dates
are unknown (`contributor-after-1955`, `contributor-dates-unknown`).

- **Why:** this costs about 14% of otherwise-accepted files (218 of 1,565 at the time of writing). In return it
  removes the cases most likely to draw a complaint from a European rights
  holder or estate, since life-plus-70 countries protect these contributions
  until 70 years after death.
- **Not a gate:** the composer and lyricist. Their death dates go into the
  life-plus-70 flag (section 6), not this rule. Older music can be US public
  domain while a recently deceased composer's work is still protected in
  Europe, and the flag says so.
- **Not people:** edition statements such as "Urtext", "first edition" or
  "composer" in a contributor field.

**Scope note:** a file holding a single choir voice ("Alto", "Bass") is a
part, like an instrument part (`instrument-part`).

## 5. Evidence from the scan itself

IMSLP's metadata is entered by volunteers and can be wrong. Before release,
every accepted file is also checked against its own pages: title page, first
music page and any page with printed notices.

- **S1. Copyright notices.** A printed notice dated in or after the cutoff
  year means **reject** (`notice-after-cutoff`). This includes "Copyright",
  "©", "Copyright renewed", "Eigentum des Verlegers", "Propriété de
  l'éditeur" and their equivalents. A notice with no readable year means
  **hold**.
- **S2. Publisher and plate match.** The publisher and plate number printed on
  the scan must be consistent with the IMSLP edition entry. A clear mismatch,
  for example a different publisher, or a scan showing a later edition, means
  **hold** (`scan-disagrees-with-metadata`).
- **S3. Reprint evidence.** For R3 holds, the scan must show the original
  publisher's engraving and no new editorial credit. Only then can the hold
  become accept.

Readings from text recognition or a model are only trusted where their
accuracy has been measured against hand-checked pages (section 9).

## 6. Life-plus-70 flag (information only)

Each route P file carries `lifeplus70` (route L files don't need it):
- `likely`: every named person (composer, lyricist, editor, arranger,
  translator) died in 1955 or earlier;
- `no`: someone died in 1956 or later;
- `unknown`: some dates are missing.

The dataset card says this flag is not a legal claim.

## 7. What we publish, and what we don't

- **We publish:**
  - our transcriptions as MusicXML, in up to three subsets:
    - **main corpus, CC0:** route P files, plus route L files under CC0 or
      dedicated to the public domain;
    - **CC BY subset:** under CC BY 4.0, with an attribution list;
    - **CC BY-SA subset:** under CC BY-SA 4.0, with an attribution list.
      Version 3.0 material may be adapted under 4.0. The subsets are never
      merged, so nobody using the CC0 corpus takes on another licence by
      accident;
  - the provenance record for every file, including rejected and held ones
    with their reasons;
  - this document;
  - the code that applies it.
- **We don't publish:**
  - the scans themselves; records link to them;
  - IMSLP's page text. Records keep facts only: dates, names, plate numbers
    and links to the exact page revision. Facts are not copyrightable, and
    the revision link lets anyone see what we saw.
- **Our transcriptions** are machine output with no new human authorship, so
  we don't believe they carry copyright of their own. CC0 settles it either
  way for the main corpus. For the CC BY and CC BY-SA subsets, the original
  licence's conditions pass through to our transcriptions.

## 8. The record for every file

Each judgement records enough for anyone to redo it and get the same answer:

| Field | What it holds |
|---|---|
| `source.ia_item`, `source.ia_file` | the archive.org item and file |
| `source.sha256`, `source.ia_md5` | the PDF's checksum, and archive.org's own checksum, which must match |
| `source.imslp_file_id`, `source.imslp_page` | the IMSLP file number and work page |
| `source.imslp_revision`, `source.fetched_at` | the page revision we read and when; we keep the page itself privately |
| `facts` | every field a rule used: edition year and how it was stated, estimate or not, reprint details, contributors and their dates, IMSLP copyright tag |
| `scan_evidence` | the section 5 findings: notices found, publisher and plate read, and which tool read them |
| `verdict`, `reason` | accept, hold or reject, and the reason code |
| `rights` | the verdict on rights alone, before availability (`not-in-mirror`) and duplicate checks, so files we may fetch from IMSLP later can be counted |
| `rules_version`, `code_version` | this document's version and the code's git commit |
| `route` | P (public domain) or L (open licence) |
| `licence`, `licensor`, `licence_evidence` | route L only: the licence and version, who granted it, and what ties them to the work (L2) |
| `lifeplus70` | the section 6 flag, route P only |

Reason codes: `ok`, `edition-undated`, `estimated-date-near-cutoff`,
`edition-after-cutoff`, `reprint-after-cutoff`, `reprint-undated`,
`manuscript`, `not-public-domain-on-imslp`, `removed-from-imslp`,
`not-in-mirror`, `contributor-after-1955`, `contributor-dates-unknown`,
`notice-after-cutoff`, `notice-undated`, `scan-disagrees-with-metadata`,
`licence-not-allowed`, `licensor-unverified`, `underlying-music-unclear`,
`arrangement-of-protected-work`.
Scope reasons, not about copyright: `not-pdf`, `instrument-part`,
`front-matter`, `page-count`, `duplicate-scan`, `excluded-on-request`.

## 9. Audits

Every release goes through all of these before publication, and the results
are published with it.

**A1. Re-run from evidence.** All records are re-judged from the stored
evidence with the current code. Any verdict that changes without a rules or
code change is a bug.

**A2. Independent judge.** A second judge is written from this document alone,
by a different agent that has not seen our code. It runs on every record.
- Every disagreement is resolved by reading the evidence.
- Each resolution becomes a test, and where needed this document is clarified.
- A release needs zero unresolved disagreements.

**A3. Random-sample audit.** At least **300 accepted files** are drawn at
random for each route, spread across era, publisher country and source.
- Each is checked by hand against a checklist: the IMSLP page revision, the
  scan's title and first pages, and every rule above.
- If none is wrong, we can state with 95% confidence that fewer than 1% of
  accepted files are wrong. That statement goes on the dataset card.
- If any is wrong: fix the rule or code, re-judge everything, and draw a
  fresh sample.

**A4. Risk-category review.** Every accepted file in a known risk group is
checked individually, not just sampled:
- estimated dates within 15 years of the cutoff;
- any edition with a reprint field;
- any file with a translator or arranger;
- posthumous first editions, where the edition date is after the composer's
  death;
- route L files whose licensor is not the composer, meaning new editions of
  other people's music.

**A5. Measured tools.** Any text recognition or model used in section 5 is
scored against the A3 hand-checked pages. Its readings count only for the
kinds of page where it scored well.

## 10. Changes and the yearly cutoff

- **Changing a rule:**
  - bumps the version;
  - adds a line to the change log below;
  - re-judges every record from stored evidence;
  - publishes a list of every verdict that changed.
- **Every 1 January** the cutoff moves forward a year, as version YYYY.1.
  Holds and rejects caused only by the date are re-judged, and some become
  accepts. Nothing already accepted can become a reject from the cutoff alone.
- **Takedowns and complaints:**
  - a challenged file is removed and added to the exclusions list
    (`excluded-on-request`), without contesting it;
  - the complaint is logged, without personal details;
  - if it shows a rule gap, the rule is fixed and everything re-judged.

## 11. Open questions for a lawyer

To settle before the first public release, or to state honestly on the card
if unsettled:
1. Do IMSLP's terms of use, or EU database rights in its catalogue, limit
   publishing facts extracted from IMSLP pages?
2. Is the 2012 archive.org mirror's provenance (how it was made and under
   what terms) sound enough to rely on? The alternative is re-fetching each
   file from IMSLP itself.
3. Is "machine transcription adds no copyright" safe to say in the EU, or
   only in the US?
4. Could an unaltered modern reprint carry any protection for its layout in
   some country, even where the music doesn't?
5. Does training a model on CC BY-SA transcriptions make the model, or its
   output, subject to share-alike? Until this is answered, the BY-SA subset
   is published but not used for any model meant for release.
6. In the US, music left unpublished until 1978–2002 can be protected until
   2047. Does that touch old manuscripts first published in modern editions,
   and is L3's "composer died before 1900" margin enough?
7. Is IMSLP's licence tag plus a printed notice on the score enough proof
   that the licensor holds the rights?

## Change log

- **2026.3** (2026-12-11): the code now applies these rules
  (`tools/provenance_rules.py`, re-judged from cached pages by `omr_corpus.py
  rejudge`). Records how L2's tie is shown and L3's period evidence, adds
  the `rights` field, and treats single choir voices as parts.
- **2026.2** (2026-12-11): adds route L, openly licensed files (section
  3a), with separate CC BY and CC BY-SA subsets, and lawyer questions 5–7.

- **2026.1** (2026-12-11): first written version. It differs from the rules
  the provenance code currently applies; see "Code versus these rules" in
  `docs/omr-full-run.md`.
