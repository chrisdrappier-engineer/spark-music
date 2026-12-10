"""spark-music command line.

  python -m spark_music render settings.json [-o DIR]
  python -m spark_music stage 2 [--seed 7] [--set key=E form=blues] [-o DIR]
  python -m spark_music describe "dusty late-night blues, a bit out of tune" [-o DIR]
  python -m spark_music serve [--host 127.0.0.1] [--port 8770]   (web player)
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

from .compose import compose_song
from .export import write_midi, write_wav
from .settings import STAGES, Settings
from .synth import render


def build(s: Settings, out: Path, note: str = "", meta: dict | None = None) -> Path:
    """Render one piece into `out`. `meta` (how it was made: prompt, model
    reasoning...) is saved to meta.json for the web player."""
    out.mkdir(parents=True, exist_ok=True)
    notes, sections = compose_song(s)
    stems, mix = render(notes, s)
    write_wav(out / "mix.wav", mix)
    (out / "stems").mkdir(exist_ok=True)
    for part, audio in stems.items():
        write_wav(out / "stems" / f"{part}.wav", audio)
    write_midi(out / "piece.mid", notes, s, sections)
    (out / "sections.txt").write_text("".join(
        f"bar {x.start_bar + 1:>3}  {x.bars:>2} bars  {x.label} ({x.role})\n" for x in sections))
    (out / "settings.json").write_text(s.to_json() + "\n")
    (out / "sections.json").write_text(json.dumps(
        [{"label": x.label, "role": x.role, "material": x.material,
          "start_bar": x.start_bar, "bars": x.bars} for x in sections], indent=1) + "\n")
    if note:
        (out / "reason.txt").write_text(note + "\n")
    secs = len(mix) / 44100
    (out / "meta.json").write_text(json.dumps(
        {"created": time.strftime("%Y-%m-%dT%H:%M:%S"), "seconds": round(secs, 2), **(meta or {})},
        indent=1) + "\n")
    form = " ".join(x.label.replace(" ", "") for x in sections)
    print(f"{out}/mix.wav  ({secs:.1f}s, stage {s.stage}, {s.form}: {form}, {s.key} {s.scale}, "
          f"{s.tempo_bpm:.0f} bpm, {len(notes)} notes)")
    return out


def _default_out(tag: str) -> Path:
    return Path("renders") / f"{time.strftime('%Y%m%d-%H%M%S')}-{tag}"


def _parse_sets(pairs: list[str]) -> dict:
    out = {}
    for p in pairs:
        k, _, v = p.partition("=")
        try:
            out[k] = json.loads(v)
        except json.JSONDecodeError:
            out[k] = v
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="spark-music")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("render", help="render a settings.json")
    r.add_argument("settings")
    r.add_argument("-o", "--out")

    st = sub.add_parser("stage", help="render a genre-stage preset (1-4)")
    st.add_argument("stage", type=int, choices=sorted(STAGES))
    st.add_argument("--seed", type=int, default=1)
    st.add_argument("--set", nargs="*", default=[], metavar="KNOB=VALUE")
    st.add_argument("-o", "--out")

    d = sub.add_parser("describe", help="describe it in words; the local LLM sets the knobs")
    d.add_argument("text")
    d.add_argument("--seed", type=int, default=1)
    d.add_argument("-o", "--out")

    sv = sub.add_parser("serve", help="web player for renders/")
    sv.add_argument("--host", default="127.0.0.1")
    sv.add_argument("--port", type=int, default=8770)
    sv.add_argument("--renders", default="renders")
    sv.add_argument("--taste", default="data/taste", help="folder for the taste event log (events.jsonl)")
    sv.add_argument("--studio-ckpt", default="data/raw/models/v3_1-50m/best.pt",
                    help="model the studio writes candidate bars with (loaded on first use)")

    a = ap.parse_args(argv)
    if a.cmd == "serve":
        from .web import serve
        serve(Path(a.renders), a.host, a.port, Path(a.taste), a.studio_ckpt)
        return 0
    if a.cmd == "render":
        s = Settings.from_json(Path(a.settings).read_text())
        build(s, Path(a.out) if a.out else _default_out(Path(a.settings).stem),
              meta={"made_by": "settings", "source": a.settings})
    elif a.cmd == "stage":
        s = Settings.from_dict({"stage": a.stage, "seed": a.seed, **_parse_sets(a.set)})
        build(s, Path(a.out) if a.out else _default_out(f"stage{a.stage}-seed{a.seed}"),
              meta={"made_by": "stage", "overrides": _parse_sets(a.set)})
    else:
        from .describe import describe
        s, reason = describe(a.text, seed=a.seed)
        print(f"model: {reason}")
        build(s, Path(a.out) if a.out else _default_out("described"),
              note=f"{a.text}\n\nmodel: {reason}",
              meta={"made_by": "describe", "prompt": a.text, "model_reason": reason})
    return 0


if __name__ == "__main__":
    sys.exit(main())
