#!/usr/bin/env python3
"""OMR full run: turn the archive.org IMSLP mirror into training data.

See docs/omr-full-run.md. Phases, each resumable, state in data/raw/omr/corpus/:

    omr_corpus.py catalogue             every mirror item: title, creator, subjects, IMSLP URL
    omr_corpus.py select                keep musical scores, rank by composer coverage
    omr_corpus.py provenance [--pages N] read each work's IMSLP page and the mirror item's file
                                        list; keep clean editions (all items by default)
                                        until N pages are accepted

    omr_corpus.py run [--pages N]       download, OMR and check each accepted file (resumable;
                                        touch data/raw/omr/corpus/STOP to stop cleanly)

IMSLP is asked only for work pages, once each, cached, 3 s apart. archive.org is asked
for the catalogue (one search) and, later, the scans themselves.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data/raw/omr/corpus"
UA = "spark-music-research/0.1 (OMR corpus; slow, cached)"

# Whole items we never read: prose, teaching material, unlabelled items.
DROP_SUBJECTS = {"Writings", "Methods", "Studies", "Exercises", "Books", "Treatises",
                 "Articles", "Biographies", "Autobiographies", "Catalogs", "Periodicals",
                 "Letters", "Facsimiles"}
# A file description naming an instrument, a section or parts, without "score", is a part.
PART_RE = re.compile(r"\b(parts?|piccolos?|flutes?|oboes?|english horn|cor anglais|clarinets?|bassoons?|"
                     r"horns?|trumpets?|cornets?|trombones?|tubas?|timpani|percussion|drums?|harps?|"
                     r"violins?|violas?|cellos?|violoncellos?|basses|double bass|contrabass|continuo|"
                     r"basso|organ|celesta|woodwinds?|brass|strings|piano|solo|guitar|mandolin|clarino|"
                     r"basset|vn|va|vc|cb|fl|ob|cl|bn|hn|tpt)\b", re.I)
NOT_MUSIC_RE = re.compile(r"title page|preface|cover|foreword|introduction|contents|index|"
                          r"commentary|critical|notes|text|libretto|lyrics|plates? \(", re.I)


def get(url: str, cache: Path | None, pause: float) -> str:
    if cache and cache.exists():
        return cache.read_text(encoding="utf-8", errors="replace")
    url = urllib.parse.quote(url, safe=":/?=&%#()',!*+;@~")  # IMSLP titles are not ASCII
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = r.read().decode("utf-8", "replace")
    finally:
        time.sleep(pause)
    if cache:
        cache.parent.mkdir(parents=True, exist_ok=True)
        tmp = cache.with_name(cache.name + ".part")  # a power cut never leaves half a page cached
        tmp.write_text(data, encoding="utf-8")
        tmp.replace(cache)
    return data


def read_log(path: Path) -> list[dict]:
    """Rows of an append-only JSONL log. A power cut can leave a half-written last line:
    it is cut off here, so the next append starts on a clean line."""
    if not path.exists():
        return []
    data = path.read_bytes()
    if data and not data.endswith(b"\n"):
        data = data[: data.rfind(b"\n") + 1]
        with open(path, "r+b") as f:
            f.truncate(len(data))
    return [json.loads(l) for l in data.decode("utf-8").splitlines() if l.strip()]


def append_log(f, lines: list[str]) -> None:
    """One write per unit of work, flushed to disk, so a unit is logged whole or not at all."""
    f.write("".join(lines))
    f.flush()
    os.fsync(f.fileno())


def as_list(v) -> list:
    return v if isinstance(v, list) else ([] if v is None else [v])


# ------------------------------------------------------------------ catalogue

def cmd_catalogue(a):
    OUT.mkdir(parents=True, exist_ok=True)
    url = "https://archive.org/advancedsearch.php?" + urllib.parse.urlencode(
        [("q", "collection:imslp"), *[("fl[]", f) for f in
         ("identifier", "title", "creator", "subject", "source", "item_size")],
         ("rows", "40000"), ("output", "json")])
    docs = json.loads(get(url, OUT / "cache/advancedsearch.json", 1.0))["response"]["docs"]
    with open(OUT / "items.jsonl", "w") as f:
        for d in docs:
            f.write(json.dumps({"item": d["identifier"], "title": d.get("title"),
                                "creator": as_list(d.get("creator")),
                                "subjects": as_list(d.get("subject")),
                                "work": d.get("source"), "bytes": d.get("item_size")},
                               ensure_ascii=False) + "\n")
    print(f"{len(docs)} items -> {OUT / 'items.jsonl'}")


# --------------------------------------------------------------------- select

def norm_name(s: str) -> str:
    """'Brahms, Johannes' and 'Johannes_Brahms' both -> 'brahms johannes'."""
    s = s.replace("_", " ")
    if "," in s:
        last, first = s.split(",", 1)
        s = f"{first} {last}"
    words = re.findall(r"[^\W\d_]+", s.lower())
    return " ".join(sorted(words[-1:] + words[:-1][:1])) if words else ""


def composer_coverage() -> Counter:
    cov = Counter()
    path = ROOT / "data/raw/dataset_v3_1/pieces.jsonl"
    for line in open(path):
        c = json.loads(line).get("composer")
        if c:
            cov[norm_name(c)] += 1
    return cov


def cmd_select(a):
    cov = composer_coverage()
    rows, why = [], Counter()
    for line in open(OUT / "items.jsonl"):
        it = json.loads(line)
        subj = set(it["subjects"])
        if not subj or subj == {"None"}:
            why["no subjects"] += 1
            continue
        if subj & DROP_SUBJECTS:
            why["prose or teaching"] += 1
            continue
        if not it["work"] or "imslp.org/wiki/" not in it["work"]:
            why["no IMSLP page"] += 1
            continue
        comp = norm_name(it["creator"][0]) if it["creator"] else ""
        it["coverage"] = cov.get(comp, 0)
        rows.append(it)
        why["kept"] += 1
    # Least-covered composers first; within a tier, a fixed shuffle so no letter dominates.
    rows.sort(key=lambda r: (r["coverage"], hashlib.sha1(r["item"].encode()).hexdigest()))
    with open(OUT / "selected.jsonl", "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(dict(why))
    print(f"{len(rows)} items -> {OUT / 'selected.jsonl'}")


# ----------------------------------------------------------------- provenance

def cell_text(s: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))).strip()


def edition_info(table: str) -> dict:
    """The rows of one `we_edition_info` table: {'Editor': ..., 'Publisher Info': ...}."""
    out = {}
    for th, td in re.findall(r"<th>(.*?)</th>\s*<td>(.*?)</td>\s*</tr>", table, re.S):
        out[cell_text(th).replace("Pub lisher . Info.", "Publisher Info").replace(
            "Publisher. Info.", "Publisher Info")] = cell_text(td)
    return out


def pub_year(pub: str) -> int | None:
    """Latest year the edition names: '1911', 'n.d.(ca.1918)', 'n.d. [1868]', '1926-27'.
    None when undated or only bounded from below ('after 1950')."""
    if not pub or re.search(r"\bafter\b", pub, re.I):
        return None
    pub = re.sub(r"\b(1[5-9]\d\d)\s*[-–]\s*(\d\d)\b(?!\d)", lambda m: f"{m.group(1)} {m.group(1)[:2]}{m.group(2)}", pub)
    years = [int(y) for y in re.findall(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)", re.sub(r"Plates?\s[\w .,-]+", " ", pub))]
    return max(years) if years else None


def people_died(cell: str) -> list[int | None]:
    """Death year of each person in an Editor/Arranger cell; None where not given."""
    names = [n for n in re.split(r";|\s&\s|\sand\s", cell) if n.strip()]
    out = []
    for n in names:
        m = re.search(r"\(\s*(?:c\.|ca\.|fl\.)?\s*\d{3,4}\s*[-–]\s*(?:c\.|ca\.)?\s*(\d{4})\s*\)", n)
        out.append(int(m.group(1)) if m else None)
    return out


def file_entries(page: str) -> list[dict]:
    """Every file on a rendered IMSLP work page with the edition it belongs to."""
    files, pending = [], []
    pat = re.compile(r'id="IMSLP(\d+)"|<table class="we_edition_info')
    for m in pat.finditer(page):
        if m.group(1):
            head = page[m.end(): m.end() + 4000]
            fn = re.search(r'href="/wiki/File:([^"]+)"', head)
            text = cell_text("<" + head.split(">", 1)[1] if ">" in head else head)
            desc = re.split(r"\s\*\s#|\s#\d", text)[0].strip()
            pp = re.search(r"(\d+) pp\.", text)
            pending.append({"imslp": int(m.group(1)), "desc": desc[:120],
                            "file": urllib.parse.unquote(fn.group(1)).replace(" ", "_") if fn else None,
                            "pages": int(pp.group(1)) if pp else None})
        else:
            end = page.find("</table>", m.end())
            end = page.find("</table>", end + 8) if "<table" in page[m.end(): end] else end
            info = edition_info(page[m.start(): end + 8])
            for p in pending:
                p["edition"] = info
            files += pending
            pending = []
    for p in pending:
        p["edition"] = {}
    return files + pending


def judge(f: dict) -> str:
    """'ok', or why the file is skipped. The rule: an edition published before 1931
    and every editor/arranger dead before 1956, all stated on the page."""
    e = f["edition"]
    if not f["file"] or not f["file"].lower().endswith(".pdf"):
        return "not a PDF"
    if not f["pages"] or f["pages"] < 2 or f["pages"] > 80:
        return "page count outside 2-80"
    if NOT_MUSIC_RE.search(f["desc"]):
        return "front matter or text"
    if PART_RE.search(re.sub(r"\([^)]*\)", " ", f["desc"])) and not re.search(r"score", f["desc"], re.I):
        return "an instrument part"
    pub = e.get("Publisher Info", "")
    if not pub:
        return "no edition info"
    if re.search(r"manuscript|holograph|autograph", pub, re.I):
        return "manuscript"
    cr = e.get("Copyright", "")
    if "Public Domain" not in cr or "Non-PD" in cr:
        return "not marked public domain everywhere"
    y = pub_year(pub)
    if y is None:
        return "edition undated"
    if y >= 1931:
        return "edition 1931 or later"
    for role in ("Editor", "Arranger", "Transcriber"):
        if role in e:
            if re.fullmatch(r"(first edition|composer|urtext|see below)[\w\s().,*-]*", e[role], re.I) or (
                    not re.search(r"\d{4}", e[role]) and re.search(r"edition|reprint|revised", e[role], re.I)):
                continue  # an edition statement, not a person
            died = people_died(e[role])
            if not died or any(d is None for d in died):
                return f"{role.lower()} dates unknown"
            if max(died) >= 1956:
                return f"{role.lower()} died 1956 or later"
    return "ok"


def cmd_provenance(a):
    sel = [json.loads(l) for l in open(OUT / "selected.jsonl")]
    done_path = OUT / "provenance.jsonl"
    seen = set()
    accepted_pages = 0
    for r in read_log(done_path):
        seen.add(r["item"])
        accepted_pages += r["pages"] if r["verdict"] == "ok" else 0
    why = Counter()
    with open(done_path, "a") as out:
        for n, it in enumerate(sel):
            if accepted_pages >= a.pages:
                break
            if it["item"] in seen:
                continue
            work = it["work"].replace("http://", "https://")
            slug = urllib.parse.quote(work.rsplit("/wiki/", 1)[1], safe="")[:200]
            try:
                page = get(work, OUT / "cache/imslp" / f"{slug}.html", 3.0)
            except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
                append_log(out, [json.dumps({"item": it["item"], "work": work, "file": None, "pages": 0,
                                             "verdict": f"page fetch failed: {e}"}) + "\n"])
                continue
            try:
                meta = json.loads(get(f"https://archive.org/metadata/{it['item']}/files",
                                      OUT / "cache/ia" / f"{it['item']}.json", 1.0))
                mirror = {x["name"].replace(" ", "_").lower(): x["name"] for x in meta.get("result", [])}
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                mirror = {}
            kept_desc, lines = set(), []
            for f in file_entries(page):
                v = judge(f)
                f["ia_file"] = mirror.get((f["file"] or "").lower())
                if v == "ok" and not f["ia_file"]:
                    v = "not in the mirror item"
                key = re.sub(r"\([^)]*\)|\s+", " ", f["desc"]).strip().lower()
                if v == "ok" and key in kept_desc:
                    v = "another scan of a file already kept"
                if v == "ok":
                    kept_desc.add(key)
                why[v] += 1
                if v == "ok":
                    accepted_pages += f["pages"]
                lines.append(json.dumps({"item": it["item"], "work": work, "creator": it["creator"][:1],
                                         "coverage": it["coverage"], **f, "verdict": v,
                                         "rule": "published <1931, editors died <1956, marked PD"},
                                        ensure_ascii=False) + "\n")
            append_log(out, lines)
            if n % 50 == 0:
                print(f"{n} items, {accepted_pages} pages accepted, {dict(why.most_common(6))}", flush=True)
        else:  # every item judged, not stopped by --pages
            (OUT / "provenance.done").write_text(time.strftime("%Y-%m-%d %H:%M\n"))
    print(f"done: {accepted_pages} pages accepted, {dict(why)}", flush=True)


# ------------------------------------------------------------------------ run

HOMR = ROOT / "tools/omr/homr-venv/bin/homr"          # CPU build
HOMR_GPU = ROOT / "tools/omr/homr-gpu-venv/bin/homr"  # onnxruntime-gpu; same notes (docs/omr-full-run.md)
# Exit codes the systemd unit must not restart on (RestartPreventExitStatus).
EXIT_STOPPED, EXIT_FINISHED = 3, 4
GUARD_STATE = Path.home() / ".local/state/spark-thermal-guard/state.json"


def guard_paused() -> bool:
    """True while the thermal guard has training paused; OMR waits too."""
    try:
        return "paused_pids" in json.loads(GUARD_STATE.read_text())
    except (OSError, ValueError):
        return False


def notify(title: str, lines: list[str]) -> None:
    sys.path.insert(0, str(ROOT / "tools"))
    import thermal_guard  # the same ntfy topic and token as the guard's alerts
    thermal_guard.publish({"title": title, "lines": lines, "priority": "low", "tags": "musical_score"})


MIN_MUSIC_WIDTH, TARGET_WIDTH = 2200, 2400
MAX_REJECTED_SHARE = 0.2


def normalize_page(png: Path) -> bool:
    """Some scans (e.g. Sibley Library) put a small page image in the middle of a huge
    page, so at 300 dpi the staves are tiny and homr reads garbage. Crop to the music
    and enlarge it to a normal page width. Pages whose music is already wide enough are
    left exactly as rendered (the pilot measured homr on those). True if changed."""
    from PIL import Image, ImageOps  # noqa: PLC0415
    im = Image.open(png).convert("L")
    bb = ImageOps.invert(im).point(lambda v: 255 if v > 80 else 0).getbbox()
    if not bb or bb[2] - bb[0] >= MIN_MUSIC_WIDTH:
        return False
    w, h = bb[2] - bb[0], bb[3] - bb[1]
    m = int(0.03 * max(w, h))
    box = (max(0, bb[0] - m), max(0, bb[1] - m), min(im.width, bb[2] + m), min(im.height, bb[3] + m))
    crop = im.crop(box)
    k = TARGET_WIDTH / crop.width
    crop.resize((TARGET_WIDTH, round(crop.height * k)), Image.LANCZOS).save(png)
    return True


def piece_status(pages_read: int, rejected: int) -> str:
    """Keep a piece's good pages (split at rejected ones) unless too many pages fail:
    then the scan itself is suspect (docs/omr-full-run.md, quartet check)."""
    if not pages_read:
        return "no music read"
    return "rejected" if rejected / pages_read > MAX_REJECTED_SHARE else "kept"


def omr_piece(row: dict, folder: Path, homr: Path = HOMR) -> dict:
    """Download one accepted file, OMR every page, check each page parses. Keeps only
    the MusicXML pages; the PDF and the page images are deleted."""
    from spark_music.score import parse_mxl  # noqa: PLC0415
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.iterdir():  # leftovers of an attempt cut short (power cut, kill)
        old.unlink()
    pdf = folder / "scan.pdf"
    url = f"https://archive.org/download/{row['item']}/{urllib.parse.quote(row['ia_file'])}"
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=300) as r:
        pdf.write_bytes(r.read())
    time.sleep(1.0)
    subprocess.run(["pdftoppm", "-r", "300", "-gray", "-png", str(pdf), str(folder / "p")], check=True,
                   capture_output=True)
    pdf.unlink()
    out = {"pages_read": 0, "pages_empty": 0, "rejected": [], "secs": 0.0, "enlarged": 0}
    for png in sorted(folder.glob("p-*.png"), key=lambda q: int(q.stem.split("-")[1])):
        t0 = time.time()
        out["enlarged"] += normalize_page(png)
        try:
            # lowest CPU priority: the Assistant shares these cores
            subprocess.run(["nice", "-n", "19", str(homr), str(png)], capture_output=True, timeout=600)
        except subprocess.TimeoutExpired:
            pass
        out["secs"] += time.time() - t0
        for junk in folder.glob(f"{png.stem}_teaser*"):
            junk.unlink()
        png.unlink()
        xml = png.with_suffix(".musicxml")
        if not xml.exists():
            out["pages_empty"] += 1
            continue
        out["pages_read"] += 1
        try:
            parse_mxl(str(xml), max_irregular=1.0, min_bars=1)
        except Exception as e:  # noqa: BLE001
            out["rejected"].append(f"{png.stem}: {str(e)[:80]}")
    out["secs"] = round(out["secs"], 1)
    out["status"] = piece_status(out["pages_read"], len(out["rejected"]))
    return out


def cmd_run(a):
    sys.path.insert(0, str(ROOT))
    todo = [r for r in read_log(OUT / "provenance.jsonl") if r.get("verdict") == "ok"]
    log = OUT / "run.jsonl"
    done = {r["id"] for r in read_log(log)}
    stop = OUT / "STOP"
    day = time.strftime("%Y-%m-%d")
    tally = Counter()
    pages_done = 0
    homr = HOMR_GPU if a.gpu else HOMR
    lock = threading.Lock()

    def one(row: dict, pid: str):
        nonlocal tally, day
        try:
            res = omr_piece(row, OUT / "run" / pid, homr)
        except (urllib.error.URLError, TimeoutError, OSError, subprocess.CalledProcessError) as e:
            res = {"status": f"failed: {str(e)[:120]}"}
        rec = {"id": pid, "item": row["item"], "file": row["file"], "creator": row.get("creator"),
               "desc": row.get("desc"), "pages": row["pages"], **res}
        with lock:
            with open(log, "a") as f:
                append_log(f, [json.dumps(rec, ensure_ascii=False) + "\n"])
            tally[res["status"].split(":")[0]] += 1
            tally["pages"] += res.get("pages_read", 0) + res.get("pages_empty", 0)
            print(pid, rec["status"], rec["pages"], "pp", res.get("secs"), "s", flush=True)
            if time.strftime("%Y-%m-%d") != day and not a.quiet:
                day = time.strftime("%Y-%m-%d")
                notify("OMR corpus: daily progress",
                       [f"{tally['pages']} pages in the last day",
                        f"pieces kept {tally['kept']}, rejected {tally['rejected']}, "
                        f"failed {tally['failed']}, no music {tally['no music read']}"])
                tally = Counter()

    # Several pieces at once, each page by page: with the GPU build the CPU work per
    # page (start-up, model load, layout) is the limit, so parallel pieces pay off.
    stopped = False
    with ThreadPoolExecutor(max_workers=a.jobs) as pool:
        running = set()
        for row in todo:
            pid = hashlib.sha1(f"{row['item']}/{row['file']}".encode()).hexdigest()[:12]
            if pid in done:
                continue
            if stop.exists():
                print("STOP file found, stopping after the pieces in hand", flush=True)
                stopped = True
                break
            if a.pages and pages_done >= a.pages:
                print("page limit reached", flush=True)
                break
            while guard_paused():
                time.sleep(60)
            while len(running) >= a.jobs:
                finished, running = wait(running, return_when=FIRST_COMPLETED)
                for fut in finished:
                    fut.result()
            running.add(pool.submit(one, row, pid))
            pages_done += row["pages"]
        for fut in running:
            fut.result()
    if stopped:
        sys.exit(EXIT_STOPPED)
    if a.pages and pages_done >= a.pages:
        return
    if (OUT / "provenance.done").exists():
        print("every accepted file has been read", flush=True)
        sys.exit(EXIT_FINISHED)
    print("caught up with provenance; more files will come", flush=True)


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("catalogue")
    sub.add_parser("select")
    pr = sub.add_parser("provenance")
    pr.add_argument("--pages", type=int, default=10**9, help="stop once this many pages are accepted")
    r = sub.add_parser("run")
    r.add_argument("--pages", type=int, default=0, help="stop after about this many pages (0: all)")
    r.add_argument("--quiet", action="store_true", help="no daily ntfy summary")
    r.add_argument("--gpu", action="store_true", help="use the onnxruntime-gpu build of homr")
    r.add_argument("--jobs", type=int, default=1, help="pieces read at once (8 suits --gpu)")
    a = p.parse_args()
    {"catalogue": cmd_catalogue, "select": cmd_select, "provenance": cmd_provenance, "run": cmd_run}[a.cmd](a)


if __name__ == "__main__":
    main()
