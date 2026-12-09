"""Train the piano model on the token set from tools/build_dataset.py.

Usage (from the repo root):
    python3 -I tools/train.py data/raw/dataset data/raw/models/run1 [--minutes 180] [--d 512 --layers 8]

Each training row is 2048 tokens packed from random windows of random pieces.
A window starts at a bar line (a quarter of them at the very start of the
piece), is prefixed with BOS ERA [STYLE] COMP [INST lineup] (plus CONT and the current TS/KEY/TEMPO
when it starts mid-piece), and is transposed by a random -5..+6 semitones that
keeps it on the piano. One composer tag in ten is replaced by COMP_other so
that tag also works as "unspecified". The best checkpoint by validation loss
is kept as best.pt; training stops early when validation loss stops improving.
"""
import argparse
import json
import math
import sys
import time
from pathlib import Path

import numpy as np
import torch
import torch.nn.functional as F

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from spark_music.model import Config, MusicLM  # noqa: E402
from spark_music.tokens import PITCH_HI, PITCH_LO, Vocab, transpose  # noqa: E402


class Data:
    def __init__(self, root: Path, split: str, seed: int):
        self.v = Vocab.from_json(json.loads((root / "vocab.json").read_text()))
        self.tokens = np.load(root / "tokens.npy")
        self.pieces = [p for p in map(json.loads, open(root / "pieces.jsonl")) if p["split"] == split]
        # Pieces are drawn in proportion to length x style weight (build_dataset.STYLE_WEIGHT).
        w = np.array([p["length"] * p.get("weight", 1.0) for p in self.pieces], dtype=float)
        self.weights = w / w.sum()
        self.rng = np.random.default_rng(seed)

    def body(self, p):
        return self.tokens[p["offset"]: p["offset"] + p["length"]]

    def window(self, p, budget, start_bar=None, shift=None, drop_comp=0.1):
        v, rng = self.v, self.rng
        body = self.body(p)
        if start_bar is None:
            start_bar = 0 if rng.random() < 0.25 else int(rng.integers(len(p["bars"])))
        s = p["bars"][start_bar]
        comp = p["composer"] if rng.random() >= drop_comp else None
        pre = v.prefix(p["era"], comp, p.get("style"), p.get("lineup"))
        if s > 0:
            pre += [v["CONT"]] + v.state_at(body.tolist(), s)
            # The BAR token itself, then the rest of the body after its own state tokens.
            rest = body[s:]
        else:
            rest = body
        seq = np.concatenate([np.asarray(pre, dtype=np.int64), rest[: max(0, budget - len(pre))].astype(np.int64)])
        if shift is None:
            lo, hi = max(-5, PITCH_LO - p["lo"]), min(6, PITCH_HI - p["hi"])
            shift = int(rng.integers(lo, hi + 1)) if hi >= lo else 0
        return transpose(seq, shift, v)

    def row(self, n):
        out = []
        total = 0
        while total < n:
            p = self.pieces[self.rng.choice(len(self.pieces), p=self.weights)]
            w = self.window(p, n - total)
            out.append(w)
            total += len(w)
        return np.concatenate(out)[:n]

    def batch(self, bs, n):
        return torch.from_numpy(np.stack([self.row(n) for _ in range(bs)]))


def fixed_val(data: Data, n_rows: int, n: int):
    """Deterministic validation rows: windows from each val piece, untransposed."""
    rng = np.random.default_rng(0)
    data.rng = rng
    rows = []
    for _ in range(n_rows):
        out, total = [], 0
        while total < n:
            p = data.pieces[rng.choice(len(data.pieces), p=data.weights)]
            w = data.window(p, n - total, shift=0, drop_comp=0.0)
            out.append(w)
            total += len(w)
        rows.append(np.concatenate(out)[:n])
    return torch.from_numpy(np.stack(rows))


@torch.no_grad()
def evaluate(model, val, bs, dev):
    model.eval()
    losses = []
    for i in range(0, len(val), bs):
        x = val[i: i + bs].to(dev)
        with torch.autocast("cuda", dtype=torch.bfloat16):
            logits = model(x[:, :-1])
        losses.append(F.cross_entropy(logits.float().reshape(-1, logits.size(-1)), x[:, 1:].reshape(-1)).item())
    model.train()
    return float(np.mean(losses))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("data")
    ap.add_argument("out")
    ap.add_argument("--minutes", type=float, default=180,
                    help="wall-clock budget; 0 = no limit (stop only by early stopping or --max-steps)")
    ap.add_argument("--max-steps", type=int, default=10**9)
    ap.add_argument("--d", type=int, default=512)
    ap.add_argument("--layers", type=int, default=8)
    ap.add_argument("--heads", type=int, default=8)
    ap.add_argument("--dropout", type=float, default=0.1)
    ap.add_argument("--ctx", type=int, default=2048)
    ap.add_argument("--bs", type=int, default=16)
    ap.add_argument("--lr", type=float, default=6e-4)
    ap.add_argument("--warmup", type=int, default=500)
    ap.add_argument("--total-steps", type=int, default=30000, help="cosine schedule length")
    ap.add_argument("--eval-every", type=int, default=500)
    ap.add_argument("--patience", type=int, default=6, help="evals without improvement before stopping")
    ap.add_argument("--compile", action="store_true")
    a = ap.parse_args()

    root, out = Path(a.data), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    torch.manual_seed(0)
    dev = "cuda"
    torch.backends.cuda.matmul.allow_tf32 = True
    train = Data(root, "train", seed=1)
    valdata = Data(root, "val", seed=2)
    val = fixed_val(valdata, 96, a.ctx + 1)
    v = train.v
    cfg = Config(vocab=len(v), ctx=a.ctx, d=a.d, layers=a.layers, heads=a.heads, dropout=a.dropout)
    model = MusicLM(cfg).to(dev)
    print(f"params {model.n_params() / 1e6:.1f}M, vocab {len(v)}, train pieces {len(train.pieces)}, "
          f"val pieces {len(valdata.pieces)}", flush=True)
    decay = [p for n, p in model.named_parameters() if p.dim() >= 2]
    no_decay = [p for n, p in model.named_parameters() if p.dim() < 2]
    opt = torch.optim.AdamW([{"params": decay, "weight_decay": 0.1}, {"params": no_decay, "weight_decay": 0.0}],
                            lr=a.lr, betas=(0.9, 0.95), fused=True)
    fwd = torch.compile(model) if a.compile else model

    def lr_at(step):
        if step < a.warmup:
            return a.lr * (step + 1) / a.warmup
        t = min(1.0, (step - a.warmup) / max(1, a.total_steps - a.warmup))
        return a.lr * (0.1 + 0.9 * 0.5 * (1 + math.cos(math.pi * t)))

    log = open(out / "log.jsonl", "a")
    best, bad, t0 = float("inf"), 0, time.time()
    tokens_seen = 0
    step = 0
    while step < a.max_steps:
        x = train.batch(a.bs, a.ctx + 1).to(dev, non_blocking=True)
        for g in opt.param_groups:
            g["lr"] = lr_at(step)
        with torch.autocast("cuda", dtype=torch.bfloat16):
            logits = fwd(x[:, :-1])
        loss = F.cross_entropy(logits.float().reshape(-1, logits.size(-1)), x[:, 1:].reshape(-1))
        opt.zero_grad(set_to_none=True)
        loss.backward()
        gn = torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
        opt.step()
        tokens_seen += x.numel()
        step += 1
        elapsed = (time.time() - t0) / 60
        over_time = a.minutes > 0 and elapsed > a.minutes
        if step % 50 == 0:
            print(f"step {step} loss {loss.item():.4f} gn {gn:.2f} lr {lr_at(step):.2e} "
                  f"{tokens_seen / (time.time() - t0) / 1e3:.0f}k tok/s {elapsed:.1f} min "
                  f"mem {torch.cuda.max_memory_allocated() / 2**30:.1f}G", flush=True)
        if step % a.eval_every == 0 or over_time or step >= a.max_steps:
            vl = evaluate(model, val, a.bs, dev)
            rec = {"step": step, "train_loss": round(loss.item(), 4), "val_loss": round(vl, 4),
                   "tokens": tokens_seen, "minutes": round(elapsed, 1)}
            log.write(json.dumps(rec) + "\n")
            log.flush()
            print("EVAL", rec, flush=True)
            ck = {"model": model.state_dict(), "config": cfg.to_dict(), "vocab": v.to_json(),
                  "step": step, "val_loss": vl, "args": vars(a)}
            torch.save(ck, out / "last.pt")
            if vl < best - 1e-3:
                best, bad = vl, 0
                torch.save(ck, out / "best.pt")
            else:
                bad += 1
                if bad >= a.patience:
                    print("validation loss stopped improving; stopping", flush=True)
                    break
            if over_time:
                print("time budget reached", flush=True)
                break
    print(f"best val loss {best:.4f}", flush=True)


if __name__ == "__main__":
    main()
