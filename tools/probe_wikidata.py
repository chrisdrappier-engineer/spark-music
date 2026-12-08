"""Attach Wikidata genres to Billboard and Harmonix songs, and map them to
Lena & Peterson's 60 musics.

Usage (from the repo root, after tools/probe_musicbrainz.py):
    python3 -I tools/probe_wikidata.py data/raw data/raw/wikidata data/wikidata_genre_summary.json

Wikidata's structured data is CC0. Song-level genres are used where Wikidata
has them; otherwise the performing artist's genres stand in. Artist genres
span a whole career (Johnny Cash's 1958 single picks up "outlaw country"), so
the summary also counts song-level matches on their own.

Artists are found by MusicBrainz artist ID (Harmonix) or by English label or
alias among items that carry a MusicBrainz artist ID (Billboard), taking the
best-known item when a name is ambiguous.

Per-song rows go to <cache_dir>/tracks.csv (gitignored); only aggregates go
to the summary JSON.
"""
import csv
import glob
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

ENDPOINT = "https://query.wikidata.org/sparql"
UA = "spark-music-probe/0.1 (research script)"
GAP = 1.0
_last = [0.0]

# Wikidata genre label (lowercase) -> Lena & Peterson music. Labels not listed
# here are kept as genres but don't count toward any of the 60.
GENRE_TO_MUSIC = {
    "bebop": "BeBop Jazz", "hard bop": "Hard Bop", "cool jazz": "Cool Jazz", "free jazz": "Free Jazz",
    "jazz fusion": "Jazz Fusion", "swing music": "Swing", "dixieland": "New Orleans Jazz",
    "new orleans jazz": "New Orleans Jazz", "chicago jazz": "Chicago Jazz",
    "bluegrass music": "Bluegrass", "honky-tonk": "Honky Tonk", "western swing": "Western Swing",
    "nashville sound": "Nashville Sound", "outlaw country": "Outlaw Country",
    "alternative country": "Alternative Country", "country boogie": "Country Boogie",
    "hillbilly music": "Hillbilly", "old-time music": "Hillbilly", "western music": "Movie Cowboy",
    "rock and roll": "Rock-n-Roll", "rockabilly": "Rockabilly", "psychedelic rock": "Psychedelic Rock",
    "folk rock": "Folk Rock", "punk rock": "Punk Rock", "grunge": "Grunge Rock", "garage rock": "Garage",
    "american folk music revival": "Folk Revival", "folk music revival": "Folk Revival",
    "heavy metal": "Heavy Metal", "thrash metal": "Thrash Metal", "death metal": "Death Metal",
    "black metal": "Black Metal", "grindcore": "Grindcore", "nu metal": "Nu Metal",
    "old-school hip hop": "Old-School Rap", "golden age hip hop": "Old-School Rap",
    "conscious hip hop": "Conscious Rap", "political hip hop": "Conscious Rap",
    "comedy hip hop": "Humor Rap", "comedy rap": "Humor Rap",
    "east coast hip hop": "East Coast Gangsta Rap", "west coast hip hop": "West Coast Gangsta Rap",
    "g-funk": "West Coast Gangsta Rap", "gangsta rap": "Gangsta Rap (coast unknown)",
    "new jack swing": "New Jack Swing",
    "soul music": "Soul", "funk": "Funk", "disco": "Disco", "doo-wop": "DooWop",
    "jump blues": "Jump Blues", "delta blues": "Delta Blues", "chicago blues": "Urban Blues",
    "electric blues": "Urban Blues",
    "house music": "House", "techno": "Techno", "jungle": "Jungle", "uk garage": "Garage",
    "reggae": "Reggae", "soca music": "Soca", "tango": "Tango", "salsa music": "Salsa",
    "contemporary christian music": "Contemporary Christian", "christian rock": "Contemporary Christian",
    "urban contemporary gospel": "Contemporary Gospel", "southern gospel": "Southern Gospel",
    "gospel music": "Gospel", "polka": "Polka (city unknown)",
}

GENRE_TO_MUSIC.update({
    "soul": "Soul", "psychedelic soul": "Soul", "southern soul": "Soul", "traditional heavy metal": "Heavy Metal",
    "big band": "Swing", "hardcore punk": "Punk Rock", "drum and bass": "Jungle",
})


def gnorm(label):
    """Normalize a genre label: lowercase, 'hip-hop' -> 'hip hop', drop a trailing ' music'."""
    g = label.lower().replace("hip-hop", "hip hop").strip()
    return re.sub(r"\s+music$", "", g)


GENRE_TO_MUSIC = {gnorm(k): v for k, v in GENRE_TO_MUSIC.items()}

SPLIT = re.compile(r"\s+(?:&|and|with|featuring|feat\.?|ft\.?|vs\.?|duet with)\s+|\s*/\s*|,\s+", re.I)


def sparql(cache, query):
    key = hashlib.sha1(query.encode()).hexdigest()
    f = os.path.join(cache, "q", key[:2], key + ".json")
    if os.path.exists(f):
        with open(f) as fh:
            return json.load(fh)
    body = urllib.parse.urlencode({"query": query, "format": "json"}).encode()
    for attempt in range(6):
        wait = _last[0] + GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
        try:
            req = urllib.request.Request(ENDPOINT, data=body, headers={
                "User-Agent": UA, "Accept": "application/sparql-results+json",
                "Content-Type": "application/x-www-form-urlencoded"})
            with urllib.request.urlopen(req, timeout=90) as r:
                data = json.load(r)["results"]["bindings"]
            break
        except urllib.error.HTTPError as e:
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(int(e.headers.get("Retry-After") or 2 ** (attempt + 1)))
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(2 ** (attempt + 1))
    else:
        raise RuntimeError("gave up on a query")
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f, "w") as fh:
        json.dump(data, fh)
    return data


def lit(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def qid(uri):
    return uri.rsplit("/", 1)[-1]


def batches(xs, n):
    xs = list(xs)
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


# ------------------------------------------------------------------ inputs

def billboard_songs(raw):
    idx = {}
    for r in csv.DictReader(open(f"{raw}/billboard/index.csv", encoding="utf-8")):
        if r["title"]:
            idx[r["id"].zfill(4)] = (int(r["chart_date"][:4]), r["title"], r["artist"])
    have = {os.path.basename(os.path.dirname(p))
            for p in glob.glob(f"{raw}/billboard/x/McGill-Billboard/*/salami_chords.txt")}
    songs = {}
    for sid, (y, t, a) in idx.items():
        if sid in have:
            k = (t, a)
            if k not in songs or y < songs[k]["year"]:
                songs[k] = {"source": "billboard", "id": sid, "title": t, "artist": a, "year": y,
                            "group": f"{(y // 10) * 10}s"}
    return list(songs.values())


def harmonix_songs(raw):
    out = []
    for r in csv.DictReader(open(f"{raw}/musicbrainz/tracks.csv", encoding="utf-8")):
        out.append({"source": "harmonix", "id": r["file"], "title": r["title"], "artist": r["artist"],
                    "year": int(r["year"]) if r["year"] else None, "group": r["genre"],
                    "artist_mbid": r.get("artist_mbid", ""), "recording_mbid": r.get("recording_mbid", "")})
    return out


# ------------------------------------------------------------------ lookups

def artists_by_mbid(cache, mbids):
    found = {}
    for b in batches(sorted(mbids), 150):
        q = "SELECT ?mb ?a WHERE { VALUES ?mb { %s } ?a wdt:P434 ?mb . }" % " ".join(lit(m) for m in b)
        for row in sparql(cache, q):
            found.setdefault(row["mb"]["value"], qid(row["a"]["value"]))
    return found


def artists_by_name(cache, names):
    best = {}
    for b in batches(sorted(names), 60):
        q = """SELECT ?name ?a ?sl WHERE {
  VALUES ?name { %s }
  ?a rdfs:label|skos:altLabel ?name ; wdt:P434 ?mb ; wikibase:sitelinks ?sl .
}""" % " ".join(lit(n) + "@en" for n in b)
        for row in sparql(cache, q):
            n, a, sl = row["name"]["value"], qid(row["a"]["value"]), int(row["sl"]["value"])
            if n not in best or sl > best[n][1]:
                best[n] = (a, sl)
    return {n: a for n, (a, _) in best.items()}


def genres_of(cache, qids):
    out = defaultdict(set)
    for b in batches(sorted(qids), 150):
        q = """SELECT ?a ?gl WHERE {
  VALUES ?a { %s } ?a wdt:P136 ?g . ?g rdfs:label ?gl . FILTER(LANG(?gl) = "en")
}""" % " ".join("wd:" + x for x in b)
        for row in sparql(cache, q):
            out[qid(row["a"]["value"])].add(row["gl"]["value"])
    return out


def song_genres_by_title(cache, pairs):
    """pairs: set of (artist_qid, title) -> genres of a song item with that performer and label."""
    out = defaultdict(set)
    for b in batches(sorted(pairs), 60):
        vals = " ".join("(wd:%s %s@en)" % (a, lit(t)) for a, t in b)
        q = """SELECT ?a ?t ?gl WHERE {
  VALUES (?a ?t) { %s }
  ?s wdt:P175 ?a ; rdfs:label ?t ; wdt:P136 ?g . ?g rdfs:label ?gl . FILTER(LANG(?gl) = "en")
}""" % vals
        for row in sparql(cache, q):
            out[(qid(row["a"]["value"]), row["t"]["value"])].add(row["gl"]["value"])
    return out


def song_genres_by_recording(cache, rids):
    out = defaultdict(set)
    for b in batches(sorted(rids), 150):
        q = """SELECT ?r ?gl WHERE {
  VALUES ?r { %s } ?s wdt:P4404 ?r ; wdt:P136 ?g . ?g rdfs:label ?gl . FILTER(LANG(?gl) = "en")
}""" % " ".join(lit(r) for r in b)
        for row in sparql(cache, q):
            out[row["r"]["value"]].add(row["gl"]["value"])
    return out


def clean_title(t):
    return re.sub(r"\s*\(.*?\)\s*", " ", t).strip()


# ------------------------------------------------------------------ main

def main(raw, cache, summary_path):
    os.makedirs(cache, exist_ok=True)
    songs = billboard_songs(raw) + harmonix_songs(raw)
    print(f"{len(songs)} songs", file=sys.stderr)

    by_mbid = artists_by_mbid(cache, {s["artist_mbid"] for s in songs if s.get("artist_mbid")})
    names = set()
    for s in songs:
        if s["source"] == "billboard" or not by_mbid.get(s.get("artist_mbid")):
            names.add(s["artist"])
            names.update(p.strip() for p in SPLIT.split(s["artist"]) if p.strip())
    by_name = artists_by_name(cache, names)
    print(f"artists: {len(by_mbid)} by MBID, {len(by_name)} names matched", file=sys.stderr)

    for s in songs:
        a = by_mbid.get(s.get("artist_mbid") or "")
        if not a:
            a = by_name.get(s["artist"])
        if not a:
            for p in SPLIT.split(s["artist"]):
                a = by_name.get(p.strip())
                if a:
                    break
        s["artist_qid"] = a or ""

    a_genres = genres_of(cache, {s["artist_qid"] for s in songs if s["artist_qid"]})
    t_genres = song_genres_by_title(cache, {(s["artist_qid"], clean_title(s["title"]))
                                            for s in songs if s["artist_qid"]})
    r_genres = song_genres_by_recording(cache, {s["recording_mbid"] for s in songs if s.get("recording_mbid")})

    for s in songs:
        sg = set(r_genres.get(s.get("recording_mbid") or "", set()))
        sg |= t_genres.get((s["artist_qid"], clean_title(s["title"])), set())
        ag = a_genres.get(s["artist_qid"], set())
        s["song_genres"] = sorted(sg)
        s["artist_genres"] = sorted(ag)
        s["level"] = "song" if sg else ("artist" if ag else "")
        use = sg or ag
        s["musics"] = sorted({GENRE_TO_MUSIC[gnorm(g)] for g in use if gnorm(g) in GENRE_TO_MUSIC})

    cols = ["source", "id", "group", "year", "title", "artist", "artist_qid", "level", "song_genres",
            "artist_genres", "musics"]
    with open(os.path.join(cache, "tracks.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, cols)
        w.writeheader()
        for s in songs:
            w.writerow({c: ("; ".join(s[c]) if isinstance(s.get(c), list) else s.get(c, "")) for c in cols})

    summary = {
        "source": "Wikidata (CC0): song genres (P136 on items with P4404 or P175 + title), else artist genres",
        "mapping": "Wikidata genre labels mapped to Lena & Peterson (2008) musics by tools/probe_wikidata.py",
        "sources": {},
    }
    for src in ("billboard", "harmonix"):
        rs = [s for s in songs if s["source"] == src]
        groups = defaultdict(list)
        for s in rs:
            groups[s["group"] or "(none)"].append(s)
        summary["sources"][src] = {
            "songs": len(rs),
            "artist_found": sum(1 for s in rs if s["artist_qid"]),
            "song_level_genres": sum(1 for s in rs if s["level"] == "song"),
            "artist_level_genres": sum(1 for s in rs if s["level"] == "artist"),
            "mapped_to_a_music": sum(1 for s in rs if s["musics"]),
            "musics": dict(Counter(m for s in rs for m in s["musics"]).most_common()),
            "musics_song_level": dict(Counter(m for s in rs if s["level"] == "song"
                                              for m in s["musics"]).most_common()),
            "groups": {
                g: {
                    "songs": len(gs),
                    "mapped": sum(1 for s in gs if s["musics"]),
                    "musics": dict(Counter(m for s in gs for m in s["musics"]).most_common(12)),
                    "musics_song_level": dict(Counter(m for s in gs if s["level"] == "song"
                                                      for m in s["musics"]).most_common(12)),
                    "top_genres": dict(Counter(x for s in gs for x in (s["song_genres"] or s["artist_genres"]))
                                       .most_common(12)),
                }
                for g, gs in sorted(groups.items(), key=lambda kv: (not kv[0][:1].isdigit(), kv[0]))
            },
        }
    with open(summary_path, "w") as fh:
        json.dump(summary, fh, indent=1)
    for src, d in summary["sources"].items():
        print(src, {k: v for k, v in d.items() if k not in ("groups", "musics")})


if __name__ == "__main__":
    main(*sys.argv[1:4])
