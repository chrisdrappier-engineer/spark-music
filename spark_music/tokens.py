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

Instruments (vocabularies built with `instruments`, dataset v3 on): the prefix
ends with the piece's lineup, one INST token per instrument class in
INSTRUMENTS order,

    BOS ERA_x STYLE_x COMP_x INST_violin INST_viola INST_cello  BAR ...

and in the body an INST token comes before a note whenever its instrument
differs from the previous note's in the same bar. Instrument state resets at
every BAR: the first note of a bar always carries its INST token, so a window
that starts at any bar line (CONT windows, the sliding generation window)
needs no hidden state, at about one token per bar. Within a POS, notes are
ordered by instrument (INSTRUMENTS order) then pitch; unisons merge only
within one instrument. Solo piano is `INST_piano` in the lineup and once per
bar. Vocabularies without instruments (piano models v1/v2) are unchanged.
"""

from __future__ import annotations

import bisect
import math

from .instruments import INSTRUMENTS
from .score import DYNAMICS, GRID, Score

ERAS_V1 = ["baroque", "classical", "romantic", "modern", "folk"]
ERAS = ERAS_V1 + ["renaissance"]
STYLES = ["keyboard", "hymn", "ensemble"]
TIME_SIGS = [(n, d) for d in (2, 4, 8) for n in range(1, 13)] + [(n, 16) for n in range(1, 25)]
# Whole-note beats (2/1, 3/1: Renaissance and early Baroque), for vocabularies from dataset v3.1 on.
TIME_SIGS_WHOLE = TIME_SIGS + [(1, 1), (2, 1), (3, 1)]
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


INST_RANK = {c: i for i, c in enumerate(INSTRUMENTS)}


def sort_lineup(classes) -> list[str]:
    return sorted(set(classes), key=lambda c: INST_RANK.get(c, len(INST_RANK)))


class Vocab:
    def __init__(self, composers: list[str], eras: list[str] = ERAS, styles: list[str] = STYLES,
                 instruments: list[str] = (), time_sigs: list = TIME_SIGS):
        self.composers = list(composers)
        self.time_sigs = [tuple(x) for x in time_sigs]
        self.eras, self.styles = list(eras), list(styles)
        self.instruments = list(instruments)
        toks = ["PAD", "BOS", "EOS", "CONT", "BAR"]
        toks += [f"ERA_{e}" for e in self.eras]
        toks += [f"STYLE_{s}" for s in self.styles]
        toks += [f"TS_{n}/{d}" for n, d in self.time_sigs]
        toks += [f"KEY_{k}" for k in range(24)]
        toks += [f"TEMPO_{t}" for t in TEMPO_BINS]
        toks += [f"POS_{p}" for p in range(MAX_POS)]
        toks += [f"DYN_{d}" for d in DYNAMICS]
        toks += [f"PITCH_{p}" for p in range(PITCH_LO, PITCH_HI + 1)]
        toks += [f"DUR_{d}" for d in DURS]
        toks += [f"INST_{c}" for c in self.instruments]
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
        d = {"composers": self.composers, "eras": self.eras, "styles": self.styles,
             "instruments": self.instruments, "itos": self.itos}
        if self.time_sigs != TIME_SIGS:
            d["time_sigs"] = [list(x) for x in self.time_sigs]
        return d

    @classmethod
    def from_json(cls, d: dict) -> "Vocab":
        v = cls(d["composers"], d.get("eras", ERAS_V1), d.get("styles", []), d.get("instruments", []),
                d.get("time_sigs", TIME_SIGS))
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

    def prefix(self, era: str, composer: str | None, style: str | None = None,
               lineup: list[str] | None = None) -> list[int]:
        """BOS ERA [STYLE] COMP [INST...]. lineup defaults to solo piano on
        instrument vocabularies and is ignored on the others."""
        comp = f"COMP_{composer}" if composer in self.composers else "COMP_other"
        if not self.styles:
            return [self["BOS"], self[f"ERA_{era}"], self[comp]]
        style = style if style in self.styles else self.styles[0]
        out = [self["BOS"], self[f"ERA_{era}"], self[f"STYLE_{style}"], self[comp]]
        if self.instruments:
            lineup = sort_lineup(lineup or ["piano"])
            bad = [c for c in lineup if c not in self.instruments]
            if bad:
                raise ValueError(f"no instrument token for {bad}")
            out += [self[f"INST_{c}"] for c in lineup]
        return out

    def lineup_of(self, score: Score, part_class: list[str] | None) -> list[str]:
        """Instrument classes that have notes in the score, in INSTRUMENTS order."""
        if not part_class:
            return ["piano"]
        return sort_lineup(part_class[n.part] for n in score.notes if PITCH_LO <= n.pitch <= PITCH_HI)

    # -------------------------------------------------------------- encode

    def encode(self, score: Score, part_class: list[str] | None = None) -> tuple[list[int], list[int]]:
        """Body tokens (no prefix, ending in EOS) and the index of every BAR token.
        part_class: instrument class of each score part (instrument vocabularies;
        default: everything is piano)."""
        out: list[int] = []
        bar_idx: list[int] = []
        by_bar: dict[int, list] = {}
        inst = bool(self.instruments)
        # One note per (bar, onset, pitch[, instrument]): doublings merge.
        longest: dict[tuple[int, int, int, int], int] = {}
        for n in score.notes:
            r = INST_RANK[part_class[n.part] if part_class else "piano"] if inst else 0
            k = (n.bar, n.pos, n.pitch, r)
            longest[k] = max(longest.get(k, 0), n.dur)
        for (bar, pos, pitch, r), dur in longest.items():
            if not PITCH_LO <= pitch <= PITCH_HI:
                continue  # off the keyboard (ensemble scores)
            by_bar.setdefault(bar, []).append(("n", pos, r, pitch, dur))
        for b, p, lv in score.dynamics:
            by_bar.setdefault(b, []).append(("d", p, -1, -1, lv))
        prev = None
        for bi, bar in enumerate(score.bars):
            bar_idx.append(len(out))
            out.append(self["BAR"])
            ts = (bar.num, bar.den) if (bar.num, bar.den) in self.time_sigs else None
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
            cur = None  # instrument state resets at each bar line
            for kind, pos, r, pitch, val in sorted(by_bar.get(bi, []), key=lambda e: (e[1], e[0] == "n", e[2], e[3])):
                if pos >= MAX_POS or pos < 0:
                    continue
                if pos != last_pos:
                    out.append(self[f"POS_{pos}"])
                    last_pos = pos
                if kind == "d":
                    out.append(self[f"DYN_{DYNAMICS[val]}"])
                else:
                    if inst and r != cur:
                        out.append(self[f"INST_{INSTRUMENTS[r]}"])
                        cur = r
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
        inst = "piano"
        lineup: list[str] = []
        for t in toks:
            s = self.itos[t]
            k, _, v = s.partition("_")
            if k == "INST":
                inst = v
                if bar_no < 0 and v not in lineup:
                    lineup.append(v)
            elif s == "BAR":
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
                              "pitch": pending_pitch, "bar": bar_no, "dyn": dyn, "inst": inst})
                pending_pitch = None
            elif s == "EOS":
                break
        if bars:
            beat += bar_len
        if not lineup:
            lineup = sort_lineup({n["inst"] for n in notes}) or ["piano"]
        return {"notes": notes, "bars": bars, "tempos": tempos or [(0.0, tempo)],
                "dynamics": dyns, "total_beats": beat, "lineup": lineup}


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
