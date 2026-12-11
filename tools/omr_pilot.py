#!/usr/bin/env python3
"""OMR pilot: how well does optical music recognition read public-domain scans?

See docs/omr-pilot.md. The answer keys are OpenScore Lieder scores, each of
which names the IMSLP file it was transcribed from. We find that exact scan in
the Internet Archive's IMSLP mirror, run OMR on it, and compare the notes.

    omr_pilot.py keys  OUT [--n 40] [--max-pages 6]  pick songs, resolve their scans
    omr_pilot.py fetch OUT                            download the scans from archive.org
    omr_pilot.py run   OUT [--tool homr]              OMR every page
    omr_pilot.py score OUT [--tool homr]              compare with the answer keys

OUT holds keys.json, pdf/, pages/<key>/p-N.png, <tool>/<key>/p-N.musicxml and
report-<tool>.json. IMSLP is only asked for work pages (to learn which file an
IMSLP number is, its page count and edition), slowly and cached; the scans
themselves come from archive.org.
"""

from __future__ import annotations

import argparse
import glob
import json
import random
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from spark_music.score import ScoreError, parse_mxl  # noqa: E402

sys.path.insert(0, str(ROOT / "tools"))
import omr_corpus  # noqa: E402

UA = "spark-music-research/0.1 (OMR pilot; slow, cached)"
CORPORA = {"lieder": ROOT / "data/raw/openscore/lieder/scores",
           "quartets": ROOT / "data/raw/openscore/quartets/scores",
           "orchestra": Path.home() / "spark-music-source-research/openscore-orchestra/data"}
TOOLS = {"homr": ROOT / "tools/omr/homr-venv/bin/homr"}
PAUSE = 3.0


def get(url: str, cache: Path | None = None, binary: bool = False):
    if cache and cache.exists():
        return cache.read_bytes() if binary else cache.read_text(encoding="utf-8", errors="replace")
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=120) as r:
        data = r.read()
        final = r.geturl()
    time.sleep(PAUSE)
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name(cache.name + ".part")  # never leave half a file after a power cut
        tmp.write_bytes(data)
        tmp.replace(cache)
    return (data if binary else data.decode("utf-8", "replace")), final


def imslp_number(mxl: str) -> int | None:
    try:
        z = zipfile.ZipFile(mxl)
        name = next(n for n in z.namelist() if n.endswith((".xml", ".musicxml")) and "META" not in n)
        m = re.search(rb"IMSLP #(\d+)|Special:ReverseLookup/(\d+)", z.read(name))
        return int(m.group(1) or m.group(2)) if m else None
    except (OSError, StopIteration, zipfile.BadZipFile):
        return None


_BY_WORK: dict | None = None


def work_key(url: str) -> str:
    return urllib.parse.unquote(url.split("/wiki/", 1)[-1]).replace(" ", "_").lower()


def ia_items_for(work: str) -> list[str]:
    """Mirror items for an IMSLP work URL, from the corpus catalogue (omr_corpus.py catalogue)."""
    global _BY_WORK
    if _BY_WORK is None:
        _BY_WORK = {}
        path = ROOT / "data/raw/omr/corpus/items.jsonl"
        if path.exists():
            for line in open(path):
                it = json.loads(line)
                if it.get("work"):
                    _BY_WORK.setdefault(work_key(it["work"]), []).append(it["item"])
    return _BY_WORK.get(work_key(work), [])


def ia_find(fname: str, work: str, creator: str) -> tuple[str, str] | None:
    """The archive.org IMSLP-mirror item holding this file name, if any. Items are
    found by the work's title (names have changed a little since 2012), then the
    file list is checked for the exact file."""
    title = urllib.parse.unquote(work.rsplit("/", 1)[1]).replace("_", " ")
    title = re.sub(r"\s*\([^)]*\)\s*$", "", title)          # drop "(Composer, Name)"
    words = [w for w in re.findall(r"[^\W\d_]{3,}", title)][:5]
    if not words:
        return None
    q = f'collection:imslp AND creator:("{creator}") AND title:({" AND ".join(words)})'
    url = "https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(
        {"q": q, "fl[]": "identifier", "rows": 20, "output": "json"})
    docs = [{"identifier": i} for i in ia_items_for(work)]
    docs += json.loads(get(url)[0])["response"]["docs"]
    stem = fname.rsplit(".", 1)[0]
    for d in docs:
        files = json.loads(get(f"https://archive.org/metadata/{d['identifier']}/files")[0]).get("result", [])
        for f in files:
            if f["name"].lower().endswith(".pdf") and f["name"].rsplit(".", 1)[0].replace(" ", "_").lower() == stem.replace(" ", "_").lower():
                return d["identifier"], f["name"]
    return None


def cmd_keys(a):
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    cands = []
    for f in sorted(glob.glob(str(CORPORA[a.corpus] / "**/*.mxl"), recursive=True)):
        n = imslp_number(f)
        if n and n < 250_000:  # the archive.org mirror dates from 2012
            cands.append((n, f))
    random.Random(a.seed).shuffle(cands)
    keys, seen_files = [], set()
    for n, f in cands:
        if len(keys) >= a.n:
            break
        try:
            _, final = get(f"https://imslp.org/wiki/Special:ReverseLookup/{n}")
        except Exception as e:  # noqa: BLE001
            print(f"#{n}: lookup failed ({e})")
            continue
        work = final.split("#")[0]
        page = get(work, out / "imslp_pages" / (urllib.parse.quote(work.rsplit("/", 1)[1], safe="") + ".html"))
        page = page if isinstance(page, str) else page[0]
        b = next((x for x in omr_corpus.file_entries(page) if x["imslp"] == n), None)
        if not b:
            print(f"#{n}: not on the work page")
            continue
        verdict = omr_corpus.judge(b)
        if verdict != "ok" or b["pages"] > a.max_pages or b["file"] in seen_files:
            print(f"#{n}: {verdict if verdict != 'ok' else str(b['pages']) + ' pages or seen'}, skipped")
            continue
        b["pub_year"] = omr_corpus.pub_year(b["edition"].get("Publisher Info", ""))
        composer = Path(f).relative_to(CORPORA[a.corpus]).parts[0].replace("_", " ")
        found = ia_find(b["file"], work, composer)
        item, b["file"] = found if found else (None, b["file"])
        if not item:
            print(f"#{n}: {b['file']} not in the archive.org mirror")
            continue
        seen_files.add(b["file"])
        keys.append({"key": f"k{len(keys):03d}", "imslp": n, "answer": str(Path(f).relative_to(ROOT)) if Path(f).is_relative_to(ROOT) else f,
                     "work": work, "ia_item": item, **b})
        print(f"#{n}: {b['file']} ({b['pages']} pp, {b['pub_year']}) in {item}")
        (out / "keys.json").write_text(json.dumps(keys, indent=1, ensure_ascii=False) + "\n")
    print(f"{len(keys)} answer keys -> {out / 'keys.json'}")


def cmd_fetch(a):
    out = Path(a.out)
    keys = json.loads((out / "keys.json").read_text())
    for k in keys:
        pdf = out / "pdf" / f"{k['key']}.pdf"
        if not pdf.exists():
            get(f"https://archive.org/download/{k['ia_item']}/{urllib.parse.quote(k['file'])}", pdf, binary=True)
        pages = out / "pages" / k["key"]
        if not pages.exists():  # render into a side folder, so a cut never leaves half the pages
            part = pages.with_name(pages.name + ".part")
            shutil.rmtree(part, ignore_errors=True)
            part.mkdir(parents=True)
            subprocess.run(["pdftoppm", "-r", "300", "-gray", "-png", str(pdf), str(part / "p")], check=True)
            part.rename(pages)
        print(k["key"], len(list(pages.glob("p-*.png"))), "pages")


def cmd_run(a):
    out = Path(a.out)
    exe = TOOLS[a.tool]
    keys = json.loads((out / "keys.json").read_text())
    for k in keys:
        dst = out / a.tool / k["key"]
        dst.mkdir(parents=True, exist_ok=True)
        for png in sorted((out / "pages" / k["key"]).glob("p-*.png")):
            res = dst / (png.stem + ".musicxml")
            if res.exists() or (dst / (png.stem + ".failed")).exists():
                continue
            t0 = time.time()
            work = dst / png.name
            work.write_bytes(png.read_bytes())
            p = subprocess.run(["nice", "-n", "19", str(exe), str(work)], capture_output=True, text=True)
            made = work.with_suffix(".musicxml")
            if p.returncode == 0 and made.exists():
                made.rename(res)
            else:
                (dst / (png.stem + ".failed")).write_text(p.stderr[-2000:])
            work.unlink()
            (dst / (png.stem + ".secs")).write_text(f"{time.time() - t0:.1f}\n")
            print(k["key"], png.stem, f"{time.time() - t0:.0f}s", "ok" if res.exists() else "failed", flush=True)


# ----------------------------------------------------------------- scoring

def bars_of(score) -> list[dict]:
    """Per bar: {(pos, pitch)}, pitch multiset, and whether the content fits the bar."""
    out = [{"on": set(), "pitch": [], "fits": True, "len": b.length} for b in score.bars]
    for n in score.notes:
        if n.bar < len(out):
            out[n.bar]["on"].add((n.pos, n.pitch))
            out[n.bar]["pitch"].append(n.pitch)
            if n.pos >= score.bars[n.bar].length:
                out[n.bar]["fits"] = False
    return out


def overlap(a: dict, b: dict) -> tuple[int, int]:
    """(onset+pitch matches, pitch-only matches) between two bars."""
    on = len(a["on"] & b["on"])
    pa, pb = sorted(a["pitch"]), sorted(b["pitch"])
    i = j = m = 0
    while i < len(pa) and j < len(pb):
        if pa[i] == pb[j]:
            m += 1; i += 1; j += 1
        elif pa[i] < pb[j]:
            i += 1
        else:
            j += 1
    return on, m


def align(key: list[dict], omr: list[dict]) -> list[tuple[int | None, int | None]]:
    """Bar alignment (DTW with gaps) maximising onset+pitch matches."""
    n, m = len(key), len(omr)
    INF = float("inf")
    cost = [[INF] * (m + 1) for _ in range(n + 1)]
    back = [[None] * (m + 1) for _ in range(n + 1)]
    cost[0][0] = 0
    for i in range(n + 1):
        for j in range(m + 1):
            c = cost[i][j]
            if c == INF:
                continue
            if i < n and j < m:
                tot = len(key[i]["on"]) + len(omr[j]["on"])
                f = 1 - (2 * overlap(key[i], omr[j])[0] / tot if tot else 1)
                if c + f < cost[i + 1][j + 1]:
                    cost[i + 1][j + 1], back[i + 1][j + 1] = c + f, (i, j, "pair")
            if i < n and c + 1 < cost[i + 1][j]:
                cost[i + 1][j], back[i + 1][j] = c + 1, (i, j, "key")
            if j < m and c + 1 < cost[i][j + 1]:
                cost[i][j + 1], back[i][j + 1] = c + 1, (i, j, "omr")
    path, i, j = [], n, m
    while (i, j) != (0, 0):
        pi, pj, kind = back[i][j]
        path.append((pi if kind != "omr" else None, pj if kind != "key" else None))
        i, j = pi, pj
    return path[::-1]


REJECTS: list[str] = []


def omr_bars(folder: Path) -> tuple[list[dict], int, int]:
    """All pages' bars in order; (bars, pages read, pages failed)."""
    bars, ok, bad = [], 0, 0
    pngs = sorted(folder.glob("p-*.musicxml"), key=lambda p: int(p.stem.split("-")[1]))
    bad = len(list(folder.glob("p-*.failed")))
    for f in pngs:
        try:
            s = parse_mxl(str(f), max_irregular=1.0, min_bars=1)
        except (ScoreError, Exception) as e:  # noqa: BLE001  unreadable output counts as a failed page
            bad += 1
            REJECTS.append(f"{folder.name}/{f.stem}: {e}")
            continue
        ok += 1
        bars += bars_of(s)
    return bars, ok, bad


def cmd_score(a):
    out = Path(a.out)
    keys = json.loads((out / "keys.json").read_text())
    rows = []
    for k in keys:
        try:
            ans = bars_of(parse_mxl(str(ROOT / k["answer"])))
        except ScoreError as e:
            print(k["key"], "answer key unreadable:", e)
            continue
        got, ok, bad = omr_bars(out / a.tool / k["key"])
        secs = sum(float(p.read_text()) for p in (out / a.tool / k["key"]).glob("*.secs"))
        path = align(ans, got) if got else []
        tp = tpp = 0
        fit_f1, unfit_f1 = [], []
        for i, j in path:
            if i is None or j is None:
                continue
            on, pm = overlap(ans[i], got[j])
            tp += on; tpp += pm
            tot = len(ans[i]["on"]) + len(got[j]["on"])
            (fit_f1 if got[j]["fits"] else unfit_f1).append(2 * on / tot if tot else 1)
        nk = sum(len(b["on"]) for b in ans)
        # A song may sit inside a longer collection scan: count OMR notes only over
        # the span of bars aligned to the song.
        paired = [j for i, j in path if i is not None and j is not None]
        span = got[min(paired): max(paired) + 1] if paired else []
        no = sum(len(b["on"]) for b in span)
        f1 = 2 * tp / (nk + no) if nk + no else 0
        row = {"key": k["key"], "file": k["file"], "pages": k["pages"], "pages_ok": ok, "pages_failed": bad,
               "secs": round(secs, 1), "bars_key": len(ans), "bars_omr": len(span), "bars_scanned": len(got),
               "notes_key": nk, "notes_omr": no,
               "f1": round(f1, 3),
               "recall": round(tp / nk, 3) if nk else 0, "precision": round(tp / no, 3) if no else 0,
               "pitch_f1": round(2 * tpp / (sum(len(b['pitch']) for b in ans) + sum(len(b['pitch']) for b in span) or 1), 3),
               "bars_fit": sum(b["fits"] for b in span),
               "f1_fit_bars": round(sum(fit_f1) / len(fit_f1), 3) if fit_f1 else None,
               "f1_unfit_bars": round(sum(unfit_f1) / len(unfit_f1), 3) if unfit_f1 else None}
        rows.append(row)
        print(json.dumps(row))
    def mean(xs):
        xs = [x for x in xs if x is not None]
        return round(sum(xs) / len(xs), 3) if xs else None
    fb = [r["f1_fit_bars"] for r in rows]
    ub = [r["f1_unfit_bars"] for r in rows]
    summary = {"tool": a.tool, "pieces": len(rows),
               "pages": sum(r["pages"] for r in rows), "pages_failed": sum(r["pages_failed"] for r in rows),
               "f1_mean": mean([r["f1"] for r in rows]),
               "f1_notes_weighted": round(sum(r["f1"] * r["notes_key"] for r in rows) / max(1, sum(r["notes_key"] for r in rows)), 3),
               "pitch_f1_mean": mean([r["pitch_f1"] for r in rows]),
               "f1_fit_bars_mean": mean(fb), "f1_unfit_bars_mean": mean(ub),
               "share_bars_fit": round(sum(r["bars_fit"] for r in rows) / max(1, sum(r["bars_omr"] for r in rows)), 3),
               "secs_per_page": round(sum(r["secs"] for r in rows) / max(1, sum(r["pages_ok"] + r["pages_failed"] for r in rows)), 1)}
    (out / f"report-{a.tool}.json").write_text(json.dumps({"summary": summary, "pieces": rows, "rejected_pages": REJECTS}, indent=1) + "\n")
    print(json.dumps(summary, indent=1))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keys"); k.add_argument("out"); k.add_argument("--n", type=int, default=40)
    k.add_argument("--max-pages", type=int, default=30); k.add_argument("--seed", type=int, default=1)
    k.add_argument("--corpus", default="lieder", choices=CORPORA)
    f = sub.add_parser("fetch"); f.add_argument("out")
    r = sub.add_parser("run"); r.add_argument("out"); r.add_argument("--tool", default="homr", choices=TOOLS)
    s = sub.add_parser("score"); s.add_argument("out"); s.add_argument("--tool", default="homr", choices=TOOLS)
    a = ap.parse_args()
    {"keys": cmd_keys, "fetch": cmd_fetch, "run": cmd_run, "score": cmd_score}[a.cmd](a)


if __name__ == "__main__":
    main()
