"""The provenance rules of docs/provenance-rules.md, as code.

The document is the standard; this module follows it, section by section. Keep the
two in step: a rule change bumps RULES_VERSION here and in the document.

    parse_work_page(html)          -> page facts + every file entry on the page
    file_facts(entry, page, item)  -> the facts the rules use, for one file
    judge(facts, year)             -> verdict, reason, route, licence, flags

Nothing here touches the network; it works on cached pages, so any record can be
re-judged from stored evidence (rules section 9, A1).
"""

from __future__ import annotations

import html
import re
import urllib.parse

RULES_VERSION = "2026.3"

# ------------------------------------------------------------------ scope

# A file description naming an instrument, a section or parts, without "score", is a part.
PART_RE = re.compile(r"\b(parts?|piccolos?|flutes?|oboes?|english horn|cor anglais|clarinets?|bassoons?|"
                     r"horns?|trumpets?|cornets?|trombones?|tubas?|timpani|percussion|drums?|harps?|"
                     r"violins?|violas?|cellos?|violoncellos?|basses|double bass|contrabass|continuo|"
                     r"basso|organ|celesta|woodwinds?|brass|strings|piano|solo|guitar|mandolin|clarino|"
                     r"basset|vn|va|vc|cb|fl|ob|cl|bn|hn|tpt|"
                     r"soprano|alto|tenor|bass)\b", re.I)  # last line: single choir voices are parts too
NOT_MUSIC_RE = re.compile(r"title page|preface|cover|foreword|introduction|contents|index|"
                          r"commentary|critical|notes|text|libretto|lyrics|plates? \(", re.I)
MIN_PAGES, MAX_PAGES = 2, 80

# Contributor roles checked by the section 4 margin (route P) and L3 (route L).
CONTRIBUTOR_ROLES = ("Editor", "Arranger", "Transcriber", "Translator")
EDITION_STATEMENT_RE = re.compile(r"(first edition|composer|urtext|see below)[\w\s().,*-]*", re.I)
# IMSLP composer periods whose composers all died before 1900 (L3, rules section 3a).
OLD_PERIODS = {"Medieval", "Renaissance", "Baroque", "Classical"}

# ------------------------------------------------------------- the calendar


def pd_last_year(year: int) -> int:
    """Latest publication year in the US public domain on 1 January of `year` (R1)."""
    return year - 96


def estimate_last_year(year: int) -> int:
    """Latest *estimated* publication year accepted: 5 years before the cutoff (R2)."""
    return pd_last_year(year) - 5


def contributor_last_death(year: int) -> int:
    """Latest death year accepted for a named contributor (section 4): life plus 70."""
    return year - 71


# ------------------------------------------------------------ text helpers

def cell_text(s: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))).strip()


def year_of(text: str) -> int | None:
    """Latest year a publication statement names: '1911', 'n.d.(ca.1918)', '1926-27'.
    None when undated or only bounded from below ('after 1950'). Plate numbers are not
    years."""
    if not text or re.search(r"\bafter\b", text, re.I):
        return None
    text = re.sub(r"\b(1[5-9]\d\d)\s*[-–]\s*(\d\d)\b(?!\d)",
                  lambda m: f"{m.group(1)} {m.group(1)[:2]}{m.group(2)}", text)
    years = [int(y) for y in re.findall(r"(?<!\d)(1[5-9]\d\d|20\d\d)(?!\d)",
                                        re.sub(r"Plates?\s[\w .,-]+", " ", text))]
    return max(years) if years else None


def is_estimate(text: str) -> bool:
    """True when the date is IMSLP's estimate, not printed on the edition (R2):
    'n.d. [1888]', '(ca. 1850)', 'c.1900', '1890?'."""
    return bool(re.search(r"n\.\s?d\.|\bca\.?\s*\d|\bc\.\s?\d|circa|\[\s*1\d{3}|\(\s*1\d{3}|1\d{3}\s*\?",
                          text or "", re.I))


def people(cell: str) -> list[dict]:
    """Each person in a contributor cell, with birth and death years where given.
    'Hans Jorgen Messerschmidt (b. 1944)' -> born 1944, died None (living)."""
    out = []
    for n in re.split(r";|\s&\s|\sand\s|,\s(?=[A-Z][a-z]+ [A-Z])", cell or ""):
        n = n.strip()
        if not n:
            continue
        m = re.search(r"\(\s*(?:c\.|ca\.|fl\.)?\s*(\d{3,4})\s*[-–]\s*(?:c\.|ca\.)?\s*(\d{4})\s*\)", n)
        b = re.search(r"\(\s*b\.\s*(\d{4})\s*\)", n)
        name = re.sub(r"\(.*?\)|\s-\sContact.*$|,\s*(German|English|French|Italian|Russian)\s+text.*$", "",
                      n).strip(" ,")
        out.append({"name": name, "born": int(m.group(1)) if m else (int(b.group(1)) if b else None),
                    "died": int(m.group(2)) if m else None})
    return out


def name_key(name: str) -> set[str]:
    """Lower-case name words of 3+ letters, for loose matching ('Pierre Gouin')."""
    return {w for w in re.findall(r"[^\W\d_]{3,}", (name or "").lower())}


# ------------------------------------------------------------ page parsing

def edition_info(table: str) -> dict:
    """The rows of one `we_edition_info` table: {'Editor': ..., 'Publisher Info': ...}."""
    out = {}
    for th, td in re.findall(r"<th>(.*?)</th>\s*<td>(.*?)</td>\s*</tr>", table, re.S):
        out[cell_text(th).replace("Pub lisher . Info.", "Publisher Info").replace(
            "Publisher. Info.", "Publisher Info")] = cell_text(td)
    return out


# '... ⇩ - Pwesenauer PDF typeset by Unknown Pwesenauer (2011/3/11)': the uploader is
# named before "PDF" and again before the date; between them, the maker's role or name.
MADE_RE = re.compile(r"⇩\s*-\s*(.+?)\s+PDF\s+(\w+)\s+by\s+(.*?)\s*\1\s*\(\s*(\d{4}/\d{1,2}/\d{1,2})\s*\)")


def parse_work_page(page: str) -> dict:
    """Page facts and every file entry on a rendered IMSLP work page."""
    rev = re.search(r'"wgCurRevisionId":\s*(\d+)', page)
    text = cell_text(page[page.find("General Information"):]) if "General Information" in page else ""

    def gi(label: str, until: str) -> str | None:
        m = re.search(re.escape(label) + r"\s+(.*?)\s+(?:" + until + ")", text)
        return m.group(1).strip() if m else None

    info = {
        "revision": int(rev.group(1)) if rev else None,
        "first_publication": gi("First Publication", r"Genre Categories|Language|Dedication|Composer Time"),
        "period": (gi("Comp. Period", r"Piece Style|Instrumentation|Retrieved") or "").split(" ")[0] or None,
        "librettist": gi("Librettist", r"Language|Dedication|Composer Time|First Pub"),
    }
    files, pending = [], []
    pat = re.compile(r'id="IMSLP(\d+)"|<table class="we_edition_info')
    for m in pat.finditer(page):
        if m.group(1):
            head = page[m.end(): m.end() + 4000]
            fn = re.search(r'href="/wiki/File:([^"]+)"', head)
            text_ = cell_text(head.split(">", 1)[1] if ">" in head else head)  # past the opening tag
            desc = re.split(r"\s\*\s#|\s#\d", text_)[0].strip()
            pp = re.search(r"(\d+) pp\.", text_)
            made = MADE_RE.search(text_)
            pending.append({"imslp": int(m.group(1)), "desc": desc[:120],
                            "file": urllib.parse.unquote(fn.group(1)).replace(" ", "_") if fn else None,
                            "pages": int(pp.group(1)) if pp else None,
                            "made": {"how": made.group(2), "by": made.group(3), "uploader": made.group(1),
                                     "date": made.group(4)} if made else None})
        else:
            end = page.find("</table>", m.end())
            end = page.find("</table>", end + 8) if "<table" in page[m.end(): end] else end
            ed = edition_info(page[m.start(): end + 8])
            for p in pending:
                p["edition"] = ed
            files += pending
            pending = []
    for p in pending:
        p["edition"] = {}
    info["files"] = files + pending
    return info


# ------------------------------------------------------------------- facts

def licence_of(tag: str) -> tuple[str, str | None]:
    """IMSLP's copyright tag -> (kind, licence). kind: 'pd', 'pd-flagged', 'open',
    'other', 'none'. Licence names the route L subset: cc0, cc-by, cc-by-sa."""
    t = re.sub(r"\s*\[.*$", "", (tag or "").replace("\xa0", " ")).strip()
    if not t:
        return "none", None
    if t == "Public Domain (dedicated)":
        return "open", "cc0"
    if t.startswith("Public Domain"):
        return ("pd-flagged", None) if "Non-PD" in t else ("pd", None)
    if t == "Creative Commons Zero 1.0":
        return "open", "cc0"
    if re.fullmatch(r"Creative Commons Attribution [34]\.0", t):
        return "open", "cc-by"
    if re.fullmatch(r"Creative Commons Attribution-ShareAlike [34]\.0", t):
        return "open", "cc-by-sa"
    return "other", None


def file_facts(f: dict, page: dict, creator: list[str]) -> dict:
    """Every fact a rule uses, for one file entry (rules section 8, `facts`)."""
    e = f.get("edition") or {}
    pub = e.get("Publisher Info", "")
    kind, licence = licence_of(e.get("Copyright", ""))
    contributors = {}
    for role in CONTRIBUTOR_ROLES:
        cell = e.get(role)
        if not cell or EDITION_STATEMENT_RE.fullmatch(cell) or (
                not re.search(r"\d{4}", cell) and re.search(r"edition|reprint|revised", cell, re.I)):
            continue  # an edition statement, not a person
        contributors[role] = people(cell)
    reprint = e.get("Reprinted")
    return {
        "desc": f.get("desc") or "",
        "file": f.get("file"),
        "pages": f.get("pages"),
        "publisher_info": pub,
        "edition_year": year_of(pub),
        "edition_estimated": is_estimate(pub),
        "manuscript": bool(re.search(r"manuscript|holograph|autograph", pub, re.I)),
        "reprint": None if not reprint else {"text": reprint, "year": year_of(reprint),
                                             "estimated": is_estimate(reprint)},
        "copyright_tag": re.sub(r"\s*\[.*$", "", e.get("Copyright", "").replace("\xa0", " ")).strip(),
        "tag_kind": kind,
        "licence": licence,
        "urtext_note": "urtext" in e.get("Copyright", "").lower(),
        "contributors": contributors,
        "composer": creator[0] if creator else None,
        "period": page.get("period"),
        "first_publication": page.get("first_publication"),
        "first_publication_year": year_of(page.get("first_publication") or ""),
        "librettist": page.get("librettist"),
        "made": f.get("made"),
    }


# ------------------------------------------------------------------- rules

def _scope(x: dict) -> str | None:
    """Scope reasons (not about copyright), section 8."""
    if not x["file"] or not x["file"].lower().endswith(".pdf"):
        return "not-pdf"
    if not x["pages"] or x["pages"] < MIN_PAGES or x["pages"] > MAX_PAGES:
        return "page-count"
    if NOT_MUSIC_RE.search(x["desc"]):
        return "front-matter"
    if PART_RE.search(re.sub(r"\([^)]*\)", " ", x["desc"])) and not re.search(r"score", x["desc"], re.I):
        return "instrument-part"
    return None


def _date_check(y: int | None, estimated: bool, year: int, undated: str) -> tuple[str, str] | None:
    """R1/R2 on one date: None if it passes, else (verdict, reason)."""
    if y is None:
        return "hold", undated
    if y > pd_last_year(year):
        return "reject", "edition-after-cutoff"
    if estimated and y > estimate_last_year(year):
        return "hold", "estimated-date-near-cutoff"
    return None


def _lifeplus70(x: dict, year: int) -> str:
    """Section 6 flag: everyone named died by year-71 ('likely'), someone later ('no'),
    or dates missing ('unknown'). The composer counts as long dead when IMSLP files
    them under a pre-1900 period; otherwise their dates aren't on the work page."""
    deaths = [p["died"] for ps in x["contributors"].values() for p in ps]
    if any(d is not None and d > contributor_last_death(year) for d in deaths):
        return "no"
    if x["period"] not in OLD_PERIODS or any(d is None for d in deaths):
        return "unknown"
    return "likely"


def _route_p(x: dict, year: int) -> dict:
    hit = _date_check(x["edition_year"], x["edition_estimated"], year, "edition-undated")
    if hit:
        return {"verdict": hit[0], "reason": hit[1]}
    rp = x["reprint"]
    if rp:
        if rp["year"] is None:
            return {"verdict": "hold", "reason": "reprint-undated"}
        if rp["year"] > pd_last_year(year):
            return {"verdict": "hold", "reason": "reprint-after-cutoff"}
        if rp["estimated"] and rp["year"] > estimate_last_year(year):
            return {"verdict": "hold", "reason": "estimated-date-near-cutoff"}
    for ps in x["contributors"].values():
        for p in ps:
            if p["died"] is None:
                return {"verdict": "reject", "reason": "contributor-dates-unknown"}
            if p["died"] > contributor_last_death(year):
                return {"verdict": "reject", "reason": "contributor-after-1955"}
    return {"verdict": "accept", "reason": "ok", "lifeplus70": _lifeplus70(x, year)}


ROLE_FIELD = {"editor": "Editor", "arranger": "Arranger", "transcriber": "Transcriber",
              "translator": "Translator"}


def _licensor(x: dict) -> tuple[str | None, str | None, str | None]:
    """L2: (licensor name, their role, evidence) when IMSLP ties the uploader to the
    work, else (None, None, why not)."""
    made = x["made"]
    if not made:
        return None, None, "no file entry naming who made the file"
    by = made["by"].strip().lower()
    ev = f"IMSLP file entry: PDF {made['how']} by {made['by']}, uploaded by {made['uploader']} on {made['date']}"
    if by == "composer":
        return x["composer"], "composer", ev
    if by in ROLE_FIELD:
        ps = x["contributors"].get(ROLE_FIELD[by])
        if ps:
            return ps[0]["name"], by, ev
        pub = x["publisher_info"]
        if pub and not re.search(r"\d|:", pub.split(",")[0]):
            return pub.split(",")[0].strip(), by, ev + "; name from Publisher Info"
        return None, None, f"file says {by}, but the edition names no {by}"
    # A name, or "Unknown": the maker or the uploader must be one of the people the
    # edition credits (contributors, or a person named as publisher, as composers who
    # publish their own work are). The uploader's user name counts when it contains a
    # credited person's name ('Pwesenauer' for Peter WesenAuer).
    named = [p["name"] for ps in x["contributors"].values() for p in ps]
    pub = x["publisher_info"].split(",")[0].strip()
    if pub and not re.search(r"\d|:", pub):
        named.append(pub)
    user = re.sub(r"[^a-z]", "", made["uploader"].lower())
    surname = name_key((x["composer"] or "").split(",")[0])
    # The composer counts only when the maker is named in full ('Mark Alburger' for
    # 'Alburger, Mark'); a user name merely containing a famous surname proves nothing.
    whole = name_key(x["composer"] or "")
    if by != "unknown" and whole and whole <= name_key(made["by"]):
        return x["composer"], "composer", ev
    for n in named:
        k = name_key(n)
        if not k:
            continue
        if (by != "unknown" and k <= name_key(made["by"])) or any(len(w) >= 4 and w in user for w in k):
            role = "composer" if surname and surname <= k else "editor"
            return n, role, ev
    return None, None, f"maker '{made['by']}' / uploader '{made['uploader']}' is not a credited person"


def _underlying_free(x: dict, year: int, licensor: str | None) -> str | None:
    """L3: None if the music under the licensed edition is free, else why not."""
    lk = name_key(licensor or "")
    surname = name_key((x["composer"] or "").split(",")[0])  # IMSLP writes 'Surname, Given'
    if not (surname and surname <= lk):  # the composer is not the licensor
        fp = x["first_publication_year"]
        published_free = fp is not None and fp <= (
            estimate_last_year(year) if is_estimate(x["first_publication"] or "") else pd_last_year(year))
        if not published_free and x["period"] not in OLD_PERIODS:
            return "composer's music not shown to be free"
    for role in ("Arranger", "Transcriber", "Translator"):
        for p in x["contributors"].get(role, []):
            if lk and name_key(p["name"]) & lk:
                continue  # the licensor's own contribution
            if p["died"] is None or p["died"] >= 1900:
                return f"{role.lower()} {p['name']} not shown to be free"
    return None


def _route_l(x: dict, year: int) -> dict:
    licensor, role, evidence = _licensor(x)
    base = {"route": "L", "licence": x["licence"], "licensor": licensor, "licence_evidence": evidence}
    if not licensor:
        return {**base, "verdict": "hold", "reason": "licensor-unverified"}
    why = _underlying_free(x, year, licensor)
    if why:
        return {**base, "verdict": "hold", "reason": "underlying-music-unclear", "note": why}
    return {**base, "verdict": "accept", "reason": "ok"}


def judge(x: dict, year: int) -> dict:
    """One file's verdict under rules RULES_VERSION, judged as of 1 January `year`."""
    scope = _scope(x)
    if scope:
        return {"verdict": "reject", "reason": scope, "route": None}
    if x["manuscript"]:
        return {"verdict": "reject", "reason": "manuscript", "route": None}
    kind = x["tag_kind"]
    if kind == "pd":
        if not x["publisher_info"]:
            return {"verdict": "hold", "reason": "edition-undated", "route": "P"}
        return {"route": "P", **_route_p(x, year)}
    if kind == "open":
        return _route_l(x, year)
    if kind == "other":
        return {"verdict": "reject", "reason": "licence-not-allowed", "route": None}
    return {"verdict": "reject", "reason": "not-public-domain-on-imslp", "route": None}
