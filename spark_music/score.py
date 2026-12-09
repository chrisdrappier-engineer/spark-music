"""Read a (compressed) MusicXML score into bars of quantised notes.

A small ElementTree reader, much faster than music21 and strict about what it
accepts: partwise scores only, every part with the same number of measures,
and few overfull measures. Time is measured in grid steps of 1/12 of a quarter
note (GRID), so sixteenths, triplet eighths and sextuplets all land exactly;
32nds are rounded to the nearest step.

    parse_mxl(path) -> Score | raises ScoreError
"""

from __future__ import annotations

import bisect
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

GRID = 12  # steps per quarter note
STEP = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
DYNAMICS = ["ppp", "pp", "p", "mp", "mf", "f", "ff", "fff"]
DYN_ALIAS = {"pppp": "ppp", "ppppp": "ppp", "ffff": "fff", "fffff": "fff"}


class ScoreError(ValueError):
    pass


@dataclass
class Note:
    bar: int
    pos: int      # grid steps from the start of the bar
    pitch: int    # MIDI
    dur: int      # grid steps (ties merged, may cross bar lines)
    staff: int    # global staff index (part, staff) in score order
    part: int = 0  # index into Score.parts


@dataclass
class Bar:
    num: int          # time signature numerator
    den: int          # denominator
    key: int          # 0-23: tonic pitch class + 12 if minor
    tempo: float      # quarter notes per minute at the bar start
    length: int       # nominal length in grid steps


@dataclass
class Score:
    bars: list[Bar]
    notes: list[Note]
    dynamics: list[tuple[int, int, int]] = field(default_factory=list)  # (bar, pos, level 0-7)
    n_staves: int = 0
    irregular: int = 0  # bars whose content overflowed the time signature
    parts: list[dict] = field(default_factory=list)  # per part: {"name", "program"} (GM program 0-127 or None)


def key_index(fifths: int, mode: str) -> int:
    major_tonic = (fifths * 7) % 12
    if mode == "minor":
        return (major_tonic + 9) % 12 + 12
    return major_tonic


def read_xml(path: str) -> ET.Element:
    if path.endswith(".mxl"):
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            root_name = None
            if "META-INF/container.xml" in names:
                c = ET.fromstring(z.read("META-INF/container.xml"))
                rf = c.find(".//{*}rootfile")
                if rf is not None:
                    root_name = rf.get("full-path")
            if root_name not in names:
                root_name = next(n for n in names if n.endswith((".xml", ".musicxml")) and "META" not in n)
            return ET.fromstring(z.read(root_name))
    return ET.parse(path).getroot()


def _int(el, default=0):
    try:
        return int(float(el.text))
    except (AttributeError, TypeError, ValueError):
        return default


def parse_mxl(path: str, max_irregular: float = 0.05, min_bars: int = 4) -> Score:
    root = read_xml(path)
    if root.tag != "score-partwise":
        raise ScoreError(f"not partwise: {root.tag}")
    parts = root.findall("part")
    if not parts:
        raise ScoreError("no parts")
    info = {}
    for sp in root.findall("part-list/score-part"):
        prog = sp.findtext("midi-instrument/midi-program")
        info[sp.get("id")] = {
            "name": " ".join(x for x in (sp.findtext("part-name") or "", sp.findtext("score-instrument/instrument-name") or "")
                             if x).strip(),
            "program": (int(prog) - 1) if prog and prog.strip().isdigit() else None,  # MusicXML counts 1-128
        }
    part_info = [info.get(pt.get("id"), {"name": "", "program": None}) for pt in parts]
    staff_part: list[int] = []  # global staff index -> part index
    n_meas = {len(p.findall("measure")) for p in parts}
    if len(n_meas) != 1:
        raise ScoreError("parts disagree on measure count")
    n_meas = n_meas.pop()
    if n_meas < min_bars:
        raise ScoreError("too short")

    # Per-measure attributes come from the first part; notes from all parts.
    time_sig = [(4, 4)] * n_meas
    keys = [0] * n_meas
    tempos: list[float | None] = [None] * n_meas
    actual = [0] * n_meas
    implicit = [False] * n_meas
    dynamics: list[tuple[int, int, int]] = []
    raw_notes = []  # (abs measure, onset steps in measure, pitch, dur steps, staff, tie_start, tie_stop)
    staff_base = 0

    for pi, part in enumerate(parts):
        divisions = 1
        num, den, key = 4, 4, 0
        max_staff = 1
        shift = 0  # <transpose>: written -> sounding pitch (clarinets, horns, ...)
        for mi, meas in enumerate(part.findall("measure")):
            if pi == 0 and meas.get("implicit") == "yes":
                implicit[mi] = True
            cursor = 0  # in divisions
            last_onset = 0
            reach = 0
            for el in meas:
                tag = el.tag
                if tag == "attributes":
                    d = el.find("divisions")
                    if d is not None:
                        divisions = max(1, _int(d, 1))
                    tr = el.find("transpose")
                    if tr is not None:
                        shift = _int(tr.find("chromatic")) + 12 * _int(tr.find("octave-change"))
                    k = el.find("key")
                    if k is not None and k.find("fifths") is not None:
                        mode = (k.findtext("mode") or "major").strip().lower()
                        key = key_index(_int(k.find("fifths")), mode)
                        if shift % 12:  # a transposing first part writes its key transposed too
                            key = (key // 12) * 12 + (key % 12 + shift) % 12
                    t = el.find("time")
                    if t is not None and t.find("beats") is not None:
                        try:
                            num = int((t.findtext("beats") or "4").split("+")[0])
                            den = int(t.findtext("beat-type") or 4)
                        except ValueError:
                            pass
                    s = el.find("staves")
                    if s is not None:
                        max_staff = max(max_staff, _int(s, 1))
                elif tag == "note":
                    if el.find("grace") is not None or el.find("cue") is not None:
                        continue
                    dur = _int(el.find("duration"))
                    if el.find("chord") is not None:
                        onset = last_onset
                    else:
                        onset = cursor
                        cursor += dur
                        last_onset = onset
                    reach = max(reach, cursor)
                    p = el.find("pitch")
                    if p is None:
                        continue
                    step = p.findtext("step")
                    if step not in STEP:
                        continue
                    alter = p.findtext("alter")
                    try:
                        pitch = 12 * (int(p.findtext("octave")) + 1) + STEP[step] + shift
                        pitch += int(round(float(alter))) if alter else 0
                    except (TypeError, ValueError):
                        continue
                    ties = {t.get("type") for t in el.findall("tie")}
                    staff = _int(el.find("staff"), 1)
                    max_staff = max(max_staff, staff)
                    raw_notes.append((mi, onset * GRID / divisions, pitch, dur * GRID / divisions,
                                      staff_base + staff - 1, "start" in ties, "stop" in ties))
                elif tag == "backup":
                    cursor -= _int(el.find("duration"))
                    cursor = max(cursor, 0)
                elif tag == "forward":
                    cursor += _int(el.find("duration"))
                    reach = max(reach, cursor)
                elif tag in ("direction", "sound"):
                    snd = el if tag == "sound" else el.find("sound")
                    if snd is not None and snd.get("tempo") and pi == 0:
                        try:
                            tv = float(snd.get("tempo"))
                            if 20 <= tv <= 400 and tempos[mi] is None:
                                tempos[mi] = tv
                        except ValueError:
                            pass
                    if tag == "direction" and pi == 0:
                        dyn = el.find("direction-type/dynamics")
                        if dyn is not None and len(dyn):
                            name = DYN_ALIAS.get(dyn[0].tag, dyn[0].tag)
                            if name in DYNAMICS:
                                off = _int(el.find("offset"))
                                dynamics.append((mi, round((cursor + off) * GRID / divisions),
                                                 DYNAMICS.index(name)))
            if pi == 0:
                time_sig[mi] = (num, den)
                keys[mi] = key
            actual[mi] = max(actual[mi], round(reach * GRID / divisions))
        staff_base += max_staff
        staff_part += [pi] * max_staff

    # Bars.
    bars = []
    tempo = None
    first_tempo = next((t for t in tempos if t), 100.0)
    irregular = 0
    shift = [0] * n_meas
    for mi in range(n_meas):
        num, den = time_sig[mi]
        length = round(num * 4 * GRID / den)
        if length <= 0 or length > 12 * GRID:
            raise ScoreError(f"odd time signature {num}/{den}")
        if tempos[mi]:
            tempo = tempos[mi]
        if actual[mi] > length + 1:
            irregular += 1
        elif mi == 0 and 0 < actual[mi] < length:
            shift[mi] = length - actual[mi]  # pickup: right-align the anacrusis
        bars.append(Bar(num, den, keys[mi], tempo or first_tempo, length))
    if irregular > max(2, max_irregular * n_meas):
        raise ScoreError(f"{irregular}/{n_meas} overfull measures")

    # Absolute time, merge ties, then re-split into bar + position.
    starts = [0] * n_meas
    for mi in range(1, n_meas):
        starts[mi] = starts[mi - 1] + bars[mi - 1].length
    total = starts[-1] + bars[-1].length
    events = []
    for mi, on, pitch, dur, staff, ts, tp in raw_notes:
        a = starts[mi] + shift[mi] + round(on)
        d = max(1, round(dur))
        if round(on) >= bars[mi].length + shift[mi] and actual[mi] > bars[mi].length + 1:
            continue  # content past the end of an overfull bar
        events.append([a, pitch, d, staff, ts, tp])
    events.sort(key=lambda e: (e[0], e[1]))
    open_ties: dict[tuple[int, int], list] = {}
    merged = []
    for e in events:
        a, pitch, d, staff, ts, tp = e
        k = (pitch, staff)
        o = open_ties.get(k)
        if tp and o is not None and abs(o[0] + o[2] - a) <= 1:
            o[2] = a + d - o[0]
            if not ts:
                del open_ties[k]
            continue
        n = [a, pitch, d, staff]
        merged.append(n)
        if ts:
            open_ties[k] = n
        else:
            open_ties.pop(k, None)

    notes = []
    for a, pitch, d, staff in merged:
        if not 21 <= pitch <= 108 or a >= total:
            continue
        mi = bisect.bisect_right(starts, a) - 1
        part = staff_part[staff] if staff < len(staff_part) else 0
        notes.append(Note(mi, a - starts[mi], pitch, d, staff, part))
    notes.sort(key=lambda n: (n.bar, n.pos, n.pitch))
    # Dedupe unisons within a part (same onset and pitch on two of its staves).
    seen = set()
    uniq = []
    for n in notes:
        k = (n.bar, n.pos, n.pitch, n.part)
        if k in seen:
            continue
        seen.add(k)
        uniq.append(n)
    dyn = sorted({(b, min(max(p + shift[b], 0), bars[b].length - 1), lv) for b, p, lv in dynamics})
    return Score(bars, uniq, dyn, staff_base, irregular, part_info)


def texture(score: Score) -> dict:
    """Stats used to keep real keyboard writing and drop single melody lines."""
    nb = len(score.bars)
    by_staff: dict[int, set[int]] = {}
    pitch_sum: dict[int, list[int]] = {}
    onsets: dict[tuple[int, int], int] = {}
    for n in score.notes:
        by_staff.setdefault(n.staff, set()).add(n.bar)
        pitch_sum.setdefault(n.staff, []).append(n.pitch)
        onsets[(n.bar, n.pos)] = onsets.get((n.bar, n.pos), 0) + 1
    active = {s: len(b) / nb for s, b in by_staff.items()}
    if len(active) >= 2:
        mean = {s: sum(v) / len(v) for s, v in pitch_sum.items()}
        lo = min(mean, key=mean.get)
        hi = max(mean, key=mean.get)
        both = min(active[lo], active[hi])
    else:
        both = 0.0
    pitches = [n.pitch for n in score.notes]
    return {
        "bars": nb,
        "notes": len(score.notes),
        "notes_per_bar": len(score.notes) / nb,
        "staves": len(active),
        "both_hands": round(both, 3),
        "poly": round(sum(1 for c in onsets.values() if c >= 2) / max(1, len(onsets)), 3),
        "range": (max(pitches) - min(pitches)) if pitches else 0,
    }
