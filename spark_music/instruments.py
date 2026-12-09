"""Instrument classes for multi-instrument tokens.

A part is classified from its name (MusicXML part/instrument name or MIDI
track name, in English, German, Italian or French) and, failing that, its
General MIDI program. Voices are classed by register (soprano, alto, tenor,
bass) when the name says so.

    instrument_of(name, program) -> class name (always one of INSTRUMENTS)
"""

from __future__ import annotations

import re
import unicodedata

INSTRUMENTS = [
    "piano", "organ", "harpsichord", "harp", "guitar", "lute",
    "violin", "viola", "cello", "contrabass", "strings",
    "flute", "recorder", "oboe", "clarinet", "bassoon", "saxophone",
    "horn", "trumpet", "trombone", "tuba", "timpani",
    "soprano", "alto", "tenor", "bass", "voice",
    "other",
]

# Checked in order: the first pattern that matches the name wins, so more
# specific names come before the families that contain them.
NAMES = [
    ("contrabass", r"contra ?bass|double ?bass|kontrabass|contrebasse|string bass|\bbassi\b|\bcb\b|\bkb\b"),
    ("cello", r"cello|violoncel|\bvc\b|\bvlc\b"),
    ("viola", r"viola(?! da)|bratsche|\balto\b.*(violin|string)|\bvla\b|\bva\b"),
    ("violin", r"violin|violon(?!cel)|geige|\bvl\b|\bvn\b|\bvln\b"),
    ("strings", r"string|streicher|archi\b|cordes"),
    ("harpsichord", r"harpsichord|cembalo|clavecin|clavicemb|virginal|spinet|clavichord"),
    ("organ", r"organ|orgel|orgue|organo|harmonium|pedal"),
    ("piano", r"piano|klavier|pianoforte|fortepian|keyboard|clavier|\bpf\b|\bpno\b|celesta"),
    # A continuo part that names no keyboard is the bass line (cello and friends).
    ("cello", r"continuo|\bb\.\s?c\.?$|\bbc\b"),
    ("harp", r"\bharp|harfe|arpa|harpe"),
    ("lute", r"\blute|laute|liuto|luth|theorbo|tiorba|mandolin|mandolino|cittern|vihuela|koto|shamisen"),
    ("guitar", r"guitar|gitarre|chitarra|guitare|banjo"),
    ("recorder", r"recorder|blockfl|flauto dolce|fl[uû]te [aà] bec"),
    ("flute", r"flute|fl[oö]te|flauto|piccolo|\bfl\b|traverso"),
    ("oboe", r"oboe|hautbois|cor anglais|english horn|englischhorn|oboe d"),
    ("clarinet", r"clarinet|klarinette|clarinetto|clarinette|\bcl\b"),
    ("bassoon", r"bassoon|fagott|fagotto|basson|\bbsn\b"),
    ("saxophone", r"sax"),
    ("tuba", r"baritone horn|tenor horn|euphonium|\bbaritone\b.*(brass|horn)"),
    ("trumpet", r"flugel|flicorno|bugle|clarino|\bclrno\b|\bclarini\b"),
    ("horn", r"\bhorn|corn[oiu]\b|\bcor\b|waldhorn|\bhn\b"),
    ("trumpet", r"trumpet|trompete|tromba|trompette|cornet|\btpt\b|\btr\b"),
    ("trombone", r"trombon|trboni|posaune|\btbn\b"),
    ("tuba", r"tuba|euphonium|ophicleide|serpent"),
    ("timpani", r"timpani|pauken|timbales|kettle"),
    ("soprano", r"soprano|sopran|treble|cantus|superius|discant|\bs\.?$|\bs\d\b"),
    ("alto", r"\balto\b|\balt\b|contralto|mezzo|altus|\ba\.?$|\ba\d\b"),
    ("tenor", r"tenor|ténor|\bt\.?$|\bt\d\b"),
    ("bass", r"\bbass\b|\bbas\b|\bbasso\b|\bbasse\b|bassus|baritone|bariton|\bb\.?$|\bb\d\b"),
    # Renaissance part-book names (quintus, sextus, vagans...) are voices too.
    ("voice", r"voice|voce|stimme|singst|gesang|vocal|chant|canto|choir|chor|coro|chorus|melody|\bsing|"
              r"quint[ou]s?\b|\bsext[ou]s?\b|\bsesto\b|\bseptim|\bvagans|\bsexta\b|\bquinta\b"),
]
NAMES = [(k, re.compile(p)) for k, p in NAMES]
VOICES = ("soprano", "alto", "tenor", "bass", "voice")
STRING_CLASSES = ("violin", "viola", "cello", "contrabass")


def _gm(program: int) -> str:
    """General MIDI program (0-127) -> class."""
    p = program
    if p <= 5 or p == 7 or p == 8:
        return "piano"
    if p == 6:
        return "harpsichord"
    if 16 <= p <= 23:
        return "organ"
    if 24 <= p <= 31:
        return "guitar"
    if p == 105 or p == 106 or p == 107:
        return "lute"
    return {
        40: "violin", 41: "viola", 42: "cello", 43: "contrabass", 44: "strings", 45: "strings", 46: "harp",
        47: "timpani", 48: "strings", 49: "strings", 50: "strings", 51: "strings",
        52: "voice", 53: "voice", 54: "voice", 85: "voice", 91: "voice",
        56: "trumpet", 57: "trombone", 58: "tuba", 59: "trumpet", 60: "horn", 61: "horn",
        64: "saxophone", 65: "saxophone", 66: "saxophone", 67: "saxophone",
        68: "oboe", 69: "oboe", 70: "bassoon", 71: "clarinet", 72: "flute", 73: "flute", 74: "recorder",
        75: "flute", 32: "contrabass", 33: "contrabass", 34: "contrabass", 35: "contrabass",
    }.get(p, "other")


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return " ".join(re.sub(r"[^a-z0-9.\s]", " ", s).split())


def instrument_of(name: str | None, program: int | None = None) -> str:
    n = _norm(name or "")
    if n:
        for k, rx in NAMES:
            if rx.search(n):
                # "Alto" with a viola program is a viola (French), "Bass" with a double-bass
                # program a double bass. Only string programs flip a voice name: editors of
                # vocal part-books often pick an oboe or organ sound for clarity, and those
                # parts are still voices.
                if k in VOICES and program is not None and _gm(program) in STRING_CLASSES:
                    return _gm(program)
                return k
    if program is not None and 0 <= program <= 127:
        return _gm(program)
    return "other"
