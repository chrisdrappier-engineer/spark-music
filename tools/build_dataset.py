"""Build the piano training set from the filtered PDMX selection.

Usage (from the repo root, after tools/filter_pdmx.py):
    python3 -I tools/build_dataset.py data/raw/pdmx/selected.csv data/raw/dataset data/dataset_summary.json

Takes two kinds of score, both only by composers who died before 1931
(`safe`) or traditional (`trad`, keyboard only):

  keyboard  piano only, or at most two keyboard parts (piano, harpsichord,
            clavinet, organ)
  ensemble  2-6 parts of anything else (string quartets, choirs, songs,
            trios...), all parts folded onto one keyboard

Each is parsed (spark_music.score), dropped without real keyboard texture
(two hands/staves both playing, several notes per bar, some chords), and
tokenised (spark_music.tokens). Then:

  - mode: KEY tokens of major signatures become the relative minor where the
    music is minor (analysis.label_modes)
  - style: keyboard scores are split into `keyboard` (idiomatic piano
    writing) and `hymn` (hymn/chorale/part-song block chords) by a small
    texture classifier fitted on known hymn writers vs. known piano
    composers; ensemble scores are style `ensemble`
  - weight: how often training samples the piece relative to its length
    (STYLE_WEIGHT), so hymns no longer dominate
  - copyright melody check: the top line of every piece whose attribution
    is weak (`trad`, or a composer matched only via abbreviation/partial
    given names) is compared with every score by a composer who is or may
    be in copyright (`no`, `eu_only`); an 8-bar match drops the piece. For
    well-attributed pieces matches are only counted (modern arrangements of
    old tunes are expected there).

Writes to the output dir (gitignored, under data/raw/):
    tokens.npy      all piece bodies concatenated (uint16)
    pieces.jsonl    one line per piece: offsets, bar starts, era, style,
                    weight, composer, split, pitch range, provenance (PDMX
                    path + metadata id, composer string, status, Wikidata id)
    vocab.json
and the aggregate counts to the summary JSON (committed).
"""
import csv
import hashlib
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spark_music.analysis import LogReg, bars_from_tokens, label_modes, melody_grams, texture_features  # noqa: E402
from spark_music.score import ScoreError, parse_mxl, texture  # noqa: E402
from spark_music.tokens import Vocab, era_of  # noqa: E402

PDMX_ROOT = Path("data/raw/pdmx/extracted")
MIN_COMPOSER_PIECES = 15
VAL_FRACTION = 0.03
TEXTURE = {"bars": 8, "notes": 80, "staves": 2, "both_hands": 0.5, "notes_per_bar": 4.0, "poly": 0.15}
MAX_ENSEMBLE_PARTS = 6
STYLE_WEIGHT = {"keyboard": 1.0, "hymn": 0.35, "ensemble": 0.5}
# Classifier labels (Wikidata ids). Hymn writers: Kirkpatrick, Sweney, Towner,
# Doane, Lowry, Mrs C. H. Morris, Sankey, Excell, McGranahan, Root, Bradbury,
# Hull, F. M. Davis, Ogden, Tenney, J. E. Gould, Hugg, J. B. Herbert, Danks.
HYMN_WRITERS = {"Q3848833", "Q6200030", "Q5216466", "Q2579340", "Q2158096", "Q20726592", "Q650573", "Q5322075",
                "Q5981828", "Q614867", "Q322931", "Q5816281", "Q5617903", "Q6023038", "Q102227166", "Q6231164",
                "Q5815842", "Q113622365", "Q4352338"}
# Piano composers: Chopin, Liszt, Debussy, Beethoven, Mozart, Haydn, Tchaikovsky.
PIANO_WRITERS = {"Q1268", "Q41309", "Q4700", "Q255", "Q254", "Q7349", "Q7315"}
WEAK_MATCH = ("given names fit", "full (expanded)")


def keep(tx: dict) -> str:
    """'' if the piece has real keyboard texture, else the reason it doesn't."""
    for k, lo in TEXTURE.items():
        if tx[k] < lo:
            return f"low {k}"
    return ""


def work(row):
    path = str(PDMX_ROOT / row["mxl"].lstrip("./"))
    try:
        s = parse_mxl(path)
    except ScoreError as e:
        return row, None, None, f"parse: {str(e).split(':')[0].split(' ')[-1]}"
    except Exception as e:  # malformed zip/xml
        return row, None, None, f"error: {type(e).__name__}"
    tx = texture(s)
    why = keep(tx)
    if why:
        return row, None, tx, why
    try:
        body, bars = VOCAB_TMP.encode(s)
    except ValueError as e:
        return row, None, tx, f"encode: {str(e).split(' ')[0]}"
    return row, (body, bars), tx, ""


def ref_grams(row):
    """8-bar melody grams of a score by a composer who is (or may be) in copyright."""
    try:
        body, _ = VOCAB_TMP.encode(parse_mxl(str(PDMX_ROOT / row["mxl"].lstrip("./"))))
    except Exception:
        return row["mxl"], []
    return row["mxl"], list(melody_grams(bars_from_tokens(body, VOCAB_TMP)))


def kind_of(r) -> str | None:
    if r["piano"] == "1" or r["keyboard"] == "1":
        return "keyboard" if r["status"] in ("safe", "trad") else None
    if r["status"] == "safe" and 2 <= int(r["parts"] or 0) <= MAX_ENSEMBLE_PARTS:
        return "ensemble"
    return None


VOCAB_TMP = Vocab([])  # composer tokens are filled in after parsing


def norm_title(t: str) -> str:
    t = unicodedata.normalize("NFKD", t).lower()
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


# Letters NFKD can't split into a base letter plus an accent.
TRANSLIT = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "đ": "d", "Đ": "D", "ß": "ss",
                          "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ı": "i", "þ": "th", "ð": "d"})


def slug(name: str) -> str:
    n = unicodedata.normalize("NFKD", name.translate(TRANSLIT))
    n = "".join(c for c in n if not unicodedata.combining(c))
    n = re.sub(r"\(.*?\)", "", n)
    return re.sub(r"[^A-Za-z0-9]+", "_", n).strip("_")


def main(selected_csv, out_dir, summary_json):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    all_rows = list(csv.DictReader(open(selected_csv)))
    rows = [r for r in all_rows if kind_of(r)]
    refs = [r for r in all_rows if r["status"] in ("no", "eu_only")]
    print(f"{len(rows)} candidate scores ({Counter(kind_of(r) for r in rows)}), "
          f"{len(refs)} copyright reference scores", file=sys.stderr)

    reasons = Counter()
    kept = []
    with Pool(16) as pool:
        for i, (row, enc, tx, why) in enumerate(pool.imap_unordered(work, rows, chunksize=16)):
            if why:
                reasons[why] += 1
            else:
                kept.append((row, enc, tx))
            if i % 4000 == 0:
                print(f"  {i}/{len(rows)} parsed, {len(kept)} kept", file=sys.stderr)
        ref = {}
        for i, (mxl, grams) in enumerate(pool.imap_unordered(ref_grams, refs, chunksize=16)):
            for h in grams:
                ref.setdefault(h, mxl)
            if i % 4000 == 0:
                print(f"  {i}/{len(refs)} reference scores read", file=sys.stderr)
    print(f"kept {len(kept)}; dropped {sum(reasons.values())}; {len(ref)} reference melody grams", file=sys.stderr)

    # Copyright melody check, then mode labels.
    titles = {r["mxl"]: (r["title"], r["composer"]) for r in all_rows}
    checked, matches = [], []
    modes = Counter()
    for r, (body, bars), tx in kept:
        hits = {ref[h] for h in melody_grams(bars_from_tokens(body, VOCAB_TMP)) if h in ref}
        weak = r["status"] == "trad" or r["detail"].startswith(WEAK_MATCH)
        if hits:
            matches.append({"piece": [r["title"], r["composer"], r["status"]], "weak": weak,
                            "matches": [list(titles[m]) for m in sorted(hits)[:3]]})
            if weak:
                reasons["melody matches a score by a composer in (or maybe in) copyright"] += 1
                continue
        body, n = label_modes(body, VOCAB_TMP)
        modes["minor" if any(t >= VOCAB_TMP.key0 + 12 and t < VOCAB_TMP.key0 + 24 for t in body) else "major"] += 1
        checked.append((r, (body, bars), tx))
    kept = checked

    # Style: keyboard vs hymn (classifier), ensemble.
    feats = {r["mxl"]: texture_features(body, VOCAB_TMP) for r, (body, _), _ in kept}
    lab = [(feats[r["mxl"]], int(r["qid"] in HYMN_WRITERS)) for r, _, _ in kept
           if kind_of(r) == "keyboard" and r["qid"] in HYMN_WRITERS | PIANO_WRITERS]
    clf = LogReg().fit([x for x, _ in lab], [y for _, y in lab])
    acc = float(np.mean((clf.prob([x for x, _ in lab]) > 0.5) == np.array([y for _, y in lab])))
    print(f"hymn classifier: {len(lab)} labelled pieces, training accuracy {acc:.3f}", file=sys.stderr)

    def style_of(r):
        if kind_of(r) == "ensemble":
            return "ensemble"
        return "hymn" if clf.prob([feats[r["mxl"]]])[0] > 0.5 else "keyboard"

    # Composer identity: Wikidata id where we have one, else the raw string.
    def ident(r):
        return r["qid"] or ("trad" if r["status"] == "trad" else r["composer"])
    names = defaultdict(Counter)
    for r, _, _ in kept:
        names[ident(r)][r["composer"].strip()] += 1
    count = Counter(ident(r) for r, _, _ in kept)
    composers = {}
    for cid, n in count.most_common():
        if cid == "trad" or n < MIN_COMPOSER_PIECES:
            continue
        label = slug(names[cid].most_common(1)[0][0])
        if label and label not in composers.values():
            composers[cid] = label
    vocab = Vocab(sorted(composers.values()))
    (out / "vocab.json").write_text(json.dumps(vocab.to_json()))

    all_tokens = []
    offset = 0
    pieces = []
    era_counts, era_tokens, comp_counts = Counter(), Counter(), Counter()
    split_counts, split_tokens = Counter(), Counter()
    style_counts, style_tokens, era_style = Counter(), Counter(), defaultdict(Counter)
    kept.sort(key=lambda k: k[0]["mxl"])
    for r, (body, bars), tx in kept:
        era = era_of(r["status"], r["died"])
        if era is None:
            reasons["no era (unknown death year)"] += 1
            continue
        h = hashlib.sha1((norm_title(r["title"]) + "|" + ident(r)).encode()).digest()
        split = "val" if h[0] / 256 < VAL_FRACTION else "train"
        pitches = [t - vocab.pitch0 + 21 for t in body if vocab.pitch0 <= t < vocab.pitch0 + 88]
        comp = composers.get(ident(r))
        style = style_of(r)
        pieces.append({
            "offset": offset, "length": len(body), "bars": bars, "era": era, "composer": comp,
            "style": style, "weight": STYLE_WEIGHT[style],
            "split": split, "lo": min(pitches), "hi": max(pitches),
            "mxl": r["mxl"], "metadata": r["metadata"], "composer_string": r["composer"],
            "status": r["status"], "qid": r["qid"], "died": r["died"], "title": r["title"],
            "texture": tx,
        })
        all_tokens.append(np.asarray(body, dtype=np.uint16))
        offset += len(body)
        era_counts[era] += 1
        era_tokens[era] += len(body)
        comp_counts[comp or "(other)"] += 1
        style_counts[style] += 1
        style_tokens[style] += len(body)
        era_style[era][style] += len(body)
        split_counts[split] += 1
        split_tokens[split] += len(body)
    np.save(out / "tokens.npy", np.concatenate(all_tokens))
    with open(out / "pieces.jsonl", "w") as f:
        for p in pieces:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    sampled = {k: style_tokens[k] * STYLE_WEIGHT[k] for k in style_tokens}
    summary = {
        "source": "PDMX (CC BY 4.0): keyboard scores by composers who died before 1931 or traditional, and "
                  f"2-{MAX_ENSEMBLE_PARTS}-part ensemble scores by composers who died before 1931 "
                  "(tools/filter_pdmx.py)",
        "texture_rule": TEXTURE,
        "style_weight": STYLE_WEIGHT,
        "hymn_classifier": {"labelled": len(lab), "training_accuracy": round(acc, 3)},
        "by_style": {k: {"pieces": style_counts[k], "tokens": style_tokens[k],
                         "share_of_training_samples": round(sampled[k] / sum(sampled.values()), 3)}
                     for k in style_counts},
        "by_era_style_tokens": {e: dict(c) for e, c in era_style.items()},
        "modes": dict(modes),
        "melody_matches": {"weak_attribution_dropped": sum(1 for m in matches if m["weak"]),
                           "well_attributed_kept": sum(1 for m in matches if not m["weak"]),
                           "dropped": [m["piece"] for m in matches if m["weak"]]},
        "candidates": len(rows),
        "pieces": len(pieces),
        "tokens": offset,
        "dropped": dict(reasons.most_common()),
        "by_era": {e: {"pieces": era_counts[e], "tokens": era_tokens[e]} for e in era_counts},
        "by_split": {s: {"pieces": split_counts[s], "tokens": split_tokens[s]} for s in split_counts},
        "composer_tokens": composers,
        "pieces_per_composer": dict(comp_counts.most_common()),
        "vocab_size": len(vocab),
    }
    Path(summary_json).write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: summary[k] for k in ("pieces", "tokens", "by_era", "by_style", "modes", "by_split",
                                              "vocab_size")}),
          file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:4])
