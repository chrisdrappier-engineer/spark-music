"""Re-render existing model pieces on other pianos, for side-by-side listening.

    .venv/bin/python -I tools/rerender_pianos.py renders [--banks upright_kw iowa_steinway]

For every renders/<dir>/ with tokens.json, decodes the tokens with the
vocabulary of the checkpoint named in meta.json, renders each bank to
mix_<bank>.wav (same performance seed as the original), and records the
takes in meta.json under render.takes. mix.wav (FluidR3) is left alone.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import torch  # noqa: E402

from spark_music import piano, sampler  # noqa: E402
from spark_music.tokens import Vocab  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("renders")
    ap.add_argument("--banks", nargs="+", default=list(sampler.BANKS))
    ap.add_argument("--only", nargs="*", default=None, help="render dir names to include")
    a = ap.parse_args()
    vocabs: dict[str, Vocab] = {}
    for d in sorted(Path(a.renders).iterdir()):
        if not (d / "tokens.json").exists() or (a.only and d.name not in a.only):
            continue
        meta = json.loads((d / "meta.json").read_text())
        ck = meta["model"]["checkpoint"]
        if ck not in vocabs:
            vocabs[ck] = Vocab.from_json(torch.load(ROOT / ck, map_location="cpu", weights_only=False)["vocab"])
        piece = vocabs[ck].decode(json.loads((d / "tokens.json").read_text()))
        seed = meta["sampling"].get("seed", 0)
        era = meta["conditioning"]["era"]
        takes = meta["render"].get("takes") or [{"bank": "fluid", "file": "mix.wav",
                                                 "label": "FluidR3 GM piano (MIT)"}]
        for bank in a.banks:
            t0 = time.time()
            mix, _ = piano.render(piece, seed=seed, bank=bank, era=era)
            name = f"mix_{bank}.wav"
            piano.write_wav(d / name, mix)
            takes = [t for t in takes if t["bank"] != bank] + [{
                "bank": bank, "file": name, "label": sampler.BANKS[bank],
                "credit": sampler.bank(bank, piano.SR).credit,
                "pedal": piano.ERA_PEDAL.get(era, 0.6)}]
            print(f"{d.name}: {bank} {len(mix) / piano.SR:.1f}s in {time.time() - t0:.1f}s", flush=True)
        meta["render"]["takes"] = takes
        (d / "meta.json").write_text(json.dumps(meta, indent=2))


if __name__ == "__main__":
    main()
