"""Read scanned book pages: OCR text and page image together, with every change logged.

    python3 -I tools/read_books.py read  data/raw/books/<slug> FIRST LAST --lang de --out DIR
    python3 -I tools/read_books.py score TRUTH_DIR DIR [DIR ...]

Gemma 4 (the Assistant's model, Apache 2.0) gets the page image and Internet
Archive's OCR of that page. It is told to correct the OCR, not to rewrite it.
The two models fail differently. The OCR fails visibly: garbage, lost lines.
Gemma fails silently: fluent text with a word swapped ("Demohngeachtet",
nevertheless, became "Demnach", therefore). So every difference between the
OCR and Gemma's text is classified:

  fixed    the OCR words were not plausible (not seen 3+ times in the whole
           book's OCR), so Gemma replacing them is expected
  filled   Gemma added words where the OCR had none (lost lines)
  changed  Gemma replaced words the OCR read plausibly: flagged for review
  dropped  Gemma left out words the OCR read plausibly: flagged for review

`score` compares outputs with hand transcriptions (word error rate after
normalising long s, umlaut spellings and line-break hyphens).
"""
from __future__ import annotations

import argparse
import base64
import difflib
import gzip
import json
import re
import subprocess
import tempfile
import time
import unicodedata
import urllib.request
from collections import Counter
from pathlib import Path

URL = "http://127.0.0.1:18002/v1/chat/completions"
MODEL = "gemma-4-26b-a4b-nvfp4"
PLAUSIBLE = 3  # times a word must appear in the book's OCR to count as a real word

PROMPT = {
    "de": """This is a page of a German book printed in {year} in Fraktur. Below is OCR text of the page,
which is accurate where it reads but loses or garbles some lines.

OCR:
<<<
{ocr}
>>>

Using the page image, output the page's text with the OCR errors corrected.
Rules:
- Keep every word the OCR read correctly exactly as it is. Change a word only where the image clearly shows something different.
- Where the OCR lost or garbled a line, read that line from the image.
- Never paraphrase, modernise or improve the wording. Keep the original spelling (seyn, bey, nöthig, Aehnlichkeit, würken).
- Write long ſ as s. Keep umlauts as printed.
- Keep the running head, page number, § numbers and footnotes. Join words hyphenated across lines.
- If a word cannot be read, write [?]. For printed music write [MUSIC]. Do not describe music that is not there.
Output only the text.""",
    "en": """This is a page of an English book printed in {year}. Below is OCR text of the page.

OCR:
<<<
{ocr}
>>>

Using the page image, output the page's text with the OCR errors corrected. Keep every word the OCR read
correctly exactly as it is; change a word only where the image clearly shows something different; never
paraphrase. Join words hyphenated across lines. Keep headings and example labels (Ex. 23). For printed
music write [MUSIC]. If a word cannot be read, write [?]. Output only the text.""",
}


# ------------------------------------------------------------------ text

def normalise(text: str) -> str:
    """Spelling-neutral form for comparison: long s, umlaut spellings, line-break hyphens."""
    t = unicodedata.normalize("NFC", text)
    t = t.replace("ſ", "s").replace("ͤ", "e")          # a + combining e above -> "ae"
    t = re.sub(r"[-⸗=¬]\s*\n\s*", "", t)                     # words hyphenated across lines
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue")):
        t = t.replace(a, b)
    return t


def tokens(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+|\d+", normalise(text))


def book_vocab(ocr_text: str) -> Counter:
    return Counter(tokens(ocr_text))


def plausible(word: str, vocab: Counter) -> bool:
    return len(word) >= 3 and not word.isdigit() and vocab[word] >= PLAUSIBLE


def kept(word: str, new: list[str]) -> bool:
    """Whether an OCR word survives in the corrected span: as is, with Fraktur long s
    misread as f put right ("fie" -> "sie"), or as a fragment joined into a longer word."""
    s = word.replace("f", "s")
    return any(x in (word, s) or (len(x) > len(word) and (x.startswith(word) or x.endswith(word)))
               for x in new)


def classify(ocr: list[str], new: list[str], vocab: Counter) -> list[dict]:
    """Every difference between the OCR tokens and the corrected tokens, labelled.

    A difference is flagged only when a word the OCR read plausibly is gone from
    Gemma's version of that span; "lost" lists those words."""
    out = []
    sm = difflib.SequenceMatcher(None, ocr, new, autojunk=False)
    for op, i1, i2, j1, j2 in sm.get_opcodes():
        if op == "equal":
            continue
        a, b = ocr[i1:i2], new[j1:j2]
        lost = [w for w in a if plausible(w, vocab) and not kept(w, b)]
        if op == "insert":
            kind = "filled"
        elif op == "delete":
            kind = "dropped" if lost else "fixed"
        else:
            kind = "changed" if lost else "fixed"
        out.append({"kind": kind, "ocr": " ".join(a), "now": " ".join(b), "at": i1, "lost": lost})
    return out


def wer(ref: list[str], hyp: list[str]) -> float:
    """Word error rate: edit distance over reference length."""
    d = list(range(len(hyp) + 1))
    for i, r in enumerate(ref, 1):
        prev, d[0] = d[0], i
        for j, h in enumerate(hyp, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (r != h))
    return d[len(hyp)] / max(len(ref), 1)


# ------------------------------------------------------------------ book files

def page_ocr(book: Path) -> list[str]:
    """Internet Archive's OCR split into pages (hOCR search text + page index), or the
    PDF's own text layer when the scan has no page-split OCR (the Cornell scans)."""
    if (book / "ia_pageindex.json.gz").exists():
        t = gzip.open(book / "ia_searchtext.txt.gz", "rt").read()
        idx = json.load(gzip.open(book / "ia_pageindex.json.gz", "rt"))
        return [t[a:b] for a, b, *_ in idx]
    out = subprocess.run(["pdftotext", "-layout", str(book / "scan.pdf"), "-"], check=True,
                         capture_output=True, text=True).stdout
    return out.split("\f")


def render(book: Path, page: int, dpi: int = 150) -> bytes:
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run(["pdftoppm", "-f", str(page), "-l", str(page), "-r", str(dpi), "-png", "-singlefile",
                        str(book / "scan.pdf"), f"{tmp}/p"], check=True)
        return Path(f"{tmp}/p.png").read_bytes()


def ask(image: bytes, prompt: str) -> tuple[str, float]:
    body = {"model": MODEL, "temperature": 0, "max_tokens": 3000, "messages": [{"role": "user", "content": [
        {"type": "image_url", "image_url": {"url": "data:image/png;base64," + base64.b64encode(image).decode()}},
        {"type": "text", "text": prompt}]}]}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)["choices"][0]["message"]["content"].strip(), time.time() - t


# ------------------------------------------------------------------ commands

def read(book: Path, first: int, last: int, lang: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    meta = json.loads((book / "ia_meta.json").read_text())
    year = str((meta.get("result", meta)).get("date", ""))[:4]
    pages = page_ocr(book)
    vocab = book_vocab((book / "ia_ocr.txt").read_text())
    for p in range(first, min(last, len(pages)) + 1):
        if (out / f"p{p}.txt").exists():  # resumable
            continue
        ocr = pages[p - 1]
        text, dt = ask(render(book, p), PROMPT[lang].format(year=year, ocr=ocr))
        changes = classify(tokens(ocr), tokens(text), vocab)
        flags = [c for c in changes if c["kind"] in ("changed", "dropped")]
        (out / f"p{p}.ocr.txt").write_text(ocr)
        (out / f"p{p}.txt").write_text(text)
        (out / f"p{p}.changes.json").write_text(json.dumps(
            {"page": p, "counts": Counter(c["kind"] for c in changes), "flags": flags,
             "changes": changes}, indent=1, ensure_ascii=False))
        print(f"p{p}: {dt:.0f}s, {len(tokens(text))} words, "
              + ", ".join(f"{k} {v}" for k, v in sorted(Counter(c['kind'] for c in changes).items())), flush=True)


NOTES = """You are reading page {page} of a music composition treatise: {book}.
Text of the page (OCR; printed music comes out as noise, ignore it):
<<<
{text}
>>>
List the composition concepts this page defines, explains or gives rules for, as JSON:
{{"concepts": [{{
  "term": "<the term exactly as the book writes it>",
  "kind": "<one of: phrase role, cadence, joining technique, melody, rhythm, harmony, form, other>",
  "says": "<what this page says about it, 1-3 sentences in your own words. Only a definition if the page defines it; often it is a rule, an effect or a technique>",
  "bar_level": "<what it means for choosing or joining single bars or short phrases (which bar, how many bars, what it must do), or null>",
  "examples": ["<example labels on this page, e.g. Ex. 23>"]}}],
 "printed_page": "<the page number printed on the page, or null>"}}
One concept per idea: if the page says that something affects how phrases join or separate, that is a "joining technique" concept of its own.
Only what this page actually says. If the page has no composition content (title, index, music only), return {{"concepts": []}}.
Output only JSON."""


def ask_text(prompt: str) -> tuple[str, float]:
    body = {"model": MODEL, "temperature": 0, "max_tokens": 2500,
            "messages": [{"role": "user", "content": prompt}]}
    req = urllib.request.Request(URL, json.dumps(body).encode(), {"Content-Type": "application/json"})
    t = time.time()
    with urllib.request.urlopen(req, timeout=600) as r:
        return json.load(r)["choices"][0]["message"]["content"].strip(), time.time() - t


def parse_json(raw: str) -> dict:
    s = raw.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        return json.loads(s)
    except ValueError:
        return {"concepts": [], "parse_error": raw[:2000]}


def notes(book: Path, out: Path, first: int = 1, last: int | None = None, text_dir: Path | None = None) -> None:
    """Concept notes per page from the page text (for books whose OCR is good: English, DTA),
    or from corrected text written by `read` (text_dir/pN.txt) where there is one.
    Resumable: pages already done are skipped."""
    out.mkdir(parents=True, exist_ok=True)
    row = next((r for r in (book.parent / "sources.tsv").read_text().splitlines()
                if r.startswith(book.name + "\t")), "")
    title = " — ".join(row.split("\t")[2:4]) or book.name
    pages = page_ocr(book)
    for p in range(first, (last or len(pages)) + 1):
        f = out / f"p{p:04d}.json"
        if f.exists():
            continue
        corrected = text_dir / f"p{p}.txt" if text_dir else None
        text = corrected.read_text() if corrected and corrected.exists() else pages[p - 1]
        if len(re.findall(r"[A-Za-zÀ-ž]{3,}", text)) < 40:  # blank, plate or music-only page
            f.write_text(json.dumps({"page": p, "concepts": [], "skipped": "little text"}))
            continue
        raw, dt = ask_text(NOTES.format(page=p, book=title, text=text[:12000]))
        d = {"page": p, **parse_json(raw)}
        f.write_text(json.dumps(d, indent=1, ensure_ascii=False))
        print(f"{book.name} p{p}: {dt:.0f}s, {len(d.get('concepts', []))} concepts"
              + (" PARSE ERROR" if "parse_error" in d else ""), flush=True)


def score(truth: Path, outs: list[Path]) -> None:
    for t in sorted(truth.glob("*.txt")):
        page = re.search(r"p(\d+)", t.stem).group(1)
        ref = tokens(t.read_text())
        for d in outs:
            for f in sorted(d.glob(f"*p{page}.*txt")):
                print(f"{t.stem:12s} {str(f.relative_to(d.parent)):40s} WER {wer(ref, tokens(f.read_text())):6.1%}")


def term_key(term: str) -> str:
    """Group spellings of one term: case, articles, plurals, hyphens."""
    t = re.sub(r"[^a-z0-9 ]", " ", term.lower().replace("-", " "))
    words = [w for w in t.split() if w not in ("the", "a", "an", "of")]
    return " ".join(w[:-1] if len(w) > 4 and w.endswith("s") and not w.endswith("ss") else w for w in words)


def merge(books: list[Path], out: Path) -> None:
    """All concepts from the books' notes, one row each, plus a summary grouped by kind and term."""
    rows = []
    for b in books:
        for f in sorted((b / "notes").glob("p*.json")):
            d = json.loads(f.read_text())
            for c in d.get("concepts", []):
                if isinstance(c, dict) and c.get("term"):
                    rows.append({"book": b.name, "page": d["page"], "printed": d.get("printed_page"), **c})
    with open(out.with_suffix(".jsonl"), "w") as g:
        for r in rows:
            g.write(json.dumps(r, ensure_ascii=False) + "\n")
    groups: dict[tuple, list] = {}
    for r in rows:
        groups.setdefault((r.get("kind") or "other", term_key(r["term"])), []).append(r)
    lines = [f"# Concepts from {len(books)} books: {len(rows)} notes, {len(groups)} terms\n"]
    for kind in ("phrase role", "cadence", "joining technique", "melody", "rhythm", "harmony", "form", "other"):
        gs = sorted(((k, v) for k, v in groups.items() if k[0] == kind), key=lambda kv: -len(kv[1]))
        if not gs:
            continue
        lines.append(f"\n## {kind} ({len(gs)} terms)\n")
        for (_, key), rs in gs:
            where = ", ".join(sorted({f"{r['book'].split('-')[0]} {r.get('printed') or 'p' + str(r['page'])}" for r in rs})[:6])
            lines.append(f"- **{rs[0]['term']}** ×{len(rs)} ({where})")
            for r in rs[:3]:
                lines.append(f"  - {r.get('says') or r.get('definition', '')}"
                             + (f" *Bars:* {r['bar_level']}" if r.get("bar_level") else ""))
    out.with_suffix(".md").write_text("\n".join(lines) + "\n")
    print(f"{len(rows)} notes, {len(groups)} terms -> {out.with_suffix('.md')}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("read")
    r.add_argument("book", type=Path); r.add_argument("first", type=int); r.add_argument("last", type=int)
    r.add_argument("--lang", default="de", choices=sorted(PROMPT)); r.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("score")
    s.add_argument("truth", type=Path); s.add_argument("outs", type=Path, nargs="+")
    n = sub.add_parser("notes")
    n.add_argument("book", type=Path); n.add_argument("--out", type=Path, required=True)
    n.add_argument("--first", type=int, default=1); n.add_argument("--last", type=int)
    n.add_argument("--text", type=Path, help="directory of corrected pages from `read` (pN.txt)")
    m = sub.add_parser("merge")
    m.add_argument("books", type=Path, nargs="+"); m.add_argument("--out", type=Path, required=True)
    a = ap.parse_args()
    if a.cmd == "merge":
        merge(a.books, a.out)
    elif a.cmd == "read":
        read(a.book, a.first, a.last, a.lang, a.out)
    elif a.cmd == "notes":
        notes(a.book, a.out, a.first, a.last, a.text)
    else:
        score(a.truth, a.outs)
