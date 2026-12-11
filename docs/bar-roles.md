# Bar roles: a vocabulary for composing bar by bar

This is the working vocabulary for the bar-by-bar interface. Each bar the model writes, and each bar you rate, gets a **role** that says what job the bar does in its phrase. A **join** says how one phrase connects to the next.

It comes from page-by-page notes on five public-domain English textbooks (see [composition-books.md](composition-books.md)). The notes are in `data/raw/books/concepts_english.{md,jsonl}`, which is gitignored: 5,202 concepts from 1,338 pages. The wording below is ours. Each reference gives the book and its printed page:

| Short | Book |
|---|---|
| GM | Goetschius, *Exercises in Melody-Writing* (1900) |
| GH | Goetschius, *Homophonic Forms* (1898) |
| PF | Prout, *Musical Form* (1893) |
| PA | Prout, *Applied Forms* (1895) |
| MF | Macpherson, *Form in Music* (1915) |

The references come from Gemma's notes, not from a re-read. Check the page before quoting a book on a detail.

## The frame: the 8-bar period

All five books agree on one default unit. It's eight bars made of two four-bar phrases. The first phrase (**antecedent**, Prout's **fore-phrase**) ends open. The second (**consequent**, Prout's **after-phrase**) ends closed (GM 35, 39; PF 15). Prout calls the eight bars a *sentence*, and Goetschius calls them a *period*. Both mean the same thing here.

Bars also have weight. They alternate light and heavy, and the even bars (2, 4, 6, 8) are usually the heavier ones that the line leads into (MF 11, 13). So the cadence bars, 4 and 8, are the strongest. A pickup before bar 1 isn't counted as a bar (GH 30).

## Roles

| Bar | Role | What the bar does | Sources |
|---|---|---|---|
| 1 | **Opening** | States the motive, the smallest unit with one accent, and sets the key. It may start with a pickup. | PF 9, 27, 44; GH 30; PA 45 |
| 2–3 | **Continuation** | Develops the motive by exact **repetition** (same notes) or **sequence** (the same shape moved up or down). | GM 41–42; PF 78 |
| 4 | **Half cadence** (open) | Rests on the dominant, landing on the accented beat with a tone of the V chord. Usual alternatives: an **inverted** cadence (V–I with the tonic not in the bass), an **interrupted** cadence (V to something other than I), or a full cadence in a nearby key. Prout calls this slot the *middle cadence*. | GM 39, 45, 63; PF 27, 91, 102, 110, 197 |
| 5 | **Answer** | Starts the consequent. In **parallel** construction it repeats bar 1 (or bars 1–2). In **contrasting** construction it's new material. | GM 35–36, 43, 73 |
| 6 | **Continuation** | Same as bars 2–3, often a sequence that heads toward the cadence. | GM 51, 54 |
| 7 | **Approach** | Sets up the close. The bass moves toward V, usually from IV or from a note next to the dominant. | GH 12, 34 |
| 8 | **Full cadence** (closed) | Ends on the tonic, on the accented beat, after the dominant. | GM 12, 35; PF 15, 21; GH 32 |

Two variants of the cadence bars:

- **Feminine ending:** the final chord lands on a weak beat after the accent. It softens the close. A Polonaise uses it for all its main cadences (PF 27, 31, 36; PA 53; MF 10).
- **Weaker close:** an inverted cadence with a feminine ending is too weak to end a sentence, so another phrase has to follow (PF 107; PA 33).

## Joins and extensions

These change the frame. They're the controls for "link these bars" and "make this phrase longer or shorter".

| Join | What happens | Sources |
|---|---|---|
| **Overlap** (elision) | The last, heavy bar of one phrase is also the first bar of the next, so the period becomes 7 bars. | PF 17, 38, 136, 138 |
| **Drop a bar** | Remove a light bar to make a 7-bar phrase. | PF 17; PA 2 |
| **Insert a bar** | Add a light bar, usually just before the cadence, to make a 5-bar phrase. Adding a heavy bar works better in the after-phrase. | PF 17, 107, 129; PA 2 |
| **Extend the cadence** | Repeat or lengthen the final cadence. | PF 17, 118, 120 |
| **Codetta** | A few bars after a closed cadence that confirm it. | PF 148, 210 |
| **Link** | Connecting bars with no cadence of their own that lead into the next phrase or section. | PF 204, 229, 303; MF 41 |
| **Concealed cadence** | When a phrase repeats, keep the rhythm moving through its cadence bar so the close doesn't stop the music. | GH 27, 32, 49, 66, 75, 133 |
| **Intro bars** | The piece's characteristic accompaniment figure before the melody enters. They aren't counted in the first phrase. | PA 57 |
| **Second period** | Phrases 3–4 echo phrases 1–2. The middle cadence (end of phrase 2) can be heavier, on the tonic of a related key. | GM 77; GH 125 |

## What this means for the interface

Built (Compose tab in the player, `spark_music/studio.py`; roles and frames are data in `spark_music/roles.json`). Points 1, 2 and 4 are in. Of the joins, the studio has: repeat a bar (fills the slot), **Extend** (repeat the last one or two bars as extra bars; after a close they are an appendix), and **Write instead** (the model writes an extra bar: deceptive close, insertion or appendix). Extra bars don't move the frame on; a deceptive close moves it back one slot so the approach and close come again. Overlap and dropping a bar are not built. The role checks are rough pitch-class tests, used to rank candidates, never to block one.

1. **Generate by slot.** Ask the model for a bar with a role (for example, "bar 4, half cadence, G major, answer to bars 1–3"). Offer 3–4 candidates per slot, in the style of the historical dice games: several interchangeable bars per position.
2. **Ratings get a label.** Each rated bar is stored with its role and position, so preference pairs compare like with like: two half cadences, not a half cadence against an opening.
3. **Joins are buttons, not generation.** Overlap, insert, drop, extend, codetta and link change the frame. The model then fills the new slots.
4. **Start with the 8-bar period.** Add the double period (16 bars) once 8 bars work.

## Koch (1787, 1793)

H. C. Koch, *Versuch einer Anleitung zur Composition*, vols. 2 and 3 (Leipzig 1787, 1793), read page by page in German (notes in `data/raw/books/concepts_koch.*`, 2,766 notes). Page numbers below are printed pages: K2 = vol. 2, K3 = vol. 3. His account agrees with the English books and adds detail at the level of the bar:

| Koch | Here | What he says | Pages |
| --- | --- | --- | --- |
| *Einschnitt* | light break (bars 2, 6) | an incomplete thought that must join another part; in plain phrases it is two bars | K2 359, 376, 391; K3 73, 88 |
| *Absatz* | phrase ending (bar 4) | a complete thought that can't close the period, so more is expected | K2 351, 359; K3 73 |
| *Quintabsatz* / *Grundabsatz* | half cadence / phrase ending on I | ends on the V or the I triad; before a main theme the *Quintabsatz* is preferred, since a *Grundabsatz* leaves no harmonic change | K2 428; K3 57, 104, 393 |
| *Cadenz*, *Schlusssatz* | full cadence | the only ending that closes the whole | K2 358, 371, 376 |
| *enger Satz* | the plain 4-bar phrase | complete in its fourth bar (two bars of a compound metre) | K2 379, 387 |
| *erweiterter Satz* | phrase with extra bars | extended by repetition, appendix or insertion, but still felt as its plain length | K2 377, 429, 437, 460 |
| *Wiederholung eines Tactes / zweyer Tacte* | Extend | repeat a middle bar, not the first; repeat two bars (an *Einschnitt*); if one light break is repeated, repeat the matching one too | K2 425, 439, 441; K3 155, 174, 178, 184 |
| *Anhang* | appendix | added after a complete phrase to confirm it: repeat the cadence bars, or a new member that closes in the key | K2 435, 441, 451, 453; K3 191–193, 216 |
| *Trugschluss* | deceptive close | another note in place of the expected final tone, used to extend the close | K2 457–459 |
| *Parenthese* | insertion | incidental parts inserted between members of a phrase | K2 464; K3 218, 236 |
| *zusammengeschobener Satz* | (not built) | two thoughts pushed together into one phrase; used in 16-bar pieces | K2 349, 453; K3 69, 71 |

## Still open

- **German books not yet in:** Riepel, the Lexikon, Siegmeyer, C. P. E. Bach.
- **Compression (*zusammengeschobener Satz*) and overlap** aren't in the studio yet; both need a bar to fill two slots at once.
- **Larger frames:** Koch's two-period pieces (first period to the dominant, second back home, K2 237; K3 69, 111) need a key change, which the studio can't do yet.
- **Bar-weight check:** the light/heavy rule needs checking on our own training data before the generator relies on it.
- **Gemma notes have errors:** for example, one note says a feminine ending means "a phrase ending in a minor key" (PF 15). The table only uses claims that several pages agree on.
