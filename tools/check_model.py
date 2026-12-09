"""Listen-free comparison of checkpoints: write a fixed set of drafts with each
and measure them against the training set.

Usage (from the repo root):
    python3 -I tools/check_model.py data/raw/dataset_v3 out.json ckpt1.pt [ckpt2.pt ...] [--seconds 60]

For every checkpoint and every prompt in PROMPTS, two drafts (seeds 1, 2) are
written with the loop guard on. Reported per draft and averaged per model:

  repetition         share of bars that exactly repeat an earlier bar
  scale_consistency  share of notes in the best-fitting major/minor scale
  distance           z-distance of the draft's statistics from the training
                     pieces with the same lineup (lower = more typical)
  memorised_8bar     training pieces sharing an 8-bar passage (whole texture
                     or top line, transposition-invariant): should be 0
  shared_4bar        share of the draft's 4-bar grams found in training
  rejected_bars      bars the loop guard had to rewrite (the model's urge to loop)
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from generate_pieces import training_index  # noqa: E402
from spark_music.analysis import bar_grams, bars_from_tokens, distance, melody_grams, stats  # noqa: E402
from spark_music.generate import generate, load  # noqa: E402
from spark_music.tokens import sort_lineup  # noqa: E402

PROMPTS = [
    ("baroque", "Johann_Sebastian_Bach", "keyboard", ["piano"]),
    ("classical", "Wolfgang_Amadeus_Mozart", "keyboard", ["piano"]),
    ("romantic", "Frederic_Chopin", "keyboard", ["piano"]),
    ("modern", None, "keyboard", ["piano"]),
    ("classical", "Joseph_Haydn", "ensemble", ["violin", "viola", "cello"]),
    ("romantic", "Franz_Schubert", "ensemble", ["piano", "voice"]),
    ("romantic", "Ludwig_van_Beethoven", "ensemble",
     ["violin", "viola", "cello", "contrabass", "flute", "oboe", "clarinet", "bassoon", "horn", "trumpet", "timpani"]),
]


def main():
    args = sys.argv[1:]
    seconds = 60.0
    if "--seconds" in args:
        i = args.index("--seconds")
        seconds = float(args[i + 1])
        del args[i: i + 2]
    data, out, ckpts = Path(args[0]), Path(args[1]), args[2:]
    report = {}
    index = None
    for ck in ckpts:
        model, v, meta = load(ck)
        if index is None:
            lineups = {"+".join(sort_lineup(p[3])) for p in PROMPTS}
            pieces, g8, g4, gm, refs = training_index(data, v, lineups)
            index = True
        rows = []
        for era, comp, style, lineup in PROMPTS:
            comp = comp if comp in v.composers else None
            ref = refs.get("+".join(sort_lineup(lineup)), refs[None])
            for seed in (1, 2):
                t0 = time.time()
                info = {}
                body = generate(model, v, era, comp, seconds=seconds, seed=seed, style=style,
                                lineup=lineup if v.instruments else None, info=info)
                bars = bars_from_tokens(body, v)
                s = stats(bars)
                hit8 = {g8[h] for h in bar_grams(bars, 8) if h in g8} | {gm[h] for h in melody_grams(bars) if h in gm}
                mine4 = bar_grams(bars, 4)
                rows.append({"prompt": f"{era}/{comp}/{'+'.join(lineup)}", "seed": seed, "bars": s.get("bars"),
                             "repetition": s.get("repetition"), "scale_consistency": s.get("scale_consistency"),
                             "distance": round(distance(s, ref), 3) if s.get("notes") else None,
                             "memorised_8bar": len(hit8),
                             "shared_4bar": round(sum(1 for h in mine4 if h in g4) / max(1, len(mine4)), 3),
                             "rejected_bars": info.get("rejected_bars"), "seconds": round(time.time() - t0, 1)})
                print(ck, rows[-1], flush=True)

        def mean(k, solo=None):
            xs = [r[k] for r in rows if r[k] is not None and (solo is None or ("/piano" == r["prompt"][-6:]) == solo)]
            return round(float(np.mean(xs)), 3) if xs else None
        report[ck] = {"step": meta["step"], "val_loss": round(meta["val_loss"], 4),
                      "params_m": round(model.n_params() / 1e6, 1),
                      "mean": {k: mean(k) for k in ("repetition", "scale_consistency", "distance", "memorised_8bar",
                                                    "shared_4bar", "rejected_bars")},
                      "mean_solo_piano": {k: mean(k, True) for k in ("repetition", "scale_consistency", "distance")},
                      "mean_ensemble": {k: mean(k, False) for k in ("repetition", "scale_consistency", "distance")},
                      "drafts": rows}
        del model
    out.write_text(json.dumps(report, indent=1) + "\n")
    for ck, r in report.items():
        print(ck, r["step"], r["val_loss"], r["mean"], flush=True)


if __name__ == "__main__":
    main()
