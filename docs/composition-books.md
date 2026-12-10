# Composition books

Old composition treatises, read for design input. They give the roles a bar
or phrase can play (opening, continuation, half cadence, cadence, sequence),
how phrase units join, ways to measure phrase quality, and a few labelled
example phrases. They are not a rules engine and not bulk training data.

## Copyright rule

Every book must be published before 1931 (public domain in the US as of 2026)
and its author must have died before 1956 (public domain under life+70). Use
original editions or pre-1931 translations only. Modern translations are
under copyright and must not be consulted or fed to a model. This covers
Mann's Fux (1943), Baker's Koch (1983) and the English Schoenberg. Ideas are
free to use. Copying wording or musical examples into data we publish is
what needs the rule.

## Downloaded (2026-12-10)

The files are in `data/raw/books/<slug>/` (gitignored):

- `scan.pdf`: the Internet Archive scan.
- `ia_ocr.txt`: Internet Archive's OCR text.
- `ia_meta.json`: the item's metadata.

`data/raw/books/sources.tsv` lists the Internet Archive id of each scan. I
checked each date against the scan's title page.

| Slug | Book | Published | Author died | Pages |
|---|---|---|---|---|
| goetschius-melody-1900 | Goetschius, *Exercises in Melody-Writing* | 1900 (Schirmer) | 1943 | 136 |
| goetschius-homophonic-1898 | Goetschius, *The Homophonic Forms of Musical Composition* | ©1898, this printing 1901 | 1943 | 264 |
| prout-form-1893 | Prout, *Musical Form* | 1893 (Augener) | 1909 | 284 |
| prout-applied-1895 | Prout, *Applied Forms* | 1895 (Augener) | 1909 | 328 |
| macpherson-form-1915 | Macpherson, *Form in Music*, revised edition | 1915 (first edition 1908) | 1941 | 308 |
| koch-versuch-1-1782 | Koch, *Versuch einer Anleitung zur Composition*, vol. 1 | 1782 | 1816 | 407 |
| koch-versuch-2-1787 | Koch, *Versuch*, vol. 2 | 1787 | 1816 | 481 |
| koch-versuch-3-1793 | Koch, *Versuch*, vol. 3 | Leipzig 1793 | 1816 | 487 |
| riepel-anfangsgruende-1752 | Riepel, *Anfangsgründe zur musicalischen Setzkunst* | 1752– | 1782 | 244 |
| reicha-melodie-1814 | Reicha, *Traité de mélodie* | Paris 1814 | 1836 | 230 |
| kirnberger-menuettencomponist-1757 | Kirnberger, *Der allezeit fertige Polonoisen- und Menuettencomponist* (dice game) | 1757 | 1783 | 47 |

The Internet Archive OCR is good enough to read for every text, including the
Fraktur in Koch, which the Bayerische Staatsbibliothek digitized. Musical
examples come out as noise and need the page images.

## Not yet found

- Czerny, *School of Practical Composition*, English edition (1848): not on
  Internet Archive.
- Mozart's *Musikalisches Würfelspiel* (K. 516f): on IMSLP. Download it by
  hand, because IMSLP files sit behind a disclaimer page.
- Fenaroli, *Regole*, and the Neapolitan partimenti: on IMSLP, also by hand.

## Tools

- `pdftoppm`: installed. Turns PDF pages into images.
- Tesseract language models from `tessdata_best` (Apache 2.0), including
  `deu_latf` and `script/Fraktur`, in `~/.local/share/tessdata`. The
  Tesseract program itself needs `sudo apt install tesseract-ocr`. It is only
  a fallback now that the Internet Archive OCR has proved good.
- Gemma 4 26B-A4B (Apache 2.0, reads images). The Assistant already runs it,
  so it reads pages and writes notes without stopping the Assistant.
- Mistral Small 3.2 24B Instruct (Apache 2.0, reads images). Already in the
  Hugging Face cache (45 GB). Cross-checks notes on the books that aren't in
  English.
