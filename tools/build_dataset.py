"""Build the piano training set from the filtered PDMX selection.

Usage (from the repo root, after tools/filter_pdmx.py):
    python3 -I tools/build_dataset.py data/raw/pdmx/selected.csv data/raw/dataset data/dataset_summary.json

Keeps keyboard scores (PDMX `tracks`: piano only, or at most two keyboard parts:
piano, harpsichord, clavinet, organ) whose composer status is
`safe` (died before 1931) or `trad`, parses each MusicXML file
(spark_music.score), drops broken files and pieces without real keyboard
texture (two hands both playing, several notes per bar, some chords), and
tokenises the rest (spark_music.tokens).

Writes to the output dir (gitignored, under data/raw/):
    tokens.npy      all piece bodies concatenated (uint16)
    pieces.jsonl    one line per piece: offsets, bar starts, era, composer,
                    split, pitch range, provenance (PDMX path + metadata id,
                    composer string, status, Wikidata id)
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
from spark_music.score import ScoreError, parse_mxl, texture  # noqa: E402
from spark_music.tokens import Vocab, era_of  # noqa: E402

PDMX_ROOT = Path("data/raw/pdmx/extracted")
MIN_COMPOSER_PIECES = 15
VAL_FRACTION = 0.03
TEXTURE = {"bars": 8, "notes": 80, "staves": 2, "both_hands": 0.5, "notes_per_bar": 4.0, "poly": 0.15}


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


VOCAB_TMP = Vocab([])  # composer tokens are filled in after parsing


def norm_title(t: str) -> str:
    t = unicodedata.normalize("NFKD", t).lower()
    t = re.sub(r"\(.*?\)|\[.*?\]", " ", t)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def slug(name: str) -> str:
    n = unicodedata.normalize("NFKD", name)
    n = "".join(c for c in n if not unicodedata.combining(c))
    n = re.sub(r"\(.*?\)", "", n)
    return re.sub(r"[^A-Za-z0-9]+", "_", n).strip("_")


def main(selected_csv, out_dir, summary_json):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    rows = [r for r in csv.DictReader(open(selected_csv))
            if (r["piano"] == "1" or r["keyboard"] == "1") and r["status"] in ("safe", "trad")]
    print(f"{len(rows)} keyboard scores from safe+trad composers", file=sys.stderr)

    reasons = Counter()
    kept = []
    with Pool(16) as pool:
        for i, (row, enc, tx, why) in enumerate(pool.imap_unordered(work, rows, chunksize=16)):
            if why:
                reasons[why] += 1
            else:
                kept.append((row, enc, tx))
            if i % 2000 == 0:
                print(f"  {i}/{len(rows)} parsed, {len(kept)} kept", file=sys.stderr)
    print(f"kept {len(kept)}; dropped {sum(reasons.values())}", file=sys.stderr)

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
        pieces.append({
            "offset": offset, "length": len(body), "bars": bars, "era": era, "composer": comp,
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
        split_counts[split] += 1
        split_tokens[split] += len(body)
    np.save(out / "tokens.npy", np.concatenate(all_tokens))
    with open(out / "pieces.jsonl", "w") as f:
        for p in pieces:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    summary = {
        "source": "PDMX (CC BY 4.0), piano-only scores, composer status safe or trad (tools/filter_pdmx.py)",
        "texture_rule": TEXTURE,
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
    print(json.dumps({k: summary[k] for k in ("pieces", "tokens", "by_era", "by_split", "vocab_size")}),
          file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:4])
