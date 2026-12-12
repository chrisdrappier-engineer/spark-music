"""A small decoder-only transformer over spark_music.tokens (PyTorch).

Pre-norm blocks, rotary position embeddings, SwiGLU feed-forward, tied
input/output embeddings, and torch's fused scaled-dot-product attention.

For generation, forward() takes an optional key/value cache (one dict per
block, see new_cache()): pass the prompt once, then one token at a time with
`start` set to the number of tokens already in the cache.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass

import torch
import torch.nn as nn
import torch.nn.functional as F


@dataclass
class Config:
    vocab: int
    ctx: int = 2048
    d: int = 512
    layers: int = 8
    heads: int = 8
    dropout: float = 0.1

    def to_dict(self):
        return asdict(self)


def rope(ctx: int, dim: int, device=None):
    inv = 1.0 / (10000 ** (torch.arange(0, dim, 2, device=device).float() / dim))
    t = torch.arange(ctx, device=device).float()
    f = torch.outer(t, inv)
    return torch.cos(f), torch.sin(f)


def apply_rope(x, cos, sin, start: int = 0):
    # x: B H T D
    x1, x2 = x[..., ::2], x[..., 1::2]
    T = x.shape[2]
    c, s = cos[start:start + T][None, None], sin[start:start + T][None, None]
    return torch.stack([x1 * c - x2 * s, x1 * s + x2 * c], dim=-1).flatten(-2)


class Block(nn.Module):
    def __init__(self, c: Config):
        super().__init__()
        self.n1 = nn.RMSNorm(c.d)
        self.qkv = nn.Linear(c.d, 3 * c.d, bias=False)
        self.proj = nn.Linear(c.d, c.d, bias=False)
        self.n2 = nn.RMSNorm(c.d)
        hidden = int(8 * c.d / 3 / 64) * 64
        self.w1 = nn.Linear(c.d, 2 * hidden, bias=False)
        self.w2 = nn.Linear(hidden, c.d, bias=False)
        self.heads = c.heads
        self.drop = c.dropout

    def forward(self, x, cos, sin, cache: dict | None = None, start: int = 0):
        B, T, C = x.shape
        q, k, v = self.qkv(self.n1(x)).view(B, T, 3, self.heads, C // self.heads).permute(2, 0, 3, 1, 4)
        q, k = apply_rope(q, cos, sin, start), apply_rope(k, cos, sin, start)
        causal = True
        if cache is not None:
            if "k" in cache:
                k, v = torch.cat([cache["k"], k], dim=2), torch.cat([cache["v"], v], dim=2)
                causal = T > 1          # one new token attends to everything before it
            cache["k"], cache["v"] = k, v
        if causal and k.shape[2] != T:
            raise ValueError("a cached forward takes one token at a time after the prompt")
        y = F.scaled_dot_product_attention(q, k, v, is_causal=causal,
                                           dropout_p=self.drop if self.training else 0.0)
        x = x + F.dropout(self.proj(y.transpose(1, 2).reshape(B, T, C)), self.drop, self.training)
        a, b = self.w1(self.n2(x)).chunk(2, dim=-1)
        return x + F.dropout(self.w2(F.silu(a) * b), self.drop, self.training)


class MusicLM(nn.Module):
    def __init__(self, c: Config):
        super().__init__()
        self.c = c
        self.emb = nn.Embedding(c.vocab, c.d)
        self.blocks = nn.ModuleList(Block(c) for _ in range(c.layers))
        self.norm = nn.RMSNorm(c.d)
        cos, sin = rope(c.ctx, c.d // c.heads)
        self.register_buffer("cos", cos, persistent=False)
        self.register_buffer("sin", sin, persistent=False)
        self.apply(self._init)
        for n, p in self.named_parameters():
            if n.endswith(("proj.weight", "w2.weight")):
                nn.init.normal_(p, std=0.02 / math.sqrt(2 * c.layers))

    @staticmethod
    def _init(m):
        if isinstance(m, (nn.Linear, nn.Embedding)):
            nn.init.normal_(m.weight, std=0.02)

    def forward(self, idx, cache: list[dict] | None = None, start: int = 0):
        x = F.dropout(self.emb(idx), self.c.dropout, self.training)
        for i, b in enumerate(self.blocks):
            x = b(x, self.cos, self.sin, None if cache is None else cache[i], start)
        return self.norm(x) @ self.emb.weight.T

    def new_cache(self) -> list[dict]:
        return [{} for _ in self.blocks]

    def n_params(self):
        return sum(p.numel() for p in self.parameters())
