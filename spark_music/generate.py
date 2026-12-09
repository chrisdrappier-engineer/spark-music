"""Sample a piano piece from a trained checkpoint.

Sampling uses temperature + nucleus (top-p) with a small grammar mask so every
piece decodes cleanly: DUR follows PITCH, positions move forward within a bar
and stay inside it, chord tones go up, and tags (BOS/ERA/COMP/CONT) never
appear mid-piece. Pieces longer than the context are continued with a sliding
window rebuilt the way training windows are (BOS ERA COMP CONT TS KEY TEMPO +
recent bars). Generation stops at EOS (allowed once the piece is long enough)
or at a bar line once the target duration is reached.

Loop guard: the model's failure mode is repeating the bar it just wrote
(up to 19 identical bars in a row), which real scores almost never do
(training set: median 0%, 90th percentile 13% of bars repeat one of the
previous four; runs of identical bars are 1-2 long). Repeats at a distance,
like a returning theme, are normal (exact repeats anywhere: median 6%,
90th percentile 31%). So each finished bar is checked against LoopGuard;
a bar that would make a third identical bar in a row, or push near or total
repetition past those levels, is thrown away and re-sampled (up to
max_retries times, then kept), each retry at a 15% higher temperature so a
model that is sure of the same bar is pushed off it.
"""

from __future__ import annotations

import time

import torch

from .model import Config, MusicLM
from .score import GRID
from .tokens import INST_RANK, Vocab, sort_lineup


def load(path: str, device: str = "cuda") -> tuple[MusicLM, Vocab, dict]:
    ck = torch.load(path, map_location="cpu", weights_only=False)
    cfg = Config(**ck["config"])
    model = MusicLM(cfg)
    model.load_state_dict(ck["model"])
    model.to(device).eval()
    return model, Vocab.from_json(ck["vocab"]), ck


class LoopGuard:
    """Decides whether a just-finished bar repeats too much (see module doc)."""

    def __init__(self, max_run: int = 2, near_window: int = 4, near_budget: float = 0.12,
                 total_budget: float = 0.25, grace_bars: int = 4, min_span: int = 16):
        self.max_run, self.near_window, self.min_span = max_run, near_window, min_span
        self.near_budget, self.total_budget, self.grace = near_budget, total_budget, grace_bars
        self.sigs: list[int] = []
        self.near = 0
        self.total = 0

    @staticmethod
    def signature(v: Vocab, bar_tokens: list[int]) -> int:
        pos, notes = 0, []
        for t in bar_tokens:
            tok = v.itos[t]
            if tok.startswith("POS_"):
                pos = int(tok[4:])
            elif tok.startswith("PITCH_"):
                notes.append((pos, int(tok[6:])))
        return hash(tuple(sorted(notes))) if notes else 0

    def verdict(self, sig: int) -> tuple[bool, bool, bool]:
        """(run, near, total): which repeats this bar would be."""
        if not sig:
            return False, False, False
        run = len(self.sigs) >= self.max_run and all(x == sig for x in self.sigs[-self.max_run:])
        near = sig in self.sigs[-self.near_window:]
        total = sig in self.sigs
        return run, near, total

    def allows(self, sig: int) -> bool:
        run, near, total = self.verdict(sig)
        if run:
            return False
        n = sum(1 for x in self.sigs if x) + 1
        if n <= self.grace:
            return True
        n = max(n, self.min_span)  # budgets are shares of at least 16 bars, so one early repeat is fine
        if near and (self.near + 1) / n > self.near_budget:
            return False
        if total and (self.total + 1) / n > self.total_budget:
            return False
        return True

    def add(self, sig: int) -> None:
        _, near, total = self.verdict(sig)
        self.near += near
        self.total += total
        self.sigs.append(sig)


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
            "POS": mask("DYN", "PITCH", "INST"),
            "DYN": mask("PITCH", "INST"),
            "INST": mask("PITCH"),
            "PITCH": mask("DUR"),
            "DUR": mask("PITCH", "POS", "INST", extra=("BAR", "EOS")),
        }
        # Instrument token id by class rank (INSTRUMENTS order), for the lineup rules.
        self.inst_ids = {INST_RANK[c]: v[f"INST_{c}"] for c in v.instruments}
        self.all_inst = torch.tensor(sorted(self.inst_ids.values()), dtype=torch.long, device=device) \
            if self.inst_ids else None
        self.pos_ids = torch.tensor([v[f"POS_{p}"] for p in range(12 * GRID)], device=device)
        self.pitch_ids = torch.tensor([v[f"PITCH_{p}"] for p in range(21, 109)], device=device)
        self.eos = v["EOS"]
        self.bar = v["BAR"]


@torch.no_grad()
def generate(model: MusicLM, v: Vocab, era: str, composer: str | None, seconds: float = 90,
             temperature: float = 0.95, top_p: float = 0.95, seed: int = 0, device: str = "cuda",
             min_fraction: float = 0.6, max_fraction: float = 1.4, log=None,
             loop_guard: bool = True, max_retries: int = 6, info: dict | None = None,
             style: str = "keyboard", lineup: list[str] | None = None) -> list[int]:
    """Body tokens (BAR ... ), ending on a bar line. Prefix tokens are not included.
    info, if given, receives counts of bars the loop guard rejected.
    lineup: instrument classes (instrument models; default solo piano). INST
    tokens are limited to it, and the model is asked for it in the prefix."""
    g = torch.Generator(device=device).manual_seed(seed)
    gram = Grammar(v, device)
    prefix = v.prefix(era, composer, style, lineup)
    use_inst = bool(v.instruments)
    ranks = [INST_RANK[c] for c in sort_lineup(lineup or ["piano"])] if use_inst else []
    cur = -1            # rank of the instrument in force in this bar (-1: none yet)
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
    guard = LoopGuard() if loop_guard else None
    snap = None        # state at the start of the current bar, to re-sample it
    retries = 0
    rejected = forced = 0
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
        if use_inst:
            # Only the lineup's instruments; never the one already in force; within
            # one onset, instruments come in INSTRUMENTS order; no note without one.
            allowed[gram.all_inst] = False
            if prev_kind in ("POS", "DYN", "DUR"):
                for r in ranks:
                    if r != cur and (prev_kind != "DUR" or r > cur):
                        allowed[gram.inst_ids[r]] = True
            if cur < 0:
                allowed[gram.pitch_ids] = False
        if elapsed < seconds * min_fraction:
            allowed[gram.eos] = False
        if empty_run >= 2 and prev_kind in ("BAR", "TS", "KEY", "TEMPO"):
            allowed[gram.bar] = False  # no long runs of silent bars
        if elapsed >= seconds * max_fraction:
            # Out of time: close at the next bar line.
            allowed[:] = False
            allowed[gram.bar] = True
        logits[~allowed] = float("-inf")
        # Re-writing a refused bar: loosen up a little more on each try.
        temp = temperature * (1 + 0.15 * retries)
        probs = torch.softmax(logits / temp, dim=-1)
        sp, si = torch.sort(probs, descending=True)
        cut = torch.cumsum(sp, 0) - sp > top_p
        sp[cut] = 0
        t = int(si[torch.multinomial(sp / sp.sum(), 1, generator=g)])
        tok = v.itos[t]
        kind = v.kind(t)
        if guard and t in (gram.eos, gram.bar) and bar_starts and snap and elapsed < seconds * max_fraction:
            sig = LoopGuard.signature(v, body[bar_starts[-1]:])
            if not guard.allows(sig) and retries < max_retries:
                # Throw the bar away and write it again.
                retries += 1
                rejected += 1
                del body[bar_starts[-1] + 1:]
                tempo, bar_len, empty_run = snap
                pos, last_pitch, prev_kind, cur = -1, -1, "BAR", -1
                continue
            if retries >= max_retries and not guard.allows(sig):
                forced += 1
            guard.add(sig)
            retries = 0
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
            snap = (tempo, bar_len, empty_run)
            pos = -1
            last_pitch = -1
            cur = -1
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
        elif kind == "INST":
            cur = INST_RANK[tok[5:]]
            last_pitch = -1  # each instrument's chord ascends on its own
        body.append(t)
        prev_kind = kind if kind in gram.after else prev_kind
        if log and len(body) % 2000 == 0:
            log(f"  {len(body)} tokens, {len(bar_starts)} bars, {elapsed:.0f}s of music, "
                f"{time.time() - t0:.0f}s wall")
    if info is not None:
        info.update({"rejected_bars": rejected, "kept_after_retries": forced})
    return body

