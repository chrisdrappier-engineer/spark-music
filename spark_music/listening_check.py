"""Listening check: do the rule labels match what a listener hears?

A set is a fixed list of short excerpts from real training pieces, rendered
on the sample piano. Two kinds of item, both answered blind:

  role   two bars and the labelled bar; "How does it end?"
         stops (full cadence), pauses (half cadence), surprise (deceptive),
         goes on (any other role)
  pair   two 2-bar excerpts, A and B, that differ by at least two levels in
         one descriptor and by at most one in activity, voices and register
         otherwise; "Which is busier / fuller / higher / leapier / tenser?"

    make_set(dataset_dir, renders, ...)  -> renders/_check/<set>/items.json + clips
    Checks(renders, taste)               -> the server side: items without
                                            answers, saving answers, the report

Answers go to the taste log as `check.answer` events, with the rule's label
beside the listener's answer, so agreement can be recomputed at any time.
"""

from __future__ import annotations

import json
import os
import random
import re
import time
from collections import Counter, defaultdict
from pathlib import Path

ROLE_ANSWERS = ["stops", "pauses", "surprise", "goes on"]
ROLE_OF = {"full_cadence": "stops", "half_cadence": "pauses", "deceptive": "surprise"}
GOES_ON = ["opening", "answer", "incision", "continuation"]
PAIR_Q = {"act": "Which is busier?", "voi": "Which sounds fuller?",
          "reg": "Which is higher?", "mot": "Which tune jumps around more?", "ten": "Which is tenser?"}
HINTS = {"act": "More notes per second: running notes rather than long held ones.",
         "voi": "More notes sounding at the same time: thick chords rather than a thin line or two.",
         "reg": "Pitched higher overall, nearer the top of the keyboard.",
         "mot": "Listen to the top line, the tune. Does it hop between notes far apart (like do to sol), "
                "or move to the neighbouring note each time, like a scale?",
         "ten": "More clashing, unsettled sound that wants to resolve, rather than plain, restful chords.",
         "role": "Listen to the very end of the clip. Does the music come to rest (stops), "
                 "pause on an open, unfinished sound (pauses), land somewhere unexpected instead "
                 "of resting (surprise), or carry straight on (goes on)?"}
PAIR_ANSWERS = ["A", "B", "same"]
ORDINAL = {"mot": {"smooth": 0, "mixed": 1, "leaping": 2}, "ten": {"none": 0, "some": 1, "high": 2}}
SET_RE = re.compile(r"^[a-z0-9-]{1,40}$")


def rank(k: str, v):
    return ORDINAL[k].get(v) if k in ORDINAL else v


# ------------------------------------------------------------------ making a set

def cut(piece: dict, a: int, b: int) -> dict:
    """Bars a..b-1 of a decoded piece, starting at beat 0."""
    bars = piece["bars"][a:b]
    base, end = bars[0]["beat"], bars[-1]["beat"] + bars[-1]["len"]
    notes = [dict(n, start=n["start"] - base, len=min(n["len"], end - n["start"]), bar=n["bar"] - a)
             for n in piece["notes"] if a <= n["bar"] < b]

    def at(changes, default):
        v = default
        for beat, x in changes:
            if beat <= base + 1e-6:
                v = x
        return v
    tempo = at(piece["tempos"], piece["tempos"][0][1])
    tempos = [(0.0, tempo)] + [(t - base, x) for t, x in piece["tempos"] if base < t < end]
    dyns = [(0.0, at(piece["dynamics"], 4))] + [(t - base, x) for t, x in piece["dynamics"] if base < t < end]
    return {"notes": notes, "bars": [dict(x, beat=x["beat"] - base) for x in bars], "tempos": tempos,
            "dynamics": dyns, "total_beats": end - base, "lineup": piece["lineup"]}


def _choose(rng, P, roles, descs, n_roles: int, n_pairs: int) -> list[dict]:
    """Excerpts: (piece index, first bar, bars) per clip, plus the item's truth."""
    usable = [i for i, p in enumerate(P) if len(p["bars"]) >= 8]
    by_role = defaultdict(list)
    for i in usable:
        for b, r in enumerate(roles[i]):
            if 2 <= b < len(roles[i]) - 1 and any(descs[i][b - j]["voi"] for j in range(3)):
                by_role[ROLE_OF.get(r, "goes on" if r in GOES_ON else None)].append((i, b, r))
    items = []
    for ans in ROLE_ANSWERS:
        for i, b, r in rng.sample(by_role[ans], min(n_roles, len(by_role[ans]))):
            items.append({"kind": "role", "truth": ans, "label": r, "clips": [(i, b - 2, 3)]})

    # Two-bar spans whose bars agree on every descriptor's level.
    spans = []
    for i in usable:
        d = descs[i]
        for b in range(len(d) - 1):
            x, y = d[b], d[b + 1]
            if x["voi"] and y["voi"]:
                spans.append((i, b, {k: x[k] if x[k] == y[k] else None for k in PAIR_Q}))
    for k in PAIR_Q:
        pool = [s for s in spans if s[2][k] is not None]
        made, tries = 0, 0
        while made < n_pairs and tries < 20000:
            tries += 1
            s, t = rng.sample(pool, 2)
            if s[0] == t[0] or abs(rank(k, s[2][k]) - rank(k, t[2][k])) < 2:
                continue
            if any(o != k and (s[2][o] is None or t[2][o] is None or abs(s[2][o] - t[2][o]) > 1)
                   for o in ("act", "voi", "reg")):
                continue
            if rng.random() < 0.5:  # which one plays first is a coin toss
                s, t = t, s
            hi = "A" if rank(k, s[2][k]) > rank(k, t[2][k]) else "B"
            items.append({"kind": "pair", "descriptor": k, "truth": hi,
                          "levels": [s[2][k], t[2][k]], "clips": [(s[0], s[1], 2), (t[0], t[1], 2)]})
            made += 1
    rng.shuffle(items)
    return items


def make_set(dataset: Path, renders: Path, n_roles: int = 8, n_pairs: int = 8, seed: int = 0,
             name: str | None = None, log=print) -> Path:
    import numpy as np

    from . import piano
    from .tokens import Vocab
    dataset, renders = Path(dataset), Path(renders)
    v = Vocab.from_json(json.loads((dataset / "vocab.json").read_text()))
    P = [json.loads(x) for x in open(dataset / "pieces.jsonl")]
    roles = [json.loads(x)["roles"] for x in open(dataset / "roles.jsonl")]
    descs = [json.loads(x) for x in open(dataset / "descriptors.jsonl")]
    toks = np.load(dataset / "tokens.npy", mmap_mode="r")
    rng = random.Random(seed)
    items = _choose(rng, P, roles, descs, n_roles, n_pairs)

    name = name or time.strftime("%Y%m%d") + f"-s{seed}"
    out = renders / "_check" / name
    out.mkdir(parents=True, exist_ok=True)
    decoded = {}
    for n, it in enumerate(items):
        it["id"] = f"q{n + 1:03d}"
        files = []
        for c, (i, a, nb) in enumerate(it["clips"]):
            if i not in decoded:
                p = P[i]
                decoded[i] = v.decode([int(t) for t in toks[p["offset"]: p["offset"] + p["length"]]])
            f = f"{it['id']}{'ab'[c] if len(it['clips']) > 1 else ''}.wav"
            mix, _ = piano.render(cut(decoded[i], a, a + nb), seed=0, bank="upright_kw", era=P[i].get("era"))
            piano.write_wav(out / f, mix)
            files.append(f)
            it.setdefault("source", []).append({"piece": P[i]["path"], "title": P[i].get("title"),
                                                "bar": a + 1, "bars": nb})
        it["files"] = files
        del it["clips"]
        if n % 10 == 9:
            log(f"  {n + 1}/{len(items)} items rendered")
    tmp = out / "items.json.tmp"
    tmp.write_text(json.dumps({"set": name, "made": time.strftime("%Y-%m-%dT%H:%M:%S"),
                               "dataset": str(dataset), "seed": seed, "items": items}, indent=1))
    os.replace(tmp, out / "items.json")
    return out


# ------------------------------------------------------------------ the server side

class Checks:
    def __init__(self, renders: Path, taste):
        self.dir = Path(renders).resolve() / "_check"
        self.taste = taste

    def _load(self, name: str | None = None) -> dict | None:
        if name is not None and not SET_RE.match(name):
            raise ValueError("no such set")
        sets = sorted((d for d in self.dir.glob("*/items.json")), key=lambda f: f.stat().st_mtime)
        if name:
            sets = [f for f in sets if f.parent.name == name]
        return json.loads(sets[-1].read_text()) if sets else None

    def answers(self, name: str) -> dict[str, str]:
        out = {}
        for e in self.taste.events():
            if e.get("type") == "check.answer" and e.get("set") == name:
                out[e["item"]] = e["answer"]
        return out

    def view(self, name: str | None = None) -> dict:
        s = self._load(name)
        if not s:
            return {"set": None, "items": []}
        items = [{"id": it["id"], "kind": it["kind"],
                  "question": PAIR_Q[it["descriptor"]] if it["kind"] == "pair" else "How does it end?",
                  "hint": HINTS[it["descriptor"]] if it["kind"] == "pair" else HINTS["role"],
                  "options": PAIR_ANSWERS if it["kind"] == "pair" else ROLE_ANSWERS,
                  "clips": [f"/files/_check/{s['set']}/{f}" for f in it["files"]]} for it in s["items"]]
        ans = self.answers(s["set"])
        return {"set": s["set"], "items": items, "answers": ans,
                "report": report(s["items"], ans) if len(ans) == len(items) else None}

    def answer(self, body: dict, session: str) -> dict:
        s = self._load(body.get("set"))
        it = next((x for x in (s or {}).get("items", []) if x["id"] == body.get("item")), None)
        if it is None:
            raise ValueError("no such item")
        a = body.get("answer")
        if a not in (PAIR_ANSWERS if it["kind"] == "pair" else ROLE_ANSWERS) and a != "skip":
            raise ValueError("not an answer to this question")
        ev = {"t": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "type": "check.answer", "session": session,
              "source": "check", "set": s["set"], "item": it["id"], "kind": it["kind"], "answer": a,
              "truth": it["truth"], "label": it.get("label") or it.get("descriptor"),
              "levels": it.get("levels"), "excerpt": it["source"]}
        self.taste.append([ev])
        ans = self.answers(s["set"])
        return {"saved": True, "answered": len(ans),
                "report": report(s["items"], ans) if len(ans) == len(s["items"]) else None}


def report(items: list[dict], answers: dict[str, str]) -> dict:
    """How often the listener agreed with the rules. Skips don't count."""
    roles = defaultdict(Counter)
    pairs = defaultdict(Counter)
    for it in items:
        a = answers.get(it["id"])
        if a in (None, "skip"):
            continue
        if it["kind"] == "role":
            roles[it["truth"]][a] += 1
        else:
            pairs[it["descriptor"]]["agree" if a == it["truth"] else "same" if a == "same" else "disagree"] += 1
    r = {t: dict(c) for t, c in roles.items()}
    agree = sum(c[t] for t, c in roles.items())
    total = sum(sum(c.values()) for c in roles.values())
    return {"roles": r, "role_agreement": round(agree / total, 2) if total else None,
            "pairs": {k: dict(c) for k, c in pairs.items()}}
