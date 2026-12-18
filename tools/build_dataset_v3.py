"""Build dataset v3: every clean source, real instruments, one manifest.

Usage (from the repo root):
    python3 -I tools/build_dataset_v3.py data/raw/dataset_v3 data/dataset_v3_summary.json
    python3 -I tools/build_dataset_v3.py data/raw/dataset_v3_1 data/dataset_v3_1_summary.json --with-nifc

Sources (each piece carries `source` and `licence` in the manifest):

  openscore-lieder     OpenScore Lieder (CC0), composer death year from the
                       corpus's own composers.yaml (Wikidata ids)
  openscore-quartets   OpenScore String Quartets (CC0), composers.tsv
  openscore-orchestra  OpenScore Orchestra (scores CC0; its theme annotations
                       are CC BY-SA and are never read: the reader takes
                       notes only), downloaded by the Codex session, read in
                       place; composer from the folder name via Wikidata
  mutopia              Mutopia Project MIDI (LilyPond), PD and CC BY only;
                       composer string from the .ly header via Wikidata or
                       life dates; pickups from the .ly source
                       (tools/scan_mutopia.py); CC BY typesetters credited
  nifc-chopin          (--with-nifc) First Editions of Fryderyk Chopin's Music,
                       The Fryderyk Chopin Institute, CC BY 4.0, **kern
  nifc-polish          (--with-nifc) Polish Music Heritage in Open Access, The
                       Fryderyk Chopin Institute, CC BY 4.0, **kern; each
                       file's own CC BY line, composer death year (CDT, cross-
                       checked with Wikidata), source date (PDT) through 1930
                       and no arranger fields are re-checked here. Both read
                       in place from the Codex research folder.
  pdmx                 PDMX (CC BY 4.0), keyboard scores by `safe`/`trad`
                       composers as in v2, and ensembles of any size by
                       `safe` composers (tools/filter_pdmx.py)

Every composer must have died before 1931 (traditional tunes only through
PDMX/Mutopia and only after the melody check). Each score part gets an
instrument class (spark_music.instruments); the lineup is the set of
classes. Filters per lineup:

  solo keyboard (piano/organ/harpsichord only): v2's two-hand texture rule
  everything else: at least 2 parts active in 20% of the bars, 8+ bars,
                   80+ notes, 3+ notes per bar

Then the v2 steps (copyright melody check for weakly attributed pieces,
major/minor KEY labels, hymn classifier for keyboard pieces), and
cross-source de-duplication: pieces are taken in source order (OpenScore,
Mutopia, PDMX; longest first within a source) and one whose 8-bar melody
grams are at least half covered by pieces already kept is dropped; a piece
sharing any 8-bar melody gram with a kept piece goes to that piece's split.

Writes tokens.npy, pieces.jsonl and vocab.json to the output dir and the
counts to the summary JSON.
"""
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
from build_dataset import HYMN_WRITERS, PIANO_WRITERS, TEXTURE, WEAK_MATCH, keep, norm_title, slug  # noqa: E402
from filter_pdmx import ARR, Composers, classify  # noqa: E402
from spark_music.analysis import LogReg, bars_from_tokens, label_modes, melody_grams, texture_features  # noqa: E402
from spark_music.instruments import INSTRUMENTS, instrument_of  # noqa: E402
from spark_music.kern import parse_kern  # noqa: E402
from spark_music.midi import parse_midi  # noqa: E402
from spark_music.score import ScoreError, parse_mxl, texture  # noqa: E402
from spark_music.tokens import ERAS, STYLES, TIME_SIGS, TIME_SIGS_WHOLE, Vocab, era_of  # noqa: E402

PDMX_ROOT = ROOT / "data/raw/pdmx/extracted"
OPENSCORE = ROOT / "data/raw/openscore"
ORCHESTRA = Path("/home/cdrappier/spark-music-source-research/openscore-orchestra/data")
MUTOPIA_MANIFEST = ROOT / "data/raw/mutopia/manifest.jsonl"
NIFC = Path("/home/cdrappier/spark-music-source-research/nifc")
WIKIDATA = ROOT / "data/raw/wikidata/composers.json"
SAFE_DIED = 1931
MIN_COMPOSER_PIECES = 15
# People who wrote hymn texts, not tunes. PDMX uploaders often credit the
# text's author, so the tune's real composer, and whether they died before
# 1931, is unknown: such pieces are left out (provenance rules, section 4).
# Crosby, Newton, Charles Wesley, Toplady.
TEXT_WRITERS = {"Q257456", "Q357301", "Q5083466", "Q712167"}


def composer_label(spellings: Counter) -> str:
    """The token name for a composer, from the ways their name is written.

    Dates, bracketed notes and titles ("Rev.", "Mrs.") are removed and the
    spellings that agree are pooled. A full given name beats initials
    ("Lelia Morris" over "Mrs. C. H. Morris"), a plain form beats an
    inverted one ("Czerny, C."), then the commonest wins."""
    pooled = Counter()
    for raw, n in spellings.items():
        t = re.sub(r"\(.*?\)|\[.*?\]", " ", raw)
        t = re.sub(r"(?<!\d)1\d{3}\s*[-–]\s*(1\d{3}|\d{2})(?!\d)|(?<!\d)1\d{3}(?!\d)", " ", t)
        t = re.sub(r"^\s*(rev|mrs|mr|dr|sir|arr|arranged by)\b\.?\s*", "", t, flags=re.I)
        t = " ".join(t.split()).strip(" ,;")
        if t:
            pooled[t] += n

    def rank(item):
        t, n = item
        words = re.findall(r"[^\W\d_]+", t)
        full_given = len(words) >= 2 and any(len(w) >= 3 for w in words[:-1])
        return (full_given, "," not in t, n)
    return slug(max(pooled.items(), key=rank)[0]) if pooled else ""
VAL_FRACTION = 0.03
KEYBOARDS = {"piano", "organ", "harpsichord"}
VOICES = {"soprano", "alto", "tenor", "bass", "voice"}
ENSEMBLE_RULE = {"bars": 8, "notes": 80, "notes_per_bar": 3.0, "active_parts": 2, "active_share": 0.2}
DUP_SHARE = 0.5
SOURCE_RANK = {"openscore-lieder": 0, "openscore-quartets": 0, "openscore-orchestra": 0, "nifc-chopin": 1,
               "nifc-polish": 1, "mutopia": 2, "pdmx": 3}
# Sampling weight = style weight x source weight x (0.5 for all-voice choirs).
STYLE_WEIGHT = {"keyboard": 1.0, "hymn": 0.35, "ensemble": 0.8}
SOURCE_WEIGHT = {"openscore-lieder": 1.5, "openscore-quartets": 1.5, "openscore-orchestra": 1.5,
                 "nifc-chopin": 1.5, "nifc-polish": 1.2, "mutopia": 1.2, "pdmx": 1.0}
CHOIR_WEIGHT = 0.5
LICENCE = {"openscore-lieder": "CC0 1.0", "openscore-quartets": "CC0 1.0",
           "openscore-orchestra": "CC0 1.0 (scores; CC BY-SA annotations not used)",
           "pdmx": "CC BY 4.0 (PDMX); uploader marked public domain / CC0",
           "nifc-chopin": "CC BY 4.0 (The Fryderyk Chopin Institute)",
           "nifc-polish": "CC BY 4.0 (The Fryderyk Chopin Institute)"}
CHOPIN_CREDIT = ("First Editions of Fryderyk Chopin's Music, Copyright 2017-2021 The Fryderyk Chopin Institute "
                 "(https://nifc.pl), https://chopinscores.org, "
                 "https://github.com/pl-wnifc/humdrum-chopin-first-editions, CC BY 4.0")
POLISH_CREDIT = ("Polish Music Heritage in Open Access, Copyright 2019-2022 Narodowy Instytut Fryderyka Chopina "
                 "(https://polishscores.org), https://github.com/pl-wnifc/humdrum-polish-scores, CC BY 4.0")

# v3 (already trained on) keeps the original metres; --with-nifc builds (v3.1 on) add
# whole-note beats (2/1, 3/1). Set in main() before the worker pool starts.
VOCAB_TMP = Vocab([], ERAS, STYLES, INSTRUMENTS)


# ------------------------------------------------------------------ sources

def read_lieder_composers(path: Path) -> dict:
    """Tiny reader for the corpus's composers.yaml (StrictYAML: key: value lines)."""
    out, cur = {}, None
    for line in path.read_text().splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" "):
            cur = {}
            out[line.rstrip(":").strip()] = cur
        elif cur is not None and ":" in line:
            k, v = line.strip().split(":", 1)
            cur[k.strip()] = v.strip()
    return {c["path"]: c for c in out.values() if "path" in c}


def openscore_candidates(name: str, comps: dict) -> list[dict]:
    root = OPENSCORE / name / "scores"
    out = []
    for p in sorted(root.rglob("*.mxl")):
        cdir = p.relative_to(root).parts[0]
        c = comps.get(cdir)
        died = int(c["died"]) if c and str(c.get("died", "")).isdigit() else None
        status = "safe" if died is not None and died < SAFE_DIED else "no"
        out.append({"source": f"openscore-{name}", "licence": LICENCE[f"openscore-{name}"], "fmt": "mxl",
                    "path": str(p), "composer": c["name"] if c else cdir, "qid": (c or {}).get("wikidata", ""),
                    "died": died, "status": status, "detail": "corpus metadata",
                    "title": "/".join(p.relative_to(root).parts[1:-1]), "credit": f"OpenScore {name.title()} (CC0)"})
    return out


def orchestra_candidates(cl) -> list[dict]:
    out = []
    if not ORCHESTRA.is_dir():
        return out
    for p in sorted(ORCHESTRA.rglob("*.mxl")):
        if p.name.endswith("_melody.mxl"):
            continue  # derived melody reductions carry the CC BY-SA annotations
        cdir = p.relative_to(ORCHESTRA).parts[0]
        last, _, first = cdir.replace("_", " ").partition(",")
        name = f"{first.strip()} {last.strip()}".strip()
        status, detail, qid, died = cl(name)
        out.append({"source": "openscore-orchestra", "licence": LICENCE["openscore-orchestra"], "fmt": "mxl",
                    "path": str(p), "composer": name, "qid": qid, "died": died, "status": status,
                    "detail": detail, "title": "/".join(p.relative_to(ORCHESTRA).parts[1:]),
                    "credit": "OpenScore Orchestra (CC0), transcribers named in each score"})
    return out


def single_instrument(text: str | None) -> str | None:
    """Class of a catalogue instrument field naming one instrument (or only keyboards)."""
    if not text:
        return None
    items = [x.strip() for x in re.split(r",|\band\b|&|/", text) if x.strip()]
    classes = [instrument_of(x) for x in items]
    if not classes or "other" in classes:
        return None
    if len(set(classes)) == 1:
        return classes[0]
    if set(classes) <= KEYBOARDS:
        # "Harpsichord, Piano": playable on either. Piano, the class nearly all
        # keyboard training data has; a lone "Harpsichord" stays harpsichord.
        return "piano" if "piano" in classes else classes[0]
    return None


def mutopia_candidates(cl) -> tuple[list[dict], Counter]:
    out, skipped = [], Counter()
    if not MUTOPIA_MANIFEST.exists():
        return out, skipped
    rows = [json.loads(line) for line in open(MUTOPIA_MANIFEST)]
    # Composer headers written as \markup{...} are not plain strings: use the
    # plain name other pieces with the same Mutopia composer code give.
    by_code = defaultdict(Counter)
    for r in rows:
        code = r["catalogue"].get("mutopiacomposer")
        for name in r["header"].get("composer", [])[:1]:
            if code and "\\" not in name:
                by_code[code][name] += 1
    for r in rows:
        h = r["header"]
        names = [n for n in h.get("composer", []) if "\\" not in n]
        code = r["catalogue"].get("mutopiacomposer")
        if not names and code in by_code:
            h["composer"] = [by_code[code].most_common(1)[0][0]]
            h["composer_from"] = ["other pieces with Mutopia composer code " + code]
        elif names:
            h["composer"] = names
        if r["pickup"] is None:
            skipped["mutopia: bar grid unknown (pickup)"] += 1
            continue
        lic_text = " ".join(h.get("copyright", []) + h.get("license", []) + [r["catalogue"].get("copyright") or ""])
        if re.search(r"share ?alike|by-sa|non-?commercial|by-nc|no ?deriv|by-nd", lic_text, re.I):
            skipped["mutopia: header licence is SA/NC/ND"] += 1
            continue
        name = (h.get("composer") or [""])[0]
        if not name:
            skipped["mutopia: no composer in source"] += 1
            continue
        status, detail, qid, died = cl(re.sub(r"\s+", " ", name))
        arr = (h.get("arranger") or [""])[0]
        if arr or ARR.search(name):
            who = arr or name[ARR.search(name).end():]
            maint = (h.get("maintainer") or [""])[0]
            if not (who and (cl(who)[0] == "safe" or (maint and maint.lower() in who.lower()))):
                skipped["mutopia: arranger not verifiably out of copyright"] += 1
                continue
        # Instrument per track: its name/program, else the catalogue's single instrument.
        fallback = single_instrument(r["catalogue"].get("mutopiainstrument"))
        classes = []
        for t in r["tracks"]:
            if "error" in t:
                classes = None
                break
            c = instrument_of(t["name"], t["program"])
            if t["program"] is None and c == "other":
                c = fallback
            classes.append(c)
        if not classes or None in classes:
            skipped["mutopia: instruments unknown"] += 1
            continue
        title = r["catalogue"].get("mutopiatitle") or r["catalogue"].get("title") or r["piece"]
        credit = "Mutopia Project"
        if r["licence"] == "CC BY":
            credit += f", typeset by {(h.get('maintainer') or ['?'])[0]} ({(h.get('copyright') or ['CC BY'])[0]})"
        out.append({"source": "mutopia", "licence": "Public Domain" if r["licence"] == "PD" else "CC BY",
                    "fmt": "midi", "path": r["midi"], "pickup": int(round(r["pickup"])), "track_classes": classes,
                    "composer": name, "qid": qid, "died": died, "status": status, "detail": detail,
                    "title": title + f" [{Path(r['midi']).stem}]", "credit": credit, "mutopia_piece": r["piece"],
                    "maintainer": (h.get("maintainer") or [""])[0], "header_copyright": (h.get("copyright") or [""])[0],
                    "composer_from": (h.get("composer_from") or ["the piece's .ly header"])[0]})
    return out, skipped


def kern_headers(text: str) -> dict:
    h: dict[str, list[str]] = {}
    for line in text.splitlines():
        if line.startswith("!!!") and ":" in line:
            k, v = line[3:].split(":", 1)
            h.setdefault(k.strip(), []).append(v.strip())  # reference records can also follow the music
    return h


def nifc_candidates(cl) -> tuple[list[dict], Counter]:
    """Both NIFC collections, re-checked file by file (see the module doc)."""
    import zipfile
    out, skipped = [], Counter()
    items = []
    for zp in sorted((NIFC / "chopin-first-editions").glob("first-editions-*.zip")):
        with zipfile.ZipFile(zp) as z:
            for name in z.namelist():
                if name.endswith(".krn") and ".." not in Path(name).parts:
                    items.append(("nifc-chopin", f"{zp}::{name}", z.read(name).decode("utf-8", "replace")))
    for p in sorted((NIFC / "polish-heritage-selected").rglob("*.krn")):
        items.append(("nifc-polish", str(p), p.read_text(encoding="utf-8", errors="replace")))
    # The publisher's own MusicXML export of a Humdrum file (Codex's manifest links them by
    # archive member). Used only when that Humdrum file passes every check below but the
    # kern reader can't read it; the export itself carries only the copyright line.
    xml_of = {}
    man = NIFC / "polish-heritage-musicxml" / "manifest.jsonl"
    if man.exists():
        for line in open(man):
            r = json.loads(line)
            if "path" not in r:
                continue  # an export that failed to download
            member = r.get("archive_member", "")
            rel = "/".join(member.split("/")[1:])
            xp = NIFC / "polish-heritage-musicxml" / r["path"]
            if rel and xp.exists() and ".." not in Path(r["path"]).parts:  # rows without a file are skipped above
                xml_of[rel] = str(xp)
    for src, path, text in items:
        h = kern_headers(text)
        com = (h.get("COM") or [""])[0]
        if len(h.get("COM", [])) != 1 or not com:
            skipped[f"{src}: no single composer"] += 1
            continue
        if src == "nifc-polish":
            if "CC-BY-4.0" not in " ".join(h.get("YEM", [])):
                skipped[f"{src}: no per-file CC BY 4.0 line"] += 1
                continue
            m = re.fullmatch(r"(\d{4})(?:/\d{1,2}){0,2}", (h.get("PDT") or [""])[0])
            if not m or int(m.group(1)) > 1930:
                skipped[f"{src}: source date unknown or after 1930"] += 1
                continue
        if any(v.strip() for k in ("ARR", "LAR") for v in h.get(k, [])):
            skipped[f"{src}: names an arranger"] += 1
            continue
        last, _, first = com.partition(",")
        name = f"{first.strip()} {last.strip()}".strip()
        cdt = re.search(r"-~?(\d{4})", (h.get("CDT") or [""])[0])
        died = int(cdt.group(1)) if cdt else None
        status, detail, qid, wd_died = cl(name)
        if src == "nifc-chopin":
            died = died or 1849
        if died is None or died >= SAFE_DIED or (status in ("no", "eu_only")):
            skipped[f"{src}: composer not verifiably dead before 1931"] += 1
            continue
        title = " / ".join(x for x in ((h.get("OTL") or [""])[0], (h.get("OPS") or [""])[0],
                                        (h.get("OMV") or [""])[0]) if x) or Path(path.split("::")[-1]).stem
        enc = "; ".join(h.get("ENC", [])[:2])
        rel = str(Path(path).relative_to(NIFC / "polish-heritage-selected")) if src == "nifc-polish" else ""
        out.append({"source": src, "licence": LICENCE[src], "fmt": "kern", "path": path, "composer": name,
                    "fallback_xml": xml_of.get(rel),
                    "qid": qid if status == "safe" else "", "died": died, "status": "safe",
                    "detail": f"CDT {died}; wikidata: {status} {wd_died}", "title": title,
                    "credit": (CHOPIN_CREDIT if src == "nifc-chopin" else POLISH_CREDIT)
                    + (f"; encoded by {enc}" if enc else "")})
    return out, skipped


def pdmx_candidates() -> list[dict]:
    out = []
    for r in csv.DictReader(open(ROOT / "data/raw/pdmx/selected.csv")):
        kb = r["piano"] == "1" or r["keyboard"] == "1"
        if kb and r["status"] in ("safe", "trad"):
            kind = "keyboard"
        elif not kb and r["status"] == "safe" and int(r["parts"] or 0) >= 2:
            kind = "ensemble"
        else:
            continue
        out.append({"source": "pdmx", "licence": LICENCE["pdmx"], "fmt": "mxl",
                    "path": str(PDMX_ROOT / r["mxl"].lstrip("./")), "mxl": r["mxl"], "metadata": r["metadata"],
                    "composer": r["composer"], "qid": r["qid"], "died": r["died"], "status": r["status"],
                    "detail": r["detail"], "title": r["title"], "pdmx_kind": kind, "credit": "PDMX (CC BY 4.0)"})
    return out


# ------------------------------------------------------------------ parsing

def active_parts(s, share: float) -> int:
    bars = defaultdict(set)
    for n in s.notes:
        bars[n.part].add(n.bar)
    return sum(1 for b in bars.values() if len(b) >= share * len(s.bars))


def work(c):
    kern_info = None
    try:
        if c["fmt"] == "midi":
            s = parse_midi(c["path"], pickup=c["pickup"])
        elif c["fmt"] == "kern":
            if "::" in c["path"]:
                import zipfile
                zp, member = c["path"].split("::", 1)
                with zipfile.ZipFile(zp) as z:
                    text = z.read(member).decode("utf-8", "replace")
            else:
                text = Path(c["path"]).read_text(encoding="utf-8", errors="replace")
            try:
                s, kern_info = parse_kern(text)
            except ScoreError:
                if not c.get("fallback_xml"):
                    raise
                s = parse_mxl(c["fallback_xml"])  # the publisher's MusicXML of the same file
                c = dict(c, fmt="mxl", path=c["fallback_xml"], kern_path=c["path"])
        else:
            s = parse_mxl(c["path"], max_irregular=c.get("max_irregular", 0.05))
    except ScoreError as e:
        return c, None, f"parse: {str(e).split(':')[0].split(' ')[-1]}"
    except Exception as e:
        return c, None, f"error: {type(e).__name__}"
    if c["fmt"] == "midi":
        classes = c["track_classes"]
        if len(classes) != len(s.parts):
            return c, None, "midi tracks changed"
    elif c["fmt"] == "kern":
        # Unnamed parts: two staves are a keyboard (piano); a single unnamed staff is unknown.
        classes = []
        for p, st in zip(s.parts, kern_info["staves_per_part"]):
            k = instrument_of(p["name"])
            classes.append(k if k != "other" else ("piano" if st >= 2 else None))
        if None in classes:
            return c, None, "instruments unknown"
    else:
        classes = [instrument_of(p["name"], p["program"]) for p in s.parts]
    lineup = VOCAB_TMP.lineup_of(s, classes)
    tx = texture(s)
    if set(lineup) <= KEYBOARDS:
        why = keep(tx)
        group = "keyboard"
    else:
        group = "ensemble"
        r = ENSEMBLE_RULE
        why = ""
        if tx["bars"] < r["bars"] or tx["notes"] < r["notes"] or tx["notes_per_bar"] < r["notes_per_bar"]:
            why = "ensemble: too few notes"
        elif active_parts(s, r["active_share"]) < r["active_parts"]:
            why = "ensemble: fewer than 2 active parts"
    if why:
        return c, None, why
    try:
        body, bars = VOCAB_TMP.encode(s, classes)
    except ValueError as e:
        return c, None, f"encode: {str(e).split(' ')[0]}"
    parts = [{"name": p["name"][:60], "program": p["program"], "class": k} for p, k in zip(s.parts, classes)]
    return c, {"body": body, "bars": bars, "lineup": lineup, "group": group, "tx": tx, "parts": parts}, ""


def ref_grams(row):
    try:
        body, _ = VOCAB_TMP.encode(parse_mxl(str(PDMX_ROOT / row["mxl"].lstrip("./"))))
    except Exception:
        return row["mxl"], []
    return row["mxl"], list(melody_grams(bars_from_tokens(body, VOCAB_TMP)))


def family(lineup: list[str]) -> str:
    s = set(lineup)
    if s <= KEYBOARDS:
        return "solo keyboard"
    if s <= VOICES:
        return "choir / voices"
    if s & VOICES and s - VOICES <= KEYBOARDS:
        return "voice(s) + keyboard"
    strings = {"violin", "viola", "cello", "contrabass", "strings"}
    winds = {"flute", "recorder", "oboe", "clarinet", "bassoon", "saxophone", "horn", "trumpet", "trombone", "tuba"}
    if s <= strings:
        return "strings"
    if s <= winds:
        return "winds / brass"
    if len(s & (strings | winds | {"timpani"})) >= 6:
        return "orchestra"
    return "mixed chamber"


# ------------------------------------------------------------------ main

def main(out_dir, summary_json, *flags):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    comps = Composers(json.load(open(WIKIDATA)))
    cache = {}

    def cl(name):
        if name not in cache:
            cache[name] = classify(name, comps)
        return cache[name]

    global VOCAB_TMP
    ts_list = TIME_SIGS_WHOLE if "--with-nifc" in flags else TIME_SIGS
    VOCAB_TMP = Vocab([], ERAS, STYLES, INSTRUMENTS, ts_list)
    lieder = openscore_candidates("lieder", read_lieder_composers(OPENSCORE / "lieder/data/composers.yaml"))
    qc = {r["path"]: {"name": r["name"], "died": r["died"], "wikidata": r["wikidata"], "path": r["path"]}
          for r in csv.DictReader(open(OPENSCORE / "quartets/data/composers.tsv"), delimiter="\t")}
    quartets = openscore_candidates("quartets", qc)
    orchestra = orchestra_candidates(cl)
    mutopia, reasons = mutopia_candidates(cl)
    pdmx = pdmx_candidates()
    nifc = []
    if "--with-nifc" in flags:
        nifc, skipped = nifc_candidates(cl)
        reasons.update(skipped)
    cands = lieder + quartets + orchestra + nifc + mutopia + pdmx
    # Composer rule for the non-PDMX sources (PDMX rows were classified by filter_pdmx).
    ok = []
    for c in cands:
        if c.get("qid") in TEXT_WRITERS:
            reasons[f"{c['source']}: credited to a hymn-text writer, tune's composer unknown"] += 1
        elif c["status"] == "safe" or (c["status"] == "trad" and c["source"] in ("pdmx", "mutopia")):
            ok.append(c)
        else:
            reasons[f"{c['source']}: composer not verifiably dead before 1931 ({c['status']})"] += 1
    cands = ok
    print(f"{len(cands)} candidates: {Counter(c['source'] for c in cands)}", file=sys.stderr)

    all_rows = list(csv.DictReader(open(ROOT / "data/raw/pdmx/selected.csv")))
    refs = [r for r in all_rows if r["status"] in ("no", "eu_only")]
    kept = []
    workers = next((int(f.split("=")[1]) for f in flags if f.startswith("--workers=")), 18)
    with Pool(workers) as pool:
        for i, (c, enc, why) in enumerate(pool.imap_unordered(work, cands, chunksize=8)):
            if why:
                reasons[f"{c['source']}: {why}"] += 1
            else:
                kept.append((c, enc))
            if i % 4000 == 0:
                print(f"  {i}/{len(cands)} parsed, {len(kept)} kept", file=sys.stderr, flush=True)
        ref_path = ROOT / "data/raw/dataset_v3/ref_melody_grams.json"  # cached: the reference set is fixed
        if ref_path.exists():
            ref = {int(h): m for h, m in json.loads(ref_path.read_text()).items()}
        else:
            ref = {}
            for i, (mxl, grams) in enumerate(pool.imap_unordered(ref_grams, refs, chunksize=16)):
                for h in grams:
                    ref.setdefault(h, mxl)
            ref_path.write_text(json.dumps({str(k): v for k, v in ref.items()}))
    print(f"kept {len(kept)}; {len(ref)} reference melody grams", file=sys.stderr, flush=True)

    # Copyright melody check, then mode labels.
    titles = {r["mxl"]: (r["title"], r["composer"]) for r in all_rows}
    checked, matches, modes = [], [], Counter()
    for c, e in kept:
        grams = melody_grams(bars_from_tokens(e["body"], VOCAB_TMP))
        e["grams"] = grams
        hits = {ref[h] for h in grams if h in ref}
        weak = c["status"] == "trad" or str(c["detail"]).startswith(WEAK_MATCH)
        if hits:
            matches.append({"piece": [c["source"], c["title"], c["composer"], c["status"]], "weak": weak,
                            "matches": [list(titles.get(m, (m, ""))) for m in sorted(hits)[:3]]})
            if weak:
                reasons[f"{c['source']}: melody matches a score by a composer in (or maybe in) copyright"] += 1
                continue
        body, _ = label_modes(e["body"], VOCAB_TMP)
        e["body"] = body
        modes["minor" if any(VOCAB_TMP.key0 + 12 <= t < VOCAB_TMP.key0 + 24 for t in body) else "major"] += 1
        checked.append((c, e))
    kept = checked

    # Cross-source de-duplication (OpenScore > Mutopia > PDMX, longest first).
    kept.sort(key=lambda k: (SOURCE_RANK[k[0]["source"]], -len(k[1]["body"]), k[0]["path"]))
    owner: dict[int, int] = {}
    deduped, dup_pairs = [], Counter()
    group_of: list[int] = []  # index into deduped of the piece whose split this one follows
    for c, e in kept:
        g = e["grams"]
        hits = Counter(owner[h] for h in g if h in owner)
        covered = sum(hits.values()) / len(g) if g else 0.0
        if covered >= DUP_SHARE:
            j = hits.most_common(1)[0][0]
            reasons[f"{c['source']}: duplicate of a kept piece"] += 1
            dup_pairs[(c["source"], deduped[j][0]["source"])] += 1
            continue
        i = len(deduped)
        group_of.append(group_of[hits.most_common(1)[0][0]] if hits else i)
        for h in g:
            owner.setdefault(h, i)
        deduped.append((c, e))
    kept = deduped
    print(f"after de-duplication {len(kept)}", file=sys.stderr, flush=True)

    # Style: hymn classifier on solo-keyboard pieces (as v2); ensembles are `ensemble`.
    feats = {i: texture_features(e["body"], VOCAB_TMP) for i, (c, e) in enumerate(kept) if e["group"] == "keyboard"}
    lab = [(feats[i], int(c["qid"] in HYMN_WRITERS)) for i, (c, e) in enumerate(kept)
           if i in feats and c["qid"] in HYMN_WRITERS | PIANO_WRITERS]
    clf = LogReg().fit([x for x, _ in lab], [y for _, y in lab])
    acc = float(np.mean((clf.prob([x for x, _ in lab]) > 0.5) == np.array([y for _, y in lab])))
    print(f"hymn classifier: {len(lab)} labelled, accuracy {acc:.3f}", file=sys.stderr)

    def ident(c):
        if c["qid"]:
            return c["qid"]
        if c["status"] == "trad":
            return "trad"
        # Names written with life dates ("W. A. Mozart (1756-1791)") were classified
        # by the dates, without a Wikidata id: look the bare name up for identity.
        bare = re.sub(r"[\(\[].*?[\)\]]", "", c["composer"]).strip()
        if bare != c["composer"].strip():
            st, _, qid, _ = cl(bare)
            if qid and st == "safe":
                return qid
        return c["composer"]
    names = defaultdict(Counter)
    for c, _ in kept:
        names[ident(c)][c["composer"].strip()] += 1
    count = Counter(ident(c) for c, _ in kept)
    composers = {}
    for cid, n in count.most_common():
        if cid == "trad" or n < MIN_COMPOSER_PIECES:
            continue
        label = composer_label(names[cid])
        if label and label not in composers.values():
            composers[cid] = label
    vocab = Vocab(sorted(composers.values()), ERAS, STYLES, INSTRUMENTS, ts_list)
    assert vocab.itos[: vocab["COMP_other"]] == VOCAB_TMP.itos[: VOCAB_TMP["COMP_other"]]
    (out / "vocab.json").write_text(json.dumps(vocab.to_json()))

    # Splits: v2's title+composer hash, then follow the group's first piece.
    split = []
    for i, (c, e) in enumerate(kept):
        if group_of[i] != i:
            split.append(split[group_of[i]])
            continue
        h = hashlib.sha1((norm_title(c["title"]) + "|" + ident(c)).encode()).digest()
        split.append("val" if h[0] / 256 < VAL_FRACTION else "train")

    all_tokens, pieces, offset = [], [], 0
    C = defaultdict(Counter)
    for i, (c, e) in enumerate(kept):
        era = era_of(c["status"], c["died"])
        if era is None:
            reasons[f"{c['source']}: no era (unknown death year)"] += 1
            continue
        body = e["body"]
        if e["group"] == "keyboard":
            style = "hymn" if clf.prob([feats[i]])[0] > 0.5 else "keyboard"
        else:
            style = "ensemble"
        choir = set(e["lineup"]) <= VOICES
        weight = round(STYLE_WEIGHT[style] * SOURCE_WEIGHT[c["source"]] * (CHOIR_WEIGHT if choir else 1.0), 3)
        pitches = [t - vocab.pitch0 + 21 for t in body if vocab.pitch0 <= t < vocab.pitch0 + 88]
        rec = {"offset": offset, "length": len(body), "bars": e["bars"], "era": era,
               "composer": composers.get(ident(c)), "style": style, "lineup": e["lineup"], "weight": weight,
               "split": split[i], "lo": min(pitches), "hi": max(pitches),
               "source": c["source"], "licence": c["licence"], "credit": c["credit"], "path": c["path"],
               "title": c["title"], "composer_string": c["composer"], "status": c["status"], "qid": c["qid"],
               "died": c["died"], "detail": c["detail"], "parts": e["parts"], "texture": e["tx"]}
        for k in ("mxl", "metadata", "mutopia_piece", "maintainer", "header_copyright", "pickup", "composer_from",
                  "kern_path"):
            if k in c:
                rec[k] = c[k]
        pieces.append(rec)
        all_tokens.append(np.asarray(body, dtype=np.uint16))
        offset += len(body)
        n = len(body)
        fam = family(e["lineup"])
        for key, val in (("source", c["source"]), ("era", era), ("style", style), ("family", fam),
                         ("lineup", "+".join(e["lineup"])), ("split", split[i]),
                         ("composer", composers.get(ident(c)) or "(other)")):
            C[key + "_pieces"][val] += 1
            C[key + "_tokens"][val] += n
        C["sampled"][style] += n * weight
        C["family_sampled"][fam] += n * weight
        C["source_era_tokens"][f"{c['source']}|{era}"] += n
    np.save(out / "tokens.npy", np.concatenate(all_tokens))
    with open(out / "pieces.jsonl", "w") as f:
        for p in pieces:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")

    def table(key):
        return {k: {"pieces": C[key + "_pieces"][k], "tokens": C[key + "_tokens"][k]}
                for k, _ in C[key + "_tokens"].most_common()}
    tot = sum(C["family_sampled"].values())
    summary = {
        "sources": {k: LICENCE.get(k, "Public Domain or CC BY (per piece)") for k in SOURCE_RANK},
        "pieces": len(pieces), "tokens": offset,
        "by_source": table("source"), "by_era": table("era"), "by_style": table("style"),
        "by_family": table("family"),
        "family_share_of_training_samples": {k: round(v / tot, 3) for k, v in C["family_sampled"].most_common()},
        "top_lineups": dict(list(table("lineup").items())[:40]),
        "by_split": table("split"),
        "by_source_era_tokens": dict(C["source_era_tokens"].most_common()),
        "rules": {"keyboard_texture": TEXTURE, "ensemble": ENSEMBLE_RULE, "duplicate_share": DUP_SHARE,
                  "style_weight": STYLE_WEIGHT, "source_weight": SOURCE_WEIGHT, "choir_weight": CHOIR_WEIGHT},
        "hymn_classifier": {"labelled": len(lab), "training_accuracy": round(acc, 3)},
        "modes": dict(modes),
        "melody_matches": {"weak_attribution_dropped": sum(1 for m in matches if m["weak"]),
                           "well_attributed_kept": sum(1 for m in matches if not m["weak"]),
                           "dropped": [m["piece"] for m in matches if m["weak"]][:200]},
        "duplicates_dropped_by_source_pair": {f"{a} dup of {b}": n for (a, b), n in dup_pairs.most_common()},
        "dropped": dict(reasons.most_common()),
        "composer_tokens": composers,
        "pieces_per_composer": dict(C["composer_pieces"].most_common()),
        "vocab_size": len(vocab),
    }
    Path(summary_json).write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: summary[k] for k in ("pieces", "tokens", "by_source", "by_family", "vocab_size")}),
          file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:])
