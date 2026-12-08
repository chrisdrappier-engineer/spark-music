"""Find keys that play silence or NaN for each SoundFont preset we use.

Usage (from the repo root):
    .venv/bin/python -I tools/scan_soundfont.py

Some presets in FluidR3_GM have broken zones under Csound's sfplaym (NaN or
silence on particular keys). The synth plays such notes from the nearest
working key's sample, at the right pitch. Rerun this after changing the bank
or the voice list; it rewrites spark_music/soundfont_keys.json.
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spark_music.samples import DRUM_KEYS, DRUM_KITS, SAMPLED, SOUNDFONT  # noqa: E402
from spark_music.synth import SR, run_csound  # noqa: E402

KEYS = range(21, 109)
NOTE, GAP = 0.25, 0.05
OUT = Path(__file__).resolve().parent.parent / "spark_music" / "soundfont_keys.json"


def main():
    presets = sorted({(v.bank, v.program) for vs in SAMPLED.values() for v in vs.values()})
    presets += [(128, p) for p in DRUM_KITS.values()]
    orc = ["sr = 44100", "ksmps = 16", "nchnls = 1", "0dbfs = 1",
           f'giSF sfload "{SOUNDFONT}"']
    orc += [f"i{i} sfpreset {p}, {b}, giSF, {i}" for i, (b, p) in enumerate(presets)]
    orc.append("instr 1\n  a1 sfplaym 100, p5, 1/32768, p6, p4, p7\n  out a1\nendin")
    score, index, t = [], [], 0.0
    for i, (b, p) in enumerate(presets):
        keys = DRUM_KEYS.values() if b == 128 else KEYS
        for k in keys:
            hz = 440 * 2 ** ((k - 69) / 12)
            flag = 0 if b == 128 else 1
            score.append(f"i1 {t:.3f} {NOTE} {i} {k} {1 if flag == 0 else hz:.4f} {flag}")
            index.append((b, p, k, t))
            t += NOTE + GAP
    audio = run_csound("\n".join(orc), "\n".join(score))
    audio = audio[:, 0] if audio.ndim > 1 else audio
    bad: dict[str, list[int]] = {}
    for b, p, k, t0 in index:
        seg = audio[int(t0 * SR): int((t0 + NOTE) * SR)]
        if np.isnan(seg).any() or np.sqrt(np.mean(seg ** 2)) < 1e-5:
            bad.setdefault(f"{b}:{p}", []).append(k)
    out = {"soundfont": SOUNDFONT.name, "keys_scanned": [KEYS.start, KEYS.stop - 1], "bad_keys": bad}
    OUT.write_text(json.dumps(out, indent=1) + "\n")
    for key, ks in sorted(bad.items()):
        print(key, len(ks), "bad:", ks if len(ks) < 20 else f"{ks[:5]}…{ks[-3:]}")


if __name__ == "__main__":
    main()
