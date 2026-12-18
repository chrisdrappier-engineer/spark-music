"""Build dataset v4: dataset v3.1 exactly as it is, plus the pieces read from IMSLP scans.

Usage (from the repo root), after tools/omr_to_pieces.py:
    .venv/bin/python -I tools/build_dataset_v4.py data/raw/dataset_v4_early data/dataset_v4_early_summary.json

v3.1's tokens, vocabulary, splits and weights are copied, not rebuilt, so a model
trained on v4 can be compared with v3_1-50m: same token ids, same validation pieces.
Every OMR piece goes to the training split, after these checks:

  - the composer verifiably died before 1931, the README's rule for every source. The
    provenance rules alone (edition published before 1931, or openly licensed) are
    wider; --any-composer builds with everything they accept;
  - the same texture and ensemble rules as every other source (build_dataset_v3.work),
    with up to 20% overfull bars allowed: homr's pages were already checked one by one;
  - validation stays unseen: if any piece of a file shares an 8-bar melody with a
    validation piece, or two 4-bar ones, the whole file is left out. The 4-bar test is
    there because one misread note hides an 8-bar match;
  - duplicates: a piece with a quarter of its 8-bar melodies already kept is dropped
    (half for the clean sources; misread notes hide part of the overlap).

Era is the composer's death year when Wikidata settles who it is, as for the other
sources, otherwise IMSLP's "Comp. Period". Composers keep v3.1's COMP_ tokens; anyone
else is COMP_other.
"""
import json
import re
import shutil
import sys
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import build_dataset_v3 as v3  # noqa: E402
from filter_pdmx import Composers, classify  # noqa: E402
from spark_music.analysis import bars_from_tokens, label_modes, melody_grams  # noqa: E402
from spark_music.tokens import Vocab, era_of  # noqa: E402

BASE = ROOT / "data/raw/dataset_v3_1"
PIECES = ROOT / "data/raw/omr/pieces/pieces.jsonl"
SOURCE = "omr-imslp"
SOURCE_WEIGHT = 1.0
DUP_SHARE = 0.25
PERIOD_ERA = {"Medieval": "renaissance", "Renaissance": "renaissance", "Baroque": "baroque", "Classical": "classical",
              "Romantic": "romantic", "Early 20th century": "modern", "Early": "modern", "Modern": "modern"}
LICENCE = {None: "Public domain in the US (scan), our transcription", "cc0": "CC0", "cc-by": "CC BY"}


def use_vocab(vocab_json: dict) -> None:
    """build_dataset_v3's encoder with the base vocabulary (pool initialiser)."""
    v3.VOCAB_TMP = Vocab.from_json(vocab_json)


def grams_of(body) -> tuple[list[int], list[int]]:
    bars = bars_from_tokens(body, v3.VOCAB_TMP)
    return list(melody_grams(bars, 8)), list(melody_grams(bars, 4))


def encode(c: dict):
    c, e, why = v3.work(c)
    if e:
        e["g8"], e["g4"] = grams_of(e["body"])
        e["body"], _ = label_modes(e["body"], v3.VOCAB_TMP)
    return c, e, why


def leaks(g8, g4, val8: set, val4: set) -> bool:
    return any(h in val8 for h in g8) or sum(h in val4 for h in g4) >= 2


def natural_name(name: str) -> str:
    """"Kleffel, Arno" -> "Arno Kleffel"."""
    last, _, first = re.sub(r"\(.*?\)", "", name).partition(",")
    return f"{first.strip()} {last.strip()}".strip()


def main(out_dir, summary_json, *flags):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    vocab_json = json.loads((BASE / "vocab.json").read_text())
    use_vocab(vocab_json)
    vocab = v3.VOCAB_TMP
    base = [json.loads(x) for x in open(BASE / "pieces.jsonl")]
    base_tokens = np.load(BASE / "tokens.npy")
    qid_composer = {p["qid"]: p["composer"] for p in base if p["qid"] and p["composer"]}
    comps = Composers(json.load(open(v3.WIKIDATA)))
    who = {}
    why = Counter()
    cands = []
    for r in map(json.loads, open(PIECES)):
        if r["composer"] not in who:
            who[r["composer"]] = classify(natural_name(r["composer"]), comps)
        status, detail, qid, died = who[r["composer"]]
        if status != "safe" and "--any-composer" not in flags:
            why["composer not verifiably dead before 1931"] += 1
            continue
        era = (era_of("safe", died) if qid else None) or PERIOD_ERA.get(r["period"])
        if era is None:
            why["no era"] += 1
            continue
        cands.append({**r, "path": str(ROOT / r["path"]), "fmt": "mxl", "max_irregular": 0.2, "era": era,
                      "qid": qid, "died": died, "status": status, "detail": detail})
    workers = next((int(f.split("=")[1]) for f in flags if f.startswith("--workers=")), 8)
    with Pool(workers, initializer=use_vocab, initargs=(vocab_json,)) as pool:
        base_grams = pool.map(grams_of, [base_tokens[p["offset"]: p["offset"] + p["length"]] for p in base],
                              chunksize=32)
        print(f"{len(base)} base pieces, {len(cands)} OMR pieces", file=sys.stderr, flush=True)
        kept = []
        for c, e, w in pool.imap_unordered(encode, cands, chunksize=16):
            if w:
                why[w] += 1
            else:
                kept.append((c, e))

    val8 = {h for p, g in zip(base, base_grams) if p["split"] == "val" for h in g[0]}
    val4 = {h for p, g in zip(base, base_grams) if p["split"] == "val" for h in g[1]}
    leaky = {c["omr_id"] for c, e in kept if leaks(e["g8"], e["g4"], val8, val4)}
    before = len(kept)
    kept = [(c, e) for c, e in kept if c["omr_id"] not in leaky]
    why["shares a melody with validation (whole file)"] = before - len(kept)

    seen = {h for g in base_grams for h in g[0]}
    kept.sort(key=lambda k: (-len(k[1]["body"]), k[0]["path"]))
    pieces, bodies, offset = [], [], len(base_tokens)
    count = defaultdict(Counter)
    for c, e in kept:
        g = e["g8"]
        if g and sum(h in seen for h in g) / len(g) >= DUP_SHARE:
            why["duplicate of a kept piece"] += 1
            continue
        seen.update(g)
        body = e["body"]
        style = "keyboard" if e["group"] == "keyboard" else "ensemble"
        choir = set(e["lineup"]) <= v3.VOICES
        pitches = [t - vocab.pitch0 + 21 for t in body if vocab.pitch0 <= t < vocab.pitch0 + 88]
        credit = "IMSLP scan via archive.org, read with homr"
        if c["licensor"]:
            credit += f"; {LICENCE[c['licence']]}, {c['licensor']}"
        pieces.append({
            "offset": offset, "length": len(body), "bars": e["bars"], "era": c["era"],
            "composer": qid_composer.get(c["qid"]), "style": style, "lineup": e["lineup"],
            "weight": round(v3.STYLE_WEIGHT[style] * SOURCE_WEIGHT * (v3.CHOIR_WEIGHT if choir else 1.0), 3),
            "split": "train", "lo": min(pitches), "hi": max(pitches), "source": SOURCE,
            "licence": LICENCE[c["licence"]], "credit": credit, "path": c["path"], "title": c["title"],
            "composer_string": c["composer"], "status": c["status"], "qid": c["qid"], "died": c["died"],
            "detail": c["detail"], "parts": e["parts"], "texture": e["tx"], "omr_id": c["omr_id"],
            "omr_pages": c["pages"], "imslp": c["imslp"], "ia_item": c["ia_item"], "route": c["route"]})
        bodies.append(np.asarray(body, dtype=np.uint16))
        offset += len(body)
        for key, val in (("era", c["era"]), ("family", v3.family(e["lineup"])), ("lineup", "+".join(e["lineup"])),
                         ("composer", pieces[-1]["composer"] or "(other)"), ("licence", pieces[-1]["licence"])):
            count[key + "_pieces"][val] += 1
            count[key + "_tokens"][val] += len(body)

    np.save(out / "tokens.npy", np.concatenate([base_tokens, *bodies]))
    shutil.copyfile(BASE / "vocab.json", out / "vocab.json")
    with open(out / "pieces.jsonl", "w") as f:
        for p in base + pieces:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")

    def table(key, top=None):
        return {k: {"pieces": count[key + "_pieces"][k], "tokens": n}
                for k, n in count[key + "_tokens"].most_common(top)}

    def npb(ps):
        return round(sum(p["texture"]["notes"] for p in ps) / max(1, sum(p["texture"]["bars"] for p in ps)), 2)
    sampled = Counter()
    for p in base + pieces:
        if p["split"] == "train":
            sampled["omr" if p["source"] == SOURCE else "base"] += p["length"] * p["weight"]
    summary = {
        "base": {"dataset": BASE.name, "pieces": len(base), "tokens": len(base_tokens), "notes_per_bar": npb(base)},
        "omr": {"pieces": len(pieces), "files": len({p["omr_id"] for p in pieces}), "tokens": offset - len(base_tokens),
                "notes_per_bar": npb(pieces)},
        "pieces": len(base) + len(pieces), "tokens": offset,
        "omr_share_of_training_samples": round(sampled["omr"] / sum(sampled.values()), 3),
        "omr_by_era": table("era"), "omr_by_family": table("family"), "omr_by_licence": table("licence"),
        "omr_top_lineups": table("lineup", 25), "omr_by_composer_token": table("composer", 30),
        "omr_dropped": dict(why.most_common()), "omr_files_sharing_melody_with_validation": len(leaky),
        "rules": {"source_weight": SOURCE_WEIGHT, "duplicate_share": DUP_SHARE, "max_overfull": 0.2,
                  "composers": "any accepted" if "--any-composer" in flags else "died before 1931"},
        "vocab_size": len(vocab),
    }
    Path(summary_json).write_text(json.dumps(summary, indent=1, ensure_ascii=False) + "\n")
    print(json.dumps({k: summary[k] for k in ("base", "omr", "tokens", "omr_share_of_training_samples", "omr_by_family",
                                              "omr_dropped")}, indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:])
