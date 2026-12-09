"""Write, check and render a set of model pieces into renders/.

Usage (from the repo root):
    python3 -I tools/generate_pieces.py data/raw/models/run1/best.pt data/raw/dataset renders \
        --plan baroque:Johann_Sebastian_Bach:90 romantic:Frederic_Chopin:100 folk::70 ... \
        [--candidates 3] [--temperature 0.95] [--top-p 0.95] [--report overnight/pieces.json]

For every plan entry (era:composer:seconds[:major|minor]; empty composer =
COMP_other) the model writes N candidates (3N when a mode is asked for; then a
candidate in that mode is preferred). Each candidate is checked for memorisation against
every training and validation piece (any shared transposition-invariant 8-bar
n-gram of whole bars or of the top melodic line rejects it; 4-bar overlaps
are counted and reported) and scored by how
close its statistics sit to the training set's. The closest clean candidate is
rendered to renders/<stamp>-<nn>-<era>[-composer]/ with mix.wav, piece.mid,
meta.json and sections.json.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spark_music import piano, sampler  # noqa: E402
from spark_music.analysis import bar_grams, bars_from_tokens, distance, melody_grams, mode_of, stats  # noqa: E402
from spark_music.generate import generate, load  # noqa: E402

REF_KEYS = ["notes_per_bar", "pc_entropy", "scale_consistency", "repetition", "empty_bars", "chord_share"]
KEY_NAMES = ["C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]


def training_index(data: Path, v):
    tokens = np.load(data / "tokens.npy")
    pieces = [json.loads(line) for line in open(data / "pieces.jsonl")]
    g8, g4, gm = {}, {}, {}
    ref = {k: [] for k in REF_KEYS}
    rng = np.random.default_rng(0)
    sample = set(rng.choice(len(pieces), min(800, len(pieces)), replace=False).tolist())
    for i, p in enumerate(pieces):
        bars = bars_from_tokens(tokens[p["offset"]: p["offset"] + p["length"]], v)
        for h in bar_grams(bars, 8):
            g8.setdefault(h, i)
        for h in bar_grams(bars, 4):
            g4.setdefault(h, i)
        for h in melody_grams(bars):
            gm.setdefault(h, i)
        if i in sample:
            s = stats(bars)
            for k in REF_KEYS:
                ref[k].append(s[k])
    ref_stats = {k: (float(np.mean(x)), float(np.std(x))) for k, x in ref.items()}
    return pieces, g8, g4, gm, ref_stats


def key_label(key: int, mode: str) -> str:
    major_tonic = key % 12 if key < 12 else (key - 9) % 12
    tonic = major_tonic if mode == "major" else (major_tonic + 9) % 12
    return f"{KEY_NAMES[tonic]} {mode}"


def first_state(body, v):
    ts, key, tempo = "4/4", 0, 100.0
    for t in body[:12]:
        s = v.itos[t]
        if s.startswith("TS_"):
            ts = s[3:]
        elif s.startswith("KEY_"):
            key = int(s[4:])
        elif s.startswith("TEMPO_"):
            tempo = float(s[6:])
    return ts, key, tempo


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ckpt")
    ap.add_argument("data")
    ap.add_argument("out")
    ap.add_argument("--plan", nargs="+", required=True)
    ap.add_argument("--candidates", type=int, default=3)
    ap.add_argument("--temperature", type=float, default=0.95)
    ap.add_argument("--top-p", type=float, default=0.95)
    ap.add_argument("--seed", type=int, default=100)
    ap.add_argument("--report", default=None)
    ap.add_argument("--model-name", default="piano-v1")
    ap.add_argument("--min-fraction", type=float, default=0.6, help="no EOS before this share of the target")
    ap.add_argument("--start", type=int, default=1, help="number of the first piece")
    ap.add_argument("--seeds", type=int, nargs="*", default=None,
                    help="one seed per plan entry: write exactly that draft (no candidate search)")
    ap.add_argument("--no-loop-guard", action="store_true", help="sample without the bar-repetition guard")
    ap.add_argument("--note", default="", help="shown on each piece in the player")
    ap.add_argument("--lineup", default="piano",
                    help="instruments for models with instrument tokens, comma-separated (e.g. violin,viola,cello); "
                         "a plan entry may override it with a 5th field: era:composer:seconds:mode:lineup")
    ap.add_argument("--style", default="keyboard", help="STYLE tag for models that have one: keyboard, hymn, ensemble")
    ap.add_argument("--banks", nargs="*", default=["upright_kw"],
                    help="sample pianos to render besides the FluidR3 mix.wav (default: the Kawai upright)")
    a = ap.parse_args()

    model, v, ck = load(a.ckpt)
    print(f"loaded {a.ckpt}: step {ck['step']}, val loss {ck['val_loss']:.4f}", flush=True)
    pieces, g8, g4, gm, ref = training_index(Path(a.data), v)
    print(f"indexed {len(pieces)} training pieces: {len(g8)} 8-bar and {len(g4)} 4-bar grams", flush=True)
    print("training stats (mean, std):", json.dumps({k: [round(m, 3), round(s, 3)] for k, (m, s) in ref.items()}))

    out_root = Path(a.out)
    stamp = time.strftime("%Y%m%d-%H%M")
    report = []
    for n, entry in enumerate(a.plan, a.start):
        era, comp, secs, *rest = entry.split(":")
        want_mode = rest[0] if rest and rest[0] else None
        lineup = (rest[1] if len(rest) > 1 and rest[1] else a.lineup).split(",")
        style = rest[2] if len(rest) > 2 and rest[2] else a.style
        comp = comp or None
        if comp and comp not in v.composers:
            print(f"!! {comp} has no composer token; using COMP_other", flush=True)
            comp = None
        cands = []
        if a.seeds:
            seeds = [a.seeds[n - a.start]]
        else:
            seeds = [a.seed + 100 * n + c for c in range(a.candidates * (3 if want_mode else 1))]
        for c, seed in enumerate(seeds):
            t0 = time.time()
            guard_info: dict = {}
            body = generate(model, v, era, comp, seconds=float(secs), temperature=a.temperature,
                            top_p=a.top_p, seed=seed, min_fraction=a.min_fraction,
                            loop_guard=not a.no_loop_guard, info=guard_info, style=style,
                            lineup=lineup if v.instruments else None)
            bars = bars_from_tokens(body, v)
            s = stats(bars)
            mine8, mine4 = bar_grams(bars, 8), bar_grams(bars, 4)
            hit8 = sorted({g8[h] for h in mine8 if h in g8} | {gm[h] for h in melody_grams(bars) if h in gm})
            hit4 = [h for h in mine4 if h in g4]
            rec = {"seed": seed, "tokens": len(body), "stats": s, "loop_guard": guard_info,
                   "mode": mode_of(bars, first_state(body, v)[1]) if bars else None, "wall_s": round(time.time() - t0, 1),
                   "memorised_8bar_pieces": [pieces[i]["mxl"] for i in hit8],
                   "shared_4bar_grams": len(hit4), "grams_4bar": len(mine4),
                   "distance": round(distance(s, ref), 3) if s.get("notes") else 99.0}
            print(f"[{n}] {era}/{comp} cand {c}: {s.get('bars')} bars, {s.get('notes')} notes, "
                  f"dist {rec['distance']}, 8-bar hits {len(hit8)}, 4-bar shared {len(hit4)}/{len(mine4)}, "
                  f"{rec['wall_s']}s", flush=True)
            cands.append((rec, body))
        clean = [x for x in cands if not x[0]["memorised_8bar_pieces"] and x[0]["stats"].get("notes", 0) > 50]
        entry_rep = {"entry": entry, "era": era, "composer": comp, "candidates": [x[0] for x in cands]}
        if not clean:
            print(f"[{n}] no clean candidate; skipping", flush=True)
            entry_rep["published"] = None
            report.append(entry_rep)
            continue
        if want_mode and any(x[0]["mode"] == want_mode for x in clean):
            clean = [x for x in clean if x[0]["mode"] == want_mode]
        elif want_mode:
            print(f"[{n}] no clean {want_mode} candidate; using the closest of any mode", flush=True)
        rec, body = min(clean, key=lambda x: x[0]["distance"])
        piece = v.decode(body)
        mix, played = piano.render(piece, seed=rec["seed"])
        seconds = len(mix) / piano.SR
        ts, key, tempo = first_state(body, v)
        key_name = key_label(key, mode_of(bars_from_tokens(body, v), key))
        comp_words = comp.replace("_", " ") if comp else None
        title = f"No. {n} · {key_name}, {ts}"
        name = f"{stamp}-{n:02d}-{era}" + (f"-{comp.split('_')[-1].lower()}" if comp else "")
        d = out_root / name
        d.mkdir(parents=True, exist_ok=True)
        piano.write_wav(d / "mix.wav", mix)
        piano.write_midi(d / "piece.mid", piece, played)
        (d / "tokens.json").write_text(json.dumps(body))
        perf = piano.Performance(piece, seed=rec["seed"])
        sections = []
        nb = len(piece["bars"])
        for i in range(0, nb, 8):
            j = min(nb, i + 8)
            b0 = piece["bars"][i]["beat"]
            b1 = piece["bars"][j - 1]["beat"] + piece["bars"][j - 1]["len"]
            sections.append({"from": i + 1, "to": j, "start_sec": round(perf(b0), 2), "end_sec": round(perf(b1), 2)})
        (d / "sections.json").write_text(json.dumps(sections, indent=1) + "\n")
        meta = {
            "made_by": "model",
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "order": n,
            "title": title,
            "seconds": round(seconds, 2),
            "bars": nb,
            "summary": f"{key_name} · {ts} · written tempo ♩={tempo:.0f} · {len(piece['notes'])} notes · "
                       f"best-fit scale {rec['stats']['best_key']} ({rec['stats']['scale_consistency']:.0%} of notes)",
            "conditioning": {"era": era, "composer": comp, "composer_label": comp_words,
                             "style": style if v.styles else None,
                             "lineup": lineup if v.instruments else None},
            "model": {"name": a.model_name, "checkpoint": str(a.ckpt), "step": ck["step"],
                      "val_loss": round(ck["val_loss"], 4), "params_m": round(model.n_params() / 1e6, 1)},
            "sampling": {"temperature": a.temperature, "top_p": a.top_p, "seed": rec["seed"],
                         "min_fraction": a.min_fraction,
                         "target_seconds": float(secs), "candidates": len(seeds),
                         "loop_guard": None if a.no_loop_guard else rec["loop_guard"],
                         "picked_by": ("fixed seed" if a.seeds else
                                       "closest to training-set stats among candidates without 8-bar matches"
                                       + (f", preferring {want_mode} mode" if want_mode else ""))},
            "note": a.note,
            "stats": rec["stats"],
            "memorisation": {"shared_8bar_grams": 0, "shared_8bar_melody_grams": 0, "shared_4bar_grams": rec["shared_4bar_grams"],
                             "grams_4bar": rec["grams_4bar"]},
            "render": {"voice": "FluidR3_GM piano (program 0)", "reverb": 0.35,
                       "performance": "phrase-end rubato every 4 bars, final ritardando, dynamics -> velocity, "
                                      "legato bass pedal"},
            "training_data": "PDMX (CC BY 4.0) piano scores by composers who died before 1931 + traditional tunes",
        }
        takes = [{"bank": "fluid", "file": "mix.wav", "label": "FluidR3 GM piano (MIT)"}]
        for bank in a.banks:
            bmix, _ = piano.render(piece, seed=rec["seed"], bank=bank, era=era)
            piano.write_wav(d / f"mix_{bank}.wav", bmix)
            takes.append({"bank": bank, "file": f"mix_{bank}.wav", "label": sampler.BANKS[bank],
                          "credit": sampler.bank(bank, piano.SR).credit, "pedal": piano.ERA_PEDAL.get(era, 0.6)})
        meta["render"]["takes"] = takes
        (d / "meta.json").write_text(json.dumps(meta, indent=1, ensure_ascii=False) + "\n")
        print(f"[{n}] -> {d} ({seconds:.0f}s)", flush=True)
        entry_rep["published"] = {"dir": str(d), "seed": rec["seed"], "title": title, "seconds": round(seconds, 1)}
        report.append(entry_rep)
    if a.report:
        Path(a.report).write_text(json.dumps({"training_stats": ref, "pieces": report}, indent=1) + "\n")


if __name__ == "__main__":
    main()
