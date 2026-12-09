"""Pick the PDMX scores whose composition is really out of copyright.

Usage (from the repo root, after tools/fetch_composers.py):
    python3 -I tools/filter_pdmx.py data/raw/pdmx/PDMX.csv data/raw/wikidata/composers.json \
        data/raw/pdmx/selected.csv data/pdmx_selection_summary.json

PDMX's licence tags say the uploader released their *engraving* as public
domain or CC0. They say nothing about the composition: uploaders tag
arrangements of current pop and game music "public domain" too. So each
score must also have a composer who is verifiably out of copyright:

  safe     composer died before 1931. Everything they wrote is public domain
           in the US (published 1930 or earlier, assuming no posthumous
           publication) and in life+70 countries. Default training set.
  eu_only  died 1931-1955: public domain under life+70, but works published
           after 1930 can still be under US copyright. Not used by default.
  trad     traditional / anonymous tunes (folk collections, "Trad.").
  no       a living composer, one who died 1956 or later, or a name we can't
           pin to people who are all out of copyright.
  unknown  no usable composer name.

Composer names are matched to Wikidata (CC0) by full name or alias, by
initials plus surname ("J. S. Bach"), or by surname alone. An ambiguous name
passes only if every composer it could mean is out of copyright. Life dates
written in the name ("Francisco Valls (1665-1747)") are used directly.

Per-score rows go to the selected CSV (gitignored); only counts go to the
summary JSON.
"""
import csv
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict

SAFE_DIED, PD_DIED = 1931, 1956
TRAD = re.compile(
    r"\b(trad|traditional|traditionnel|tradicional|traditionell|traditioneel|tradizionale|"
    r"anon|anonymous|anonyme|anonym|anonymus|anonim|anonimo|anónimo|unattributed|unbekannt|unknown|"
    r"folk ?song|folk tune|volkslied|volksweise|ľudová|ludova|ludowa|lidová|narodna|"
    r"canción popular|chanson populaire|melodia popolare)\b", re.I)
PREFIX = re.compile(r"^(after|arr\.?|arranged by|music by|comp\.?|composed by|by|von|de|di)\s+", re.I)
YEARS = re.compile(r"[\(\[]\s*(?:c\.?\s*)?(1[0-9]{3})\s*[-–]\s*(?:c\.?\s*)?(1[0-9]{3})\s*[\)\]]")
# GM programs that are keyboards: pianos, e-pianos, harpsichord, clavinet, organs.
KEYBOARD_PROGRAMS = {str(p) for p in (*range(0, 8), 16, 17, 18, 19, 20)}
MODERN_GENRES = {"rock", "pop", "hiphop", "electronic", "metal", "rbfunksoul"}
# Spot checks found these leaking through name matches and "trad" tags:
# franchise/game/film music, covers and mixes, jazz arrangements.
MEDIA = re.compile(
    r"harry potter|slytherin|hogwarts|gryffindor|zelda|super mario|pok[eé]mon|undertale|deltarune|"
    r"minecraft|star wars|disney|naruto|\bost\b|soundtrack|from the (movie|film|game|show|series)|"
    r"video ?games?\b|tetris|\bcover\b|\bmix\b|megalovania|fnaf|five nights|genshin|touhou|"
    r"final fantasy|kingdom hearts|ghibli|totoro|fortnite|roblox|tiktok|anime (opening|ending)|"
    r"\bjazz|lead sheet|\blo-?fi\b", re.I)
TRAD_MEDIA = re.compile(r"\btheme\b", re.I)  # "trad" + "theme" was game music in the spot check
# A named arranger must be out of copyright too.
ARR = re.compile(r"\b(arr\b\.?|arrgt\b\.?|arranged|arrangement|arrangiert|transcri\w*|bearb\w*|"
                 r"reharmoni\w*|harmoni[sz]ed|adapted|extended)", re.I)
# "Words: X (1814-1863)" names the lyricist; only a music credit counts.
WORDS = re.compile(r"^\s*(original )?(words|text|lyrics|paroles|texte)\b", re.I)
MUSIC = re.compile(r"\b(music|tune|melody|mus|musik|weise|melodie|musique)\b\s*(by|von|de)?\s*[:.\-]?\s*", re.I)


# Place/regnal particles: "Afonso I de Provence" must not make "Provence" a surname.
PARTICLES = {"de", "di", "da", "du", "del", "della", "of", "von", "d", "la", "le", "zu", "the"}
# Single words that are musical terms, not composers (spot check: "waltz", "Oboe").
NOT_NAMES = {"waltz", "march", "reel", "jig", "polka", "hornpipe", "strathspey", "oboe", "piano", "flute",
             "violin", "guitar", "organ", "song", "hymn", "carol", "anthem", "dance", "minuet", "mazurka",
             "unknown", "various", "composer", "music", "folk", "public", "domain", "classical"}


def norm(s):
    s = unicodedata.normalize("NFKD", s)
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    s = re.sub(r"[^a-z\s]", " ", s)
    return " ".join(s.split())


# 19th-century abbreviated given names ("Chas. H. Gabriel", "Wm. B. Bradbury").
ABBREV = {"chas": "charles", "wm": "william", "jas": "james", "jno": "john", "thos": "thomas", "geo": "george",
          "saml": "samuel", "robt": "robert", "benj": "benjamin", "edw": "edward", "edwd": "edward",
          "richd": "richard", "danl": "daniel", "fredk": "frederick", "hy": "henry", "alexr": "alexander",
          "jos": "joseph", "chs": "charles", "w m": "william"}
HONORIFICS = {"rev", "revd", "mrs", "mr", "miss", "dr", "prof", "sir", "sgt", "sg", "chief", "capt", "lieut", "col"}


def given_ok(query, names):
    """Do the query's given names fit this full name ("J. Lincoln" in
    "Joseph Lincoln")? Initials match a name's first letter, words match whole,
    in order, and the first given name must match the candidate's first."""
    if not query or not names:
        return False
    def fits(q, g):
        return g[0] == q if len(q) == 1 else g == q
    if not fits(query[0], names[0]):
        return False
    j = 1
    for q in query[1:]:
        while j < len(names) and not fits(q, names[j]):
            j += 1
        if j == len(names):
            return False
        j += 1
    return True


class Composers:
    def __init__(self, people):
        self.full = defaultdict(set)
        self.initials = defaultdict(set)
        self.surname = defaultdict(set)
        self.given = defaultdict(list)  # surname -> [(id, given-name tokens)]
        self.people = {p["id"]: p for p in people}
        for p in people:
            for name in p["names"]:
                n = norm(name)
                toks = n.split()
                if not toks:
                    continue
                self.full[n].add(p["id"])
                if len(toks) >= 2 and toks[-2] not in PARTICLES:
                    self.initials[" ".join(t[0] for t in toks[:-1]) + " " + toks[-1]].add(p["id"])
                    self.surname[toks[-1]].add(p["id"])
                    self.given[toks[-1]].append((p["id"], toks[:-1]))

    def lookup(self, name):
        n = norm(name)
        toks = n.split()
        if not toks:
            return set(), ""
        if len(toks) == 1:
            # A bare surname: every composer it could mean (full-name aliases
            # like "Mozart" for Leopold, plus every Mozart by surname).
            if len(toks[0]) < 4 or toks[0] in NOT_NAMES:
                return set(), ""
            ids = self.full.get(n, set()) | self.surname.get(toks[0], set())
            if len(ids) > 1:
                # "Bach", "Handel": one composer dwarfs every namesake, so the
                # bare surname means them (sitelinks as fame).
                ranked = sorted(ids, key=lambda i: -self.people[i]["links"])
                top, second = (self.people[i]["links"] for i in ranked[:2])
                if top >= 30 and top >= 3 * second:
                    return {ranked[0]}, "surname (dominant)"
            return ids, ("surname" if ids else "")
        if n in self.full:
            return self.full[n], "full"
        if len(toks) >= 2 and all(len(t) <= 2 for t in toks[:-1]) and len(toks[-1]) >= 3:
            # "J. S. Bach", "W.A. Mozart", "JS Bach"
            first = "".join(toks[:-1])
            key = " ".join(first) + " " + toks[-1]
            if key in self.initials:
                return self.initials[key], "initials"
        # Expanded abbreviations, honorifics dropped, then any composer whose
        # full name the given names fit ("J. Lincoln Hall" = Joseph Lincoln Hall).
        q = [ABBREV.get(t, t) for t in toks if t not in HONORIFICS]
        if len(q) >= 2 and len(q[-1]) >= 3:
            if " ".join(q) in self.full:
                return self.full[" ".join(q)], "full (expanded)"
            ids = {pid for pid, g in self.given.get(q[-1], []) if given_ok(q[:-1], g)}
            if ids:
                return ids, "given names fit"
        return set(), ""

    def died(self, pid):
        p = self.people[pid]
        if p["died"] is not None:
            return p["died"]
        if p["born"] is not None and p["born"] < 1840:
            return p["born"] + 90  # no death date recorded, but long dead
        return None


def classify(name, comps):
    """Return (status, detail, qid, died) for one composer string.

    qid/died describe the best-known candidate (most Wikipedia sitelinks), used
    later for era and composer conditioning; status always uses the worst case.
    """
    raw = name.strip()
    if not raw or raw in ("NA", "?", "Composer"):
        return "unknown", "", "", ""
    m = YEARS.search(raw)
    if m:
        died = int(m.group(2))
        return ("safe" if died < SAFE_DIED else "eu_only" if died < PD_DIED else "no"), f"dates {died}", "", died
    if TRAD.search(raw):
        return "trad", "marker", "", ""
    cleaned = PREFIX.sub("", raw)
    cleaned = re.split(r"[;/,]| and | & | arr\.? | transcribed", cleaned, maxsplit=1)[0]
    ids, how = comps.lookup(cleaned)
    if not ids:
        return "unknown", "no match", "", ""
    deaths = [comps.died(i) for i in ids]
    best = max(ids, key=lambda i: comps.people[i]["links"])
    if any(d is None or d >= PD_DIED for d in deaths):
        return "no", f"{how}: {len(ids)} candidates, some in copyright", best, comps.died(best) or ""
    worst = max(deaths)
    return ("safe" if worst < SAFE_DIED else "eu_only"), f"{how}: {len(ids)} candidates, died by {worst}", \
        best, comps.died(best)


def split_arranger(s):
    """(text before an arrangement marker, named arranger or None)."""
    m = ARR.search(s)
    if not m:
        return s, None
    rest = re.sub(r"^[\s.:,;()\-]*(by|von|de|di|par)?[\s.:]*", "", s[m.end():], flags=re.I).strip()
    if not rest or not rest[0].isalpha() or rest.lower().startswith(("for ", "pour ", "für ", "fur ", "of ")):
        return s[:m.start()], None
    return s[:m.start()], rest


def classify_row(name, title, genres, classify_cached):
    """classify() plus the score-level checks: media titles, modern genres,
    lyricist-only credits and named arrangers."""
    if MEDIA.search(title) or MEDIA.search(name):
        return "no", "media/franchise/jazz title", "", ""
    if set(genres.split("-")) & MODERN_GENRES:
        return "no", "modern genre", "", ""
    if WORDS.search(name):
        m = MUSIC.search(name)
        if not m:
            return "unknown", "lyricist only", "", ""
        name = name[m.end():]
    for text in (title, name):
        base, arr = split_arranger(text)
        if arr is not None and classify_cached(arr)[0] != "safe":
            return "no", "named arranger not verifiably out of copyright", "", ""
    base, arr = split_arranger(name)
    base = base.strip(" ;,/-(")
    status = classify_cached(base or arr or name)
    if status[0] == "trad" and TRAD_MEDIA.search(title):
        return "no", "trad + theme", "", ""
    return status


def composer_string(r):
    for key in ("composer_name", "artist_name"):
        v = r[key].strip()
        if v and v != "NA" and not v.lower().startswith(("misc", "user")):
            return v
    t = r["title"]
    return t.rsplit(" - ", 1)[1] if " - " in t else ""


def main(pdmx_csv, composers_json, out_csv, summary_json):
    csv.field_size_limit(10**9)
    comps = Composers(json.load(open(composers_json)))
    cache = {}

    def cached(name):
        if name not in cache:
            cache[name] = classify(name, comps)
        return cache[name]
    counts, tokens = Counter(), Counter()
    piano_counts, piano_tokens = Counter(), Counter()
    top = defaultdict(Counter)
    with open(pdmx_csv) as f, open(out_csv, "w", newline="") as g:
        w = csv.writer(g)
        w.writerow(["mxl", "status", "composer", "detail", "qid", "died", "piano", "keyboard", "parts", "genres",
                    "n_tokens", "metadata", "title"])
        for r in csv.DictReader(f):
            if r["subset:no_license_conflict"] != "True" or r["subset:deduplicated"] != "True":
                continue
            name = composer_string(r)
            status, detail, qid, died = classify_row(name, r["title"], r["genres"], cached)
            tracks = r["tracks"].split("-")
            piano = set(tracks) == {"0"}
            keyboard = set(tracks) <= KEYBOARD_PROGRAMS and len(tracks) <= 2
            n = int(r["n_tokens"] or 0)
            counts[status] += 1
            tokens[status] += n
            if piano:
                piano_counts[status] += 1
                piano_tokens[status] += n
            top[status][name] += 1
            w.writerow([r["mxl"], status, name, detail, qid, died, int(piano), int(keyboard), len(tracks), r["genres"],
                        n, r["metadata"], r["title"][:120]])
    summary = {
        "rule": f"safe = composer died before {SAFE_DIED}; eu_only = died {SAFE_DIED}-{PD_DIED - 1}; "
                "scores from PDMX no_license_conflict + deduplicated subsets",
        "pieces": dict(counts), "pdmx_tokens": dict(tokens),
        "piano_pieces": dict(piano_counts), "piano_pdmx_tokens": dict(piano_tokens),
        "top_composers": {k: v.most_common(40) for k, v in top.items() if k in ("safe", "eu_only", "trad")},
        "top_rejected": top["no"].most_common(40),
    }
    json.dump(summary, open(summary_json, "w"), indent=1, ensure_ascii=False)
    for k in ("safe", "eu_only", "trad", "no", "unknown"):
        print(f"{k:8s} {counts[k]:6d} pieces {tokens[k] / 1e6:6.1f}M tokens | "
              f"piano {piano_counts[k]:6d} {piano_tokens[k] / 1e6:5.1f}M")


if __name__ == "__main__":
    main(*sys.argv[1:5])
