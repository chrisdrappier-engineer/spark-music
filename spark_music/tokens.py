"""REMI-style tokens for keyboard scores.

A piece is

    BOS ERA_x STYLE_x COMP_x  BAR TS_n/d KEY_k TEMPO_t  POS_p [DYN_d] PITCH_m DUR_l ... BAR ... EOS

TS/KEY/TEMPO follow a BAR only when they change (and always in the first bar).
Within a bar, notes are ordered by onset, then pitch from low to high. A
training window that starts mid-piece is written

    BOS ERA_x STYLE_x COMP_x CONT TS KEY TEMPO  BAR ...

so the model always sees the conditioning tags and the current metre/key.
STYLE says what kind of writing the piece is: idiomatic keyboard music, a
hymn/chorale/part-song in block chords, or an ensemble score folded onto the
keyboard. Vocabularies saved before STYLE and the renaissance era existed
(the first piano model) load without them and write no STYLE token.
Positions and durations count GRID steps (1/12 quarter note). Transposing a
piece shifts PITCH and KEY tokens only (see transpose()).
"""

from __future__ import annotations

import bisect
import math

from .score import DYNAMICS, GRID, Score

ERAS_V1 = ["baroque", "classical", "romantic", "modern", "folk"]
ERAS = ERAS_V1 + ["renaissance"]
STYLES = ["keyboard", "hymn", "ensemble"]
TIME_SIGS = [(n, d) for d in (2, 4, 8) for n in range(1, 13)] + [(n, 16) for n in range(1, 25)]
TEMPO_BINS = [round(40 * (208 / 40) ** (i / 15)) for i in range(16)]  # 40..208 bpm, log spaced
MAX_POS = 12 * GRID  # 12 quarter notes
DURS = list(range(1, 13)) + [14, 15, 16, 18, 20, 21, 24, 27, 30, 32, 36, 42, 48, 54, 60,
                             72, 84, 96, 120, 144, 192]
PITCH_LO, PITCH_HI = 21, 108


def era_of(status: str, died) -> str | None:
    if status == "trad":
        return "folk"
    try:
        d = int(float(died))
    except (TypeError, ValueError):
        return None
    # Death year as a proxy for style. The late-Baroque masters died 1750-1767
    # (Bach 1750, Scarlatti 1757, Handel 1759, Rameau 1764, Telemann 1767), so
    # the baroque cutoff is 1770 rather than 1750.
    if d < 1630:
        return "renaissance"
    if d < 1770:
        return "baroque"
    if d < 1820:
        return "classical"
    if d < 1900:
        return "romantic"
    return "modern"


class Vocab:
    def __init__(self, composers: list[str], eras: list[str] = ERAS, styles: list[str] = STYLES):
        self.composers = list(composers)
        self.eras, self.styles = list(eras), list(styles)
        toks = ["PAD", "BOS", "EOS", "CONT", "BAR"]
        toks += [f"ERA_{e}" for e in self.eras]
        toks += [f"STYLE_{s}" for s in self.styles]
        toks += [f"TS_{n}/{d}" for n, d in TIME_SIGS]
        toks += [f"KEY_{k}" for k in range(24)]
        toks += [f"TEMPO_{t}" for t in TEMPO_BINS]
        toks += [f"POS_{p}" for p in range(MAX_POS)]
        toks += [f"DYN_{d}" for d in DYNAMICS]
        toks += [f"PITCH_{p}" for p in range(PITCH_LO, PITCH_HI + 1)]
        toks += [f"DUR_{d}" for d in DURS]
        # Composer tokens last, so body token ids don't depend on the composer list.
        toks += ["COMP_other"] + [f"COMP_{c}" for c in self.composers]
        self.itos = toks
        self.stoi = {t: i for i, t in enumerate(toks)}
        self.pitch0 = self.stoi[f"PITCH_{PITCH_LO}"]
        self.key0 = self.stoi["KEY_0"]

    def __len__(self):
        return len(self.itos)

    def __getitem__(self, tok: str) -> int:
        return self.stoi[tok]

    def to_json(self) -> dict:
        return {"composers": self.composers, "eras": self.eras, "styles": self.styles, "itos": self.itos}

    @classmethod
    def from_json(cls, d: dict) -> "Vocab":
        v = cls(d["composers"], d.get("eras", ERAS_V1), d.get("styles", []))
        assert v.itos == d["itos"], "vocabulary changed since this model was trained"
        return v

    # -------------------------------------------------------------- helpers

    def kind(self, i: int) -> str:
        return self.itos[i].split("_", 1)[0]

    @staticmethod
    def tempo_bin(bpm: float) -> int:
        i = min(range(len(TEMPO_BINS)), key=lambda k: abs(math.log(bpm / TEMPO_BINS[k])))
        return TEMPO_BINS[i]

    @staticmethod
    def dur_bin(d: int) -> int:
        j = bisect.bisect_left(DURS, d)
        if j == 0:
            return DURS[0]
        if j >= len(DURS):
            return DURS[-1]
        return DURS[j] if DURS[j] - d < d - DURS[j - 1] else DURS[j - 1]

    def prefix(self, era: str, composer: str | None, style: str | None = None) -> list[int]:
        comp = f"COMP_{composer}" if composer in self.composers else "COMP_other"
        if not self.styles:
            return [self["BOS"], self[f"ERA_{era}"], self[comp]]
        style = style if style in self.styles else self.styles[0]
        return [self["BOS"], self[f"ERA_{era}"], self[f"STYLE_{style}"], self[comp]]

    # -------------------------------------------------------------- encode

    def encode(self, score: Score) -> tuple[list[int], list[int]]:
        """Body tokens (no prefix, ending in EOS) and the index of every BAR token."""
        out: list[int] = []
        bar_idx: list[int] = []
        by_bar: dict[int, list] = {}
        longest: dict[tuple[int, int, int], int] = {}  # one note per (bar, onset, pitch): doublings merge
        for n in score.notes:
            k = (n.bar, n.pos, n.pitch)
            longest[k] = max(longest.get(k, 0), n.dur)
        for (bar, pos, pitch), dur in longest.items():
            if not PITCH_LO <= pitch <= PITCH_HI:
                continue  # off the keyboard (ensemble scores)
            by_bar.setdefault(bar, []).append(("n", pos, pitch, dur))
        for b, p, lv in score.dynamics:
            by_bar.setdefault(b, []).append(("d", p, -1, lv))
        prev = None
        for bi, bar in enumerate(score.bars):
            bar_idx.append(len(out))
            out.append(self["BAR"])
            ts = (bar.num, bar.den) if (bar.num, bar.den) in TIME_SIGS else None
            if ts is None:
                raise ValueError(f"time signature {bar.num}/{bar.den}")
            state = (ts, bar.key, self.tempo_bin(bar.tempo))
            if prev is None or state[0] != prev[0]:
                out.append(self[f"TS_{ts[0]}/{ts[1]}"])
            if prev is None or state[1] != prev[1]:
                out.append(self[f"KEY_{bar.key}"])
            if prev is None or state[2] != prev[2]:
                out.append(self[f"TEMPO_{state[2]}"])
            prev = state
            last_pos = None
            for kind, pos, pitch, val in sorted(by_bar.get(bi, []), key=lambda e: (e[1], e[0] == "n", e[2])):
                if pos >= MAX_POS or pos < 0:
                    continue
                if pos != last_pos:
                    out.append(self[f"POS_{pos}"])
                    last_pos = pos
                if kind == "d":
                    out.append(self[f"DYN_{DYNAMICS[val]}"])
                else:
                    out.append(self[f"PITCH_{pitch}"])
                    out.append(self[f"DUR_{self.dur_bin(val)}"])
        out.append(self["EOS"])
        return out, bar_idx

    def state_at(self, body: list[int], upto: int) -> list[int]:
        """The TS, KEY and TEMPO tokens in force at body[upto] (for CONT windows)."""
        found: dict[str, int] = {}
        for t in reversed(body[:upto]):
            k = self.kind(t)
            if k in ("TS", "KEY", "TEMPO") and k not in found:
                found[k] = t
                if len(found) == 3:
                    break
        return [found[k] for k in ("TS", "KEY", "TEMPO") if k in found]

    # -------------------------------------------------------------- decode

    def decode(self, toks: list[int]) -> dict:
        """Tokens -> notes in quarter-note beats plus tempo/bar/dynamic maps."""
        beat = 0.0           # start of the current bar, in quarter notes
        bar_len = 4.0
        bar_no = -1
        pos = 0
        tempo = 100.0
        key = 0
        dyn = 4
        notes, bars, tempos, dyns = [], [], [], []
        pending_pitch = None
        for t in toks:
            s = self.itos[t]
            k, _, v = s.partition("_")
            if s == "BAR":
                if bar_no >= 0:
                    beat += bar_len
                bar_no += 1
                pos = 0
                bars.append({"beat": beat, "len": bar_len})
            elif k == "TS":
                n, d = map(int, v.split("/"))
                bar_len = n * 4 / d
                if bars:
                    bars[-1]["len"] = bar_len
                    bars[-1]["ts"] = (n, d)
            elif k == "KEY":
                key = int(v)
                if bars:
                    bars[-1]["key"] = key
            elif k == "TEMPO":
                tempo = float(v)
                tempos.append((beat, tempo))
            elif k == "POS":
                pos = int(v)
            elif k == "DYN":
                dyn = DYNAMICS.index(v)
                dyns.append((beat + pos / GRID, dyn))
            elif k == "PITCH":
                pending_pitch = int(v)
            elif k == "DUR" and pending_pitch is not None:
                notes.append({"start": beat + pos / GRID, "len": int(v) / GRID,
                              "pitch": pending_pitch, "bar": bar_no, "dyn": dyn})
                pending_pitch = None
            elif s == "EOS":
                break
        if bars:
            beat += bar_len
        return {"notes": notes, "bars": bars, "tempos": tempos or [(0.0, tempo)],
                "dynamics": dyns, "total_beats": beat}


def transpose(toks, shift: int, v: Vocab):
    """Shift PITCH and KEY tokens by `shift` semitones (numpy or torch array, in place safe copy)."""
    if shift == 0:
        return toks
    out = toks.clone() if hasattr(toks, "clone") else toks.copy()
    p = (toks >= v.pitch0) & (toks < v.pitch0 + (PITCH_HI - PITCH_LO + 1))
    out[p] = toks[p] + shift
    k = (toks >= v.key0) & (toks < v.key0 + 24)
    kk = toks[k] - v.key0
    out[k] = v.key0 + (kk // 12) * 12 + (kk % 12 + shift) % 12
    return out
