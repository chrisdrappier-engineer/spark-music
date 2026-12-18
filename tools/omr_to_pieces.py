"""Turn the pages homr read (tools/omr_corpus.py run) into pieces for the dataset.

Usage (from the repo root):
    .venv/bin/python -I tools/omr_to_pieces.py [--workers 8] [--sample N]

Reads data/raw/omr/corpus/{run,judged,selected}.jsonl and the MusicXML pages, writes
data/raw/omr/pieces/<id>-<n>.mxl, pieces.jsonl (one row per piece) and summary.json.

Which files: the latest run row says they were read, at most 20% of their pages failed
(omr_corpus.piece_status), and judged.jsonl accepts them now. CC BY-SA files are left
out: docs/provenance-rules.md keeps them away from any model meant for release.

Instruments: homr calls every single staff "Voice" and every braced pair "Piano", so
names come from IMSLP's "For violin, piano" categories. A page is used only when its
staves fit one of the work's categories; anything else is dropped, not guessed:
  - full orchestral scores (a page doesn't say which instrument each staff is);
  - clarinet, horn, trumpet, saxophone, cor anglais: written transposed, and homr
    doesn't say by how much;
  - piano four hands with one player's part per page (each page is half the music).
A work for orchestra printed on one grand staff is a piano reduction, kept as piano.

Time signatures: homr gives every page one, even where nothing is printed. On a page that
continues the one before, the earlier metre is kept if it fits the bars better.

A piece is a run of consecutive good pages, cut where a page is missing, empty,
rejected or unusable, and at final bar lines with 16+ bars on both sides.
"""
import argparse
import copy
import json
import re
import sys
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter
from fractions import Fraction
from multiprocessing import Pool
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from omr_corpus import piece_status  # noqa: E402
from spark_music.instruments import instrument_of  # noqa: E402
from spark_music.tokens import TIME_SIGS_WHOLE  # noqa: E402

CORPUS = ROOT / "data/raw/omr/corpus"
OUT = ROOT / "data/raw/omr/pieces"
LICENCES = {None, "cc0", "cc-by"}
MAX_OVERFULL = 0.2   # share of a page's bars longer than the metre
MAX_MISFIT = 0.4     # share of a page's bars that don't fill the metre exactly
MIN_BARS = 8
MOVEMENT_BARS = 16
KEYBOARD = {"piano", "organ", "harpsichord", "harp"}
VOICES = {"soprano", "alto", "tenor", "bass", "voice"}
CHAMBER = {"violin", "viola", "cello", "contrabass", "flute", "recorder", "oboe", "bassoon", "guitar",
           "trombone", "tuba"}
# Sounding range (MIDI): a staff with more than 5% of its notes outside isn't that instrument.
RANGE = {"violin": (55, 105), "viola": (48, 93), "cello": (36, 86), "contrabass": (24, 67), "flute": (59, 98),
         "recorder": (53, 98), "oboe": (58, 93), "bassoon": (34, 77), "guitar": (38, 84), "trombone": (34, 77),
         "tuba": (26, 65)}
TWO_PLAYERS = re.compile(r"4 hands|four[- ]hands|[2-4] pianos|two pianos|primo|secondo|vierh|quatre mains", re.I)
SATB = ["soprano", "alto", "tenor", "bass"]


# ------------------------------------------------------------- instruments

def categories(subjects: list[str]) -> list[list[tuple[int, str]]]:
    """IMSLP's "For 2 violins, piano" subjects as [(2, "violins"), (1, "piano")]."""
    out = []
    for s in subjects:
        if not s.startswith("For ") or re.search(r" with |unaccompanied|players?\b|voices and chorus| without ", s):
            continue
        items = []
        for x in s[4:].split(","):
            m = re.match(r"\s*(\d+)?\s*(.+)", x)
            if m:
                items.append((int(m.group(1) or 1), m.group(2).strip()))
        if items:
            out.append(items)
    return out


def vocal_item(name: str) -> bool:
    return bool(re.search(r"voice|chorus|choir|soprano|mezzo|\balto$|tenor$|baritone|\bbass$", name))


def page_classes(sig: tuple, subjects: list[str], desc: str) -> list[str] | None:
    """Instrument class of every staff on a page whose parts have sig staves each
    (top to bottom), or None when the work's categories don't settle it."""
    staves = sum(sig)
    grand_last = sig[-1] == 2 and all(n == 1 for n in sig[:-1])
    cats = categories(subjects)
    two = bool(TWO_PLAYERS.search(desc)) or (
        any(TWO_PLAYERS.search(s) for s in subjects) and "For piano" not in subjects)
    for items in cats:
        names = [n for _, n in items]
        if len(items) == 1 and re.search(r"4 hands|^pianos$", names[0]):
            if staves == 4:
                return ["piano"] * 4
            continue
        if len(items) == 1 and items[0][0] == 1 and not two:
            k = instrument_of(names[0])
            if k in KEYBOARD and (staves == 2 or (k == "organ" and staves == 3)):
                return [k] * staves
        vocal = [n for n in names if vocal_item(n)]
        rest = [n for n in names if not vocal_item(n)]
        band = any("orchestra" in n or "band" in n for n in rest)
        rest_classes = [instrument_of(n) for n in rest]
        if vocal:
            if band and not two:  # a vocal score: voices over a piano reduction
                keys = "piano" if len(rest) == 1 else None
            elif len(rest) == 1 and (rest_classes[0] in KEYBOARD or "continuo" in rest[0]):
                keys = "harpsichord" if "continuo" in rest[0] else rest_classes[0]
            else:
                keys = None
            if rest and (keys is None or not grand_last):
                continue
            if not rest and any(n != 1 for n in sig):
                continue
            singles = len(sig) - (1 if rest else 0)
            if singles > 8 or (not rest and singles < 2):
                continue
            mixed = singles == 4 and not any(re.search(r"^(male|female|children|boys|men|women)", n) for n in vocal)
            return (SATB if mixed else ["voice"] * singles) + ([keys] * 2 if rest else [])
        if band:
            solo = [(c, n) for c, n in items if "orchestra" not in n and "band" not in n]
            if two and not (solo and instrument_of(solo[0][1]) == "piano"):
                continue
            if sig == (2,):
                return ["piano"] * 2
            classes = [instrument_of(n) for c, n in solo for _ in range(c)]
            if len(items) - len(solo) != 1:
                continue
            if classes == ["piano"] and sig == (2, 2):
                return ["piano"] * 4
            if classes and set(classes) <= CHAMBER and grand_last and len(sig) == len(classes) + 1:
                return classes + ["piano"] * 2
            continue
        # Chamber music: every instrument has its own staff, in IMSLP's (score) order.
        classes, ok = [], True
        for n, name in items:
            if "continuo" in name:
                classes += ["harpsichord"] * 2 if sig[-1] == 2 else ["cello"]
                continue
            k = instrument_of(name)
            if re.search(r"english horn|cor anglais|viol\b|viols\b|strings|instrument|left hand|piccolo", name):
                ok = False
            elif k in KEYBOARD:
                classes += [k] * 2 * n
            elif k in CHAMBER:
                classes += [k] * n
            else:
                ok = False
        if not ok or len(items) == 1 and items[0][0] == 1 or len(classes) != staves:
            continue
        keyed = [i for i, k in enumerate(classes) if k in KEYBOARD]
        if keyed and (keyed != [staves - 2, staves - 1] or not grand_last):
            continue
        return classes
    return None


# ------------------------------------------------------------------- pages

def load_page(path: Path) -> dict:
    """Staves (each a list of measures), part sizes and the fill of every bar."""
    root = ET.parse(path).getroot()
    parts = root.findall("part")
    sig, staves, fill, metre = [], [], [], []
    for part in parts:
        n = max([1] + [int(e.text) for e in part.iter("staves")] + [int(e.text) for e in part.iter("staff")])
        sig.append(n)
        measures = part.findall("measure")
        for s in range(1, n + 1):
            staves.append([one_staff(m, s, first=not staves) for m in measures])
        div, ts = 1, None
        for i, m in enumerate(measures):
            cur = reach = 0
            for el in m:
                if el.tag == "attributes":
                    div = int(el.findtext("divisions") or div)
                    if el.find("time") is not None:
                        ts = (int(el.findtext("time/beats")), int(el.findtext("time/beat-type")))
                elif el.tag == "note" and el.find("chord") is None and el.find("grace") is None:
                    cur += int(el.findtext("duration") or 0)
                elif el.tag == "backup":
                    cur -= int(el.findtext("duration"))
                elif el.tag == "forward":
                    cur += int(el.findtext("duration"))
                reach = max(reach, cur)
            f = Fraction(reach, div)
            if i == len(fill):
                fill.append(f)
                metre.append(ts)
            else:
                fill[i] = max(fill[i], f)
    return {"sig": tuple(sig), "staves": staves, "fill": fill, "metre": metre}


def one_staff(measure: ET.Element, staff: int, first: bool) -> ET.Element:
    """The measure with only one staff's notes; other notes become plain time."""
    out = ET.Element("measure")
    for el in measure:
        if el.tag == "note":
            if int(el.findtext("staff") or 1) == staff:
                el = copy.deepcopy(el)
                for s in el.findall("staff"):
                    el.remove(s)
            elif el.find("chord") is not None or el.find("grace") is not None:
                continue
            else:
                dur = el.findtext("duration")
                el = ET.Element("forward")
                ET.SubElement(el, "duration").text = dur or "0"
        elif el.tag == "attributes":
            el = copy.deepcopy(el)
            for c in el.findall("staves"):
                el.remove(c)
            for c in el.findall("clef"):
                if int(c.get("number") or 1) != staff:
                    el.remove(c)
        elif el.tag in ("direction", "sound") and not first:
            continue  # dynamics are read from the top staff only (spark_music.score)
        out.append(el)
    return out


def misfit(fill: list, metre: list) -> tuple[float, float]:
    """(share of overfull bars, share of bars that don't fill their metre exactly)."""
    n = len(fill) or 1
    size = [Fraction(4 * m[0], m[1]) for m in metre]
    return (sum(f > s for f, s in zip(fill, size)) / n, sum(f != s for f, s in zip(fill, size)) / n)


def carry_metre(page: dict, before: tuple | None) -> None:
    """Keep the previous page's metre where homr's opening guess fits the bars worse."""
    m = page["metre"]
    if before is None or not m or m[0] == before:
        return
    n = next((i for i, x in enumerate(m) if x != m[0]), len(m))
    if misfit(page["fill"][:n], [before] * n)[1] >= misfit(page["fill"][:n], m[:n])[1]:
        return
    page["metre"] = [before] * n + m[n:]
    for staff in page["staves"]:
        t = staff[0].find("attributes/time")
        if t is not None:
            t.find("beats").text, t.find("beat-type").text = str(before[0]), str(before[1])


def shift_octave(staff: list[ET.Element], klass: str) -> None:
    """Guitar, double bass and treble-clef tenor sound an octave below what is written."""
    if any(m.find(".//clef-octave-change") is not None for m in staff):
        return  # an "8" clef: the pitches are already the sounding ones
    clef = next((c for m in staff for c in m.iter("clef")), None)
    if klass in ("guitar", "contrabass") or (klass == "tenor" and clef is not None and clef.findtext("sign") == "G"):
        for m in staff:
            for o in m.iter("octave"):
                o.text = str(int(o.text) - 1)


STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}


def in_range(staff: list[ET.Element], klass: str) -> bool:
    if klass not in RANGE:
        return True
    lo, hi = RANGE[klass]
    ps = [12 * (int(p.findtext("octave")) + 1) + STEP[p.findtext("step")] + round(float(p.findtext("alter") or 0))
          for m in staff for p in m.iter("pitch")]
    return sum(not lo <= p <= hi for p in ps) <= 0.05 * len(ps)


# ------------------------------------------------------------------ pieces

def part_keys(classes: list[str]) -> list[tuple[str, int]]:
    """("violin", 0), ("violin", 1), ("viola", 0)...: which page staves continue each other."""
    seen = Counter()
    out = []
    for k in classes:
        out.append((k, seen[k]))
        seen[k] += 1
    return out


def join(pages: list[dict]) -> dict:
    """Pages in order -> {"parts": {key: [measure, ...]}, "finals": [bar index, ...]}."""
    keys = list(dict.fromkeys(k for p in pages for k in p["keys"]))
    # Page order of first appearance can put a piano-only opening first; the first part
    # carries metre, key and dynamics, so every gap is filled with that page's attributes.
    parts = {k: [] for k in keys}
    finals = []
    for p in pages:
        by_key = dict(zip(p["keys"], p["staves"]))
        top = p["staves"][0]
        base = len(parts[keys[0]])
        for k in keys:
            if k in by_key:
                parts[k] += by_key[k]
                continue
            for m in top:
                gap = ET.Element("measure")
                gap.extend(copy.deepcopy(a) for a in m.findall("attributes"))
                parts[k].append(gap)
        finals += [base + i + 1 for i, m in enumerate(top)
                   if any(b.findtext("bar-style") in ("heavy-heavy", "light-heavy") and b.find("repeat") is None
                          for b in m.findall("barline"))]
    return {"parts": parts, "finals": finals}


def opening(parts: dict, at: int) -> dict:
    """Per part, the attributes in force at bar `at`, so a later movement can start there."""
    out = {}
    for k, ms in parts.items():
        cur = {}
        for m in ms[:at]:
            for a in m.findall("attributes"):
                for c in a:
                    cur[(c.tag, c.get("number"))] = c
        out[k] = [copy.deepcopy(c) for c in cur.values()]
    return out


def movements(joined: dict) -> list[dict]:
    parts = joined["parts"]
    total = len(next(iter(parts.values())))
    cuts, last = [], 0
    for f in joined["finals"]:
        if f - last >= MOVEMENT_BARS and total - f >= MOVEMENT_BARS:
            cuts.append(f)
            last = f
    out = []
    for a, b in zip([0] + cuts, cuts + [total]):
        piece = {k: ms[a:b] for k, ms in parts.items()}
        if a:
            for k, attrs in opening(parts, a).items():
                el = ET.Element("attributes")
                el.extend(attrs)
                piece[k][0].insert(0, el)
        out.append(piece)
    return out


def to_xml(piece: dict) -> bytes:
    root = ET.Element("score-partwise", version="4.0")
    plist = ET.SubElement(root, "part-list")
    for i, (k, _) in enumerate(piece, 1):
        sp = ET.SubElement(plist, "score-part", id=f"P{i}")
        ET.SubElement(sp, "part-name").text = k
    for i, ms in enumerate(piece.values(), 1):
        part = ET.SubElement(root, "part", id=f"P{i}")
        for j, m in enumerate(ms, 1):
            m.set("number", str(j))
            part.append(m)
    return ET.tostring(root, encoding="utf-8")


def convert(job) -> tuple[list[dict], Counter]:
    """One read file -> its piece rows (files written to OUT) and page/piece counts."""
    row, rec, subjects = job
    why = Counter()
    bad = {x.split(":")[0] for x in row["rejected"]}
    paths = {int(p.stem.split("-")[1]): p for p in (CORPUS / "run" / row["id"]).glob("p-*.musicxml")}
    runs, cur, before, last_no = [], [], None, None
    for no in sorted(paths):
        path = paths[no]
        if cur and no != last_no + 1:
            runs.append(cur)
            cur, before = [], None
        last_no = no
        page = None
        if path.stem in bad:
            why["page: homr rejected"] += 1
        else:
            try:
                page = load_page(path)
            except (ET.ParseError, ValueError, TypeError, AttributeError):
                why["page: unreadable"] += 1
        if page is not None:
            classes = page_classes(page["sig"], subjects, rec.get("desc") or "")
            if classes is None:
                why["page: instruments unknown"] += 1
                page = None
        if page is not None:
            carry_metre(page, before)
            for s, k in zip(page["staves"], classes):
                shift_octave(s, k)
            if any(m not in TIME_SIGS_WHOLE for m in page["metre"]):
                why["page: odd time signature"] += 1
                page = None
            elif (mf := misfit(page["fill"], page["metre"]))[0] > MAX_OVERFULL or mf[1] > MAX_MISFIT:
                why["page: bars don't fit the metre"] += 1
                page = None
            elif not all(in_range(s, k) for s, k in zip(page["staves"], classes)):
                why["page: notes outside the instrument's range"] += 1
                page = None
        if page is None:
            if cur:
                runs.append(cur)
            cur, before = [], None
            continue
        why["page: used"] += 1
        page.update(keys=part_keys(classes), no=no)
        before = page["metre"][-1]
        cur.append(page)
    if cur:
        runs.append(cur)
    rows, n = [], 0
    facts = rec["facts"]
    for run in runs:
        for piece in movements(join(run)):
            bars = len(next(iter(piece.values())))
            if bars < MIN_BARS:
                why["piece: under 8 bars"] += 1
                continue
            n += 1
            path = OUT / f"{row['id']}-{n:02d}.mxl"
            with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
                z.writestr("score.musicxml", to_xml(piece))
            why["piece: written"] += 1
            rows.append({"path": str(path.relative_to(ROOT)), "omr_id": row["id"], "pages": [run[0]["no"], run[-1]["no"]],
                         "bars": bars, "composer": facts.get("composer") or (rec["creator"] or [""])[0],
                         "title": rec["item"].removeprefix("imslp-"), "desc": rec.get("desc"),
                         "period": facts.get("period"), "route": rec["route"], "licence": rec["licence"],
                         "licensor": rec["licensor"], "imslp": rec["source"]["imslp_page"],
                         "ia_item": rec["item"], "file": rec["file"]})
    return rows, why


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--sample", type=int, default=0, help="convert only every Nth file (a quick check)")
    a = ap.parse_args()

    def read(name):
        return [json.loads(x) for x in open(CORPUS / name) if x.endswith("\n")]  # skip a line being written
    accepted = {(r["item"], r["file"]): r for r in read("judged.jsonl") if r["verdict"] == "accept"}
    subjects = {r["item"]: r["subjects"] for r in read("selected.jsonl")}
    total = Counter()
    jobs = []
    for row in {r["id"]: r for r in read("run.jsonl")}.values():  # the latest row per file
        rec = accepted.get((row["item"], row["file"]))
        if not row.get("pages_read"):
            total["file: nothing read"] += 1
        elif rec is None:
            total["file: no longer accepted"] += 1
        elif rec["licence"] not in LICENCES:
            total["file: share-alike licence"] += 1
        elif piece_status(row["pages_read"], len(row["rejected"])) != "kept":
            total["file: over 20% of pages rejected"] += 1
        else:
            jobs.append((row, rec, subjects[row["item"]]))
    if a.sample:
        jobs = jobs[::a.sample]
    total["file: converted"] = len(jobs)
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.glob("*.mxl"):
        old.unlink()
    rows = []
    with Pool(a.workers) as pool:
        for r, why in pool.imap_unordered(convert, jobs, chunksize=4):
            rows += r
            total.update(why)
    rows.sort(key=lambda r: r["path"])
    tmp = OUT / "pieces.jsonl.part"
    tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows))
    tmp.replace(OUT / "pieces.jsonl")
    (OUT / "summary.json").write_text(json.dumps(dict(sorted(total.items())), indent=1) + "\n")
    print(json.dumps(dict(sorted(total.items())), indent=1))


if __name__ == "__main__":
    main()
