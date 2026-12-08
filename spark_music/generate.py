"""Sample a piano piece from a trained checkpoint.

Sampling uses temperature + nucleus (top-p) with a small grammar mask so every
piece decodes cleanly: DUR follows PITCH, positions move forward within a bar
and stay inside it, chord tones go up, and tags (BOS/ERA/COMP/CONT) never
appear mid-piece. Pieces longer than the context are continued with a sliding
window rebuilt the way training windows are (BOS ERA COMP CONT TS KEY TEMPO +
recent bars). Generation stops at EOS (allowed once the piece is long enough)
or at a bar line once the target duration is reached.
"""

from __future__ import annotations

import time

import torch

from .model import Config, MusicLM
from .score import GRID
from .tokens import Vocab


def load(path: str, device: str = "cuda") -> tuple[MusicLM, Vocab, dict]:
    ck = torch.load(path, map_location="cpu", weights_only=False)
    cfg = Config(**ck["config"])
    model = MusicLM(cfg)
    model.load_state_dict(ck["model"])
    model.to(device).eval()
    return model, Vocab.from_json(ck["vocab"]), ck


class Grammar:
    def __init__(self, v: Vocab, device):
        self.v = v
        n = len(v)
        self.kinds = [v.kind(i) for i in range(n)]

        def mask(*kinds, extra=()):
            m = torch.zeros(n, dtype=torch.bool)
            for i, k in enumerate(self.kinds):
                if k in kinds or v.itos[i] in extra:
                    m[i] = True
            return m.to(device)
        self.after = {
            "BAR": mask("TS", "KEY", "TEMPO", "POS", extra=("BAR", "EOS")),
            "TS": mask("KEY", "TEMPO", "POS", extra=("BAR",)),
            "KEY": mask("TEMPO", "POS", extra=("BAR",)),
            "TEMPO": mask("POS", extra=("BAR",)),
            "POS": mask("DYN", "PITCH"),
            "DYN": mask("PITCH"),
            "PITCH": mask("DUR"),
            "DUR": mask("PITCH", "POS", extra=("BAR", "EOS")),
        }
        self.pos_ids = torch.tensor([v[f"POS_{p}"] for p in range(12 * GRID)], device=device)
        self.pitch_ids = torch.tensor([v[f"PITCH_{p}"] for p in range(21, 109)], device=device)
        self.eos = v["EOS"]
        self.bar = v["BAR"]


@torch.no_grad()
def generate(model: MusicLM, v: Vocab, era: str, composer: str | None, seconds: float = 90,
             temperature: float = 0.95, top_p: float = 0.95, seed: int = 0, device: str = "cuda",
             min_fraction: float = 0.6, max_fraction: float = 1.4, log=None) -> list[int]:
    """Body tokens (BAR ... ), ending on a bar line. Prefix tokens are not included."""
    g = torch.Generator(device=device).manual_seed(seed)
    gram = Grammar(v, device)
    prefix = v.prefix(era, composer)
    ctx = model.c.ctx
    body: list[int] = []
    bar_starts: list[int] = []
    bar_len = 48
    pos = -1
    last_pitch = -1
    tempo = 100.0
    elapsed = 0.0      # seconds up to the start of the current bar
    prev_kind = "COMP"
    empty_run = 0      # consecutive bars without notes
    t0 = time.time()
    while True:
        # Context: whole piece if it fits, else a window starting at a bar line.
        if len(prefix) + len(body) + 1 <= ctx:
            ids = prefix + body
        else:
            keep = ctx - 600
            j = next((b for b in bar_starts if len(body) - b <= keep - 8), bar_starts[-1])
            ids = prefix + [v["CONT"]] + v.state_at(body, j) + body[j:]
            ids = ids[-ctx:]
        x = torch.tensor([ids], device=device)
        with torch.autocast("cuda", dtype=torch.bfloat16):
            logits = model(x)[0, -1].float()
        if prev_kind == "COMP":
            allowed = torch.zeros_like(gram.after["BAR"])
            allowed[gram.bar] = True
        else:
            allowed = gram.after[prev_kind].clone()
        # Positions: strictly after the current one, inside the bar.
        allowed[gram.pos_ids[: pos + 1]] = False
        allowed[gram.pos_ids[bar_len:]] = False
        # Chord tones ascend at one position.
        if prev_kind in ("DUR",) and last_pitch >= 21:
            allowed[gram.pitch_ids[: last_pitch - 21 + 1]] = False
        if elapsed < seconds * min_fraction:
            allowed[gram.eos] = False
        if empty_run >= 2 and prev_kind in ("BAR", "TS", "KEY", "TEMPO"):
            allowed[gram.bar] = False  # no long runs of silent bars
        if elapsed >= seconds * max_fraction:
            # Out of time: close at the next bar line.
            allowed[:] = False
            allowed[gram.bar] = True
        logits[~allowed] = float("-inf")
        probs = torch.softmax(logits / temperature, dim=-1)
        sp, si = torch.sort(probs, descending=True)
        cut = torch.cumsum(sp, 0) - sp > top_p
        sp[cut] = 0
        t = int(si[torch.multinomial(sp / sp.sum(), 1, generator=g)])
        tok = v.itos[t]
        kind = v.kind(t)
        if t == gram.eos:
            break
        if t == gram.bar:
            if bar_starts:
                elapsed += bar_len / GRID * 60 / tempo
            if elapsed >= seconds and len(bar_starts) >= 8:
                break  # end on this bar line
            if elapsed >= seconds * max_fraction:
                break
            if bar_starts and not any(v.kind(x) == "PITCH" for x in body[bar_starts[-1]:]):
                empty_run += 1
            else:
                empty_run = 0
            bar_starts.append(len(body))
            pos = -1
            last_pitch = -1
        elif kind == "TS":
            n, d = map(int, tok[3:].split("/"))
            bar_len = round(n * 4 * GRID / d)
        elif kind == "TEMPO":
            tempo = float(tok[6:])
        elif kind == "POS":
            pos = int(tok[4:])
            last_pitch = -1
        elif kind == "PITCH":
            last_pitch = int(tok[6:])
        body.append(t)
        prev_kind = kind if kind in gram.after else prev_kind
        if log and len(body) % 2000 == 0:
            log(f"  {len(body)} tokens, {len(bar_starts)} bars, {elapsed:.0f}s of music, "
                f"{time.time() - t0:.0f}s wall")
    return body

