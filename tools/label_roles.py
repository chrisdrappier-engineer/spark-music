#!/usr/bin/env python3
"""Label every bar of a tokenised dataset with its role (spark_music.labels).

    python3 -I tools/label_roles.py data/raw/dataset_v3_1 data/role_labels_v3_1_summary.json

Writes <dataset>/roles.jsonl (one line per piece, in pieces.jsonl order:
{"roles": [...], "cadences": [[bar, type, key, closure], ...]}) and a summary:
role shares, phrase lengths, how often a piece ends on a full close, and on
which bars of a phrase cadences fall, per source. See docs/role-labels.md.
"""

import json
import sys
from collections import Counter, defaultdict
from multiprocessing import Pool
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spark_music.labels import bars_from_tokens, label_piece  # noqa: E402

ITOS: list[str] = []
TOKS = None


def init(data: str):
    global ITOS, TOKS
    ITOS = json.loads((Path(data) / "vocab.json").read_text())["itos"]
    TOKS = np.load(Path(data) / "tokens.npy", mmap_mode="r")


def work(row: dict) -> dict:
    toks = TOKS[row["offset"]: row["offset"] + row["length"]]
    bars = bars_from_tokens(ITOS, toks, row["bars"])
    roles, ev = label_piece(bars)
    cads = [[k, e["cadence"]["type"], e["cadence"]["key"], e["cadence"]["closure"]]
            for k, e in enumerate(ev) if e["cadence"] and roles[k] == e["cadence"]["type"]]
    last = max((k for k, b in enumerate(bars) if b.notes), default=0)
    phr = Counter(e["phrase"] for e in ev)
    return {"roles": roles, "cadences": cads,
            "_ends_closed": any(r == "full_cadence" for r in roles[max(0, last - 6): last + 1]),
            "_phrase_lens": list(phr.values()),
            "_pos_in_phrase": [k - min(kk for kk in range(len(ev)) if ev[kk]["phrase"] == ev[k]["phrase"])
                               for k, _, _, _ in cads] if cads else []}


def main(data: str, summary_path: str):
    rows = [json.loads(l) for l in open(Path(data) / "pieces.jsonl")]
    with Pool(8, initializer=init, initargs=(data,)) as pool:
        res = pool.map(work, rows, chunksize=16)
    with open(Path(data) / "roles.jsonl", "w") as f:
        for r in res:
            f.write(json.dumps({"roles": r["roles"], "cadences": r["cadences"]}) + "\n")
    by = defaultdict(lambda: {"pieces": 0, "bars": 0, "ends_closed": 0, "roles": Counter(),
                              "phrase_lens": Counter(), "cadence_bar_in_phrase": Counter()})
    for row, r in zip(rows, res):
        for name in (row["source"], "all"):
            s = by[name]
            s["pieces"] += 1
            s["bars"] += len(r["roles"])
            s["ends_closed"] += r["_ends_closed"]
            s["roles"].update(r["roles"])
            s["phrase_lens"].update(min(n, 9) for n in r["_phrase_lens"])
            s["cadence_bar_in_phrase"].update(min(p + 1, 9) for p in r["_pos_in_phrase"])
    out = {}
    for name, s in sorted(by.items(), key=lambda kv: -kv[1]["bars"]):
        out[name] = {"pieces": s["pieces"], "bars": s["bars"],
                     "ends_on_full_close": round(s["ends_closed"] / s["pieces"], 3),
                     "role_share": {k: round(v / s["bars"], 3) for k, v in s["roles"].most_common()},
                     "phrase_length (9 = 9+)": dict(sorted(s["phrase_lens"].items())),
                     "cadence_bar_of_phrase (9 = 9+)": dict(sorted(s["cadence_bar_in_phrase"].items()))}
    Path(summary_path).write_text(json.dumps(out, indent=1) + "\n")
    print(json.dumps(out["all"], indent=1))


if __name__ == "__main__":
    main(*sys.argv[1:3])
