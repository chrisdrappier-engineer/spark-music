"""Derive aggregate song-form statistics from three public annotation sets.

  python -I tools/extract_form_stats.py data/raw data/form_stats.json

Reads only section labels and their timing (plus bar lines/downbeats to get
lengths in bars). Writes aggregates per group; no titles, artists, chords or
per-song records are kept, and form patterns are listed only when at least
MIN_PATTERN songs in a group share them.

Sources (see data/ATTRIBUTION.md):
  McGill Billboard 2.0 (CC0): sections + bar lines, grouped by chart decade
  SALAMI 2.0 (CC0): section functions in seconds, grouped by class
  Harmonix Set (MIT): sections + downbeats, grouped by genre
"""

from __future__ import annotations

import bisect
import csv
import glob
import json
import os
import re
import statistics
import sys
from collections import Counter, defaultdict

MIN_PATTERN = 5
MIN_GENRE = 25

DROP = {"silence", "end", "applause", "noise", "talking", "spoken", "spokenvoice",
        "stagesounds", "stagespeaking", "crowdsounds", "voice", "fadein"}


def norm(label: str) -> str | None:
    """Map a raw section label from any source onto one shared vocabulary."""
    k = re.sub(r"[^a-z]", "", label.lower())
    k = re.sub(r"(one|two|three|four|a|b)$", "", k) if k not in ("chorusa", "chorusb") else k[:-1]
    if not k or k in DROP:
        return None
    table = [
        ("postchorus", "postchorus"), ("prechorus", "prechorus"), ("preverse", "transition"),
        ("intro", "intro"), ("opening", "intro"),
        ("instchorus", "instrumental"), ("chorusinst", "instrumental"),
        ("chorus", "chorus"), ("refrain", "chorus"),
        ("verse", "verse"), ("bridge", "bridge"),
        ("solo", "solo"), ("gtr", "solo"), ("guitar", "solo"),
        ("breakdown", "breakdown"), ("break", "breakdown"), ("bre", "breakdown"),
        ("interlude", "instrumental"), ("inst", "instrumental"), ("mainriff", "instrumental"),
        ("build", "instrumental"),
        ("trans", "transition"),
        ("outro", "outro"), ("coda", "outro"), ("fadeout", "outro"), ("out", "outro"),
        ("head", "head"), ("theme", "theme"), ("development", "theme"), ("recap", "theme"),
        ("variation", "theme"), ("exposition", "theme"),
    ]
    for prefix, out in table:
        if k.startswith(prefix):
            return out
    return "other"


def trim(sections):
    """Drop unlabeled 'other' padding at the edges (SALAMI's no_function)."""
    while sections and sections[0]["label"] == "other":
        sections.pop(0)
    while sections and sections[-1]["label"] == "other":
        sections.pop()
    return sections


# ------------------------------------------------------------------ sources

def billboard(root: str):
    idx = {}
    for r in csv.DictReader(open(f"{root}/billboard/index.csv", encoding="utf-8")):
        if r["title"]:
            idx[r["id"].zfill(4)] = (r["chart_date"][:4], (r["title"], r["artist"]))
    seen = set()
    for path in sorted(glob.glob(f"{root}/billboard/x/McGill-Billboard/*/salami_chords.txt")):
        sid = os.path.basename(os.path.dirname(path))
        if sid not in idx:
            continue
        year, key = idx[sid]
        if key in seen:  # chart re-entries of the same song
            continue
        seen.add(key)
        sections, end = [], None
        for line in open(path, encoding="utf-8", errors="ignore"):
            if line.startswith("#") or "\t" not in line:
                continue
            t, body = line.rstrip("\n").split("\t", 1)
            t = float(t)
            parts = [p.strip() for p in body.split(",")]
            if parts and parts[0] in ("end", "silence"):
                if parts[0] == "end":
                    end = t
                if sections and sections[-1].get("end") is None and parts[0] == "end":
                    sections[-1]["end"] = t
                continue
            label = None
            if len(parts) >= 2 and re.fullmatch(r"[A-Z]'*", parts[0]) and not parts[1].startswith("|"):
                label = norm(parts[1])
            bars = 0
            for p in parts:
                if p.startswith("|"):
                    m = re.search(r"x(\d+)\s*$", p)
                    bars += (p.count("|") - 1) * (int(m.group(1)) if m else 1)
            if label:
                if sections:
                    sections[-1].setdefault("end", t)
                sections.append({"label": label, "start": t, "bars": bars})
            elif sections and "end" not in sections[-1]:
                sections[-1]["bars"] += bars
        for a, b in zip(sections, sections[1:]):
            a["end"] = b["start"]
        if sections and sections[-1].get("end") is None:
            sections[-1]["end"] = end or sections[-1]["start"]
        sections = trim(sections)
        if sections:
            yield f"decade:{int(year) // 10 * 10}s", sections


def salami(root: str):
    base = glob.glob(f"{root}/salami/x/*")[0]
    meta = {r["SONG_ID"]: r for r in csv.DictReader(
        open(f"{base}/metadata/metadata.csv", encoding="utf-8", errors="ignore"))}
    classes = {"popular": "popular", "jazz": "jazz", "classical": "classical",
               "world": "world", "Live_Music_Archive": "live"}
    for d in sorted(glob.glob(f"{base}/annotations/*")):
        sid = os.path.basename(d)
        cls = classes.get(meta.get(sid, {}).get("CLASS", ""))
        if not cls:
            continue
        path = next((p for p in (f"{d}/parsed/textfile1_functions.txt",
                                 f"{d}/parsed/textfile2_functions.txt") if os.path.exists(p)), None)
        if not path:
            continue
        rows = []
        for line in open(path, encoding="utf-8", errors="ignore"):
            m = re.match(r"\s*([\d.]+)\s+(\S+?)(?:[\d.]+)?\s*$", line)
            if m:
                rows.append((float(m.group(1)), m.group(2)))
        sections = []
        for (t, lab), nxt in zip(rows, rows[1:] + [(None, None)]):
            label = norm(lab)
            if label and nxt[0] is not None:
                sections.append({"label": label, "start": t, "end": nxt[0], "bars": None})
        sections = trim(sections)
        if sections:
            yield f"class:{cls}", sections


def harmonix(root: str):
    base = glob.glob(f"{root}/harmonix/x/*/dataset")[0]
    meta = {r["File"]: r for r in csv.DictReader(open(f"{base}/metadata.csv", encoding="utf-8"))}
    counts = Counter(r["Genre"] for r in meta.values())
    for path in sorted(glob.glob(f"{base}/segments/*.txt")):
        name = os.path.basename(path)[:-4]
        if name not in meta:
            continue
        genre = meta[name]["Genre"] or "other"
        group = f"genre:{genre}" if counts[genre] >= MIN_GENRE else "genre:other"
        downbeats = []
        bpath = f"{base}/beats_and_downbeats/{name}.txt"
        if os.path.exists(bpath):
            for line in open(bpath):
                f = line.split()
                if len(f) >= 2 and f[1] == "1":
                    downbeats.append(float(f[0]))
        rows = []
        for line in open(path, encoding="utf-8", errors="ignore"):
            f = line.split()
            if len(f) >= 2:
                rows.append((float(f[0]), f[1]))
        sections = []
        for (t, lab), nxt in zip(rows, rows[1:]):
            label = norm(lab)
            if label:
                bars = None
                if downbeats:
                    tol = 0.15
                    bars = bisect.bisect_left(downbeats, nxt[0] - tol) - bisect.bisect_left(downbeats, t - tol)
                sections.append({"label": label, "start": t, "end": nxt[0], "bars": bars})
        sections = trim(sections)
        if sections:
            yield group, sections


# ------------------------------------------------------------------ aggregate

def quartiles(xs):
    xs = sorted(xs)
    if not xs:
        return None
    q = statistics.quantiles(xs, n=4) if len(xs) > 1 else [xs[0]] * 3
    return [round(q[0], 1), round(statistics.median(xs), 1), round(q[2], 1)]


def collapse(labels):
    out = []
    for lab in labels:
        if not out or out[-1] != lab:
            out.append(lab)
    return out


def aggregate(songs):
    n = len(songs)
    presence, counts = Counter(), defaultdict(list)
    bars, secs = defaultdict(Counter), defaultdict(list)
    trans = defaultdict(Counter)
    patterns = Counter()
    n_sections, durations = [], []
    for sections in songs:
        labels = [s["label"] for s in sections]
        n_sections.append(len(labels))
        durations.append(sections[-1]["end"] - sections[0]["start"])
        c = Counter(labels)
        for lab, k in c.items():
            presence[lab] += 1
            counts[lab].append(k)
        for s in sections:
            d = s["end"] - s["start"]
            if d > 0:
                secs[s["label"]].append(d)
            if s["bars"]:
                bars[s["label"]][min(s["bars"], 33)] += 1
        for a, b in zip(["^"] + labels, labels + ["$"]):
            trans[a][b] += 1
        patterns[" ".join(collapse(labels))] += 1
    return {
        "songs": n,
        "sections_per_song": quartiles(n_sections),
        "seconds_per_song": quartiles(durations),
        "labels": {
            lab: {
                "share_of_songs": round(presence[lab] / n, 3),
                "mean_count_when_present": round(statistics.mean(counts[lab]), 2),
                "seconds": quartiles(secs[lab]),
                "bars": {str(k): v for k, v in sorted(bars[lab].items())} if bars[lab] else None,
            }
            for lab, _ in presence.most_common()
        },
        "transitions": {a: dict(b.most_common()) for a, b in trans.items()},
        "patterns": {p: k for p, k in patterns.most_common() if k >= MIN_PATTERN},
    }


def main(root: str, out: str) -> None:
    result = {"_about": (
        "Aggregate song-form statistics. Labels are normalised across sources; "
        "'bars' are histograms of section length in bars (33 = 33 or more); "
        "'seconds' are [p25, median, p75]; transitions count label -> next label "
        "with ^ = start and $ = end; patterns (consecutive repeats collapsed) are "
        f"listed only when shared by >= {MIN_PATTERN} songs. See ATTRIBUTION.md."),
        "sources": {}}
    for name, fn in (("billboard", billboard), ("salami", salami), ("harmonix", harmonix)):
        groups = defaultdict(list)
        for group, sections in fn(root):
            groups[group].append(sections)
        allsongs = [s for g in groups.values() for s in g]
        result["sources"][name] = {"all": aggregate(allsongs),
                                   **{g: aggregate(v) for g, v in sorted(groups.items())}}
        print(f"{name}: {len(allsongs)} songs in {len(groups)} groups: "
              + ", ".join(f"{g}={len(v)}" for g, v in sorted(groups.items())))
    with open(out, "w") as f:
        json.dump(result, f, indent=1)
    print("wrote", out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
