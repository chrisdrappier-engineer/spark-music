"""Look up release years and artist origins for the Harmonix Set on MusicBrainz.

Usage (from the repo root):
    python3 -I tools/probe_musicbrainz.py data/raw/harmonix/x/harmonixset-main/dataset/metadata.csv \
        data/raw/musicbrainz data/musicbrainz_summary.json

Only MusicBrainz *core* data is used (CC0): recordings, release dates,
artists and areas. Tags, genres and ratings are supplementary data under
CC BY-NC-SA, so they are never requested.

Per-track results (titles, artists) go to <cache_dir>/tracks.csv, which is
gitignored. Only aggregates go to the summary JSON.

The API allows about one request per second; responses are cached on disk,
so a rerun costs nothing.
"""
import csv
import hashlib
import json
import os
import re
import statistics
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

API = "https://musicbrainz.org/ws/2/"
UA = "spark-music-probe/0.1 (research script)"
GAP = 1.1  # seconds between network requests
MIN_SCORE = 90

_last = [0.0]


def fetch(cache, path, params):
    params = dict(params, fmt="json")
    url = API + path + "?" + urllib.parse.urlencode(params)
    key = hashlib.sha1(url.encode()).hexdigest()
    f = os.path.join(cache, key[:2], key + ".json")
    if os.path.exists(f):
        with open(f) as fh:
            return json.load(fh)
    for attempt in range(6):
        wait = _last[0] + GAP - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.monotonic()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                data = json.load(r)
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                data = None
                break
            if e.code in (429, 500, 502, 503, 504):
                time.sleep(2 ** attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(2 ** attempt)
    else:
        raise RuntimeError("gave up on " + url)
    os.makedirs(os.path.dirname(f), exist_ok=True)
    with open(f, "w") as fh:
        json.dump(data, fh)
    return data


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\(.*?\)|\[.*?\]", " ", s)
    s = s.replace("&", " and ")
    s = re.sub(r"^the\s+", "", s.strip())
    return re.sub(r"[^a-z0-9]+", "", s)


def year(date):
    m = re.match(r"(\d{4})", date or "")
    return int(m.group(1)) if m else None


def credit_names(rec):
    return " ".join(a.get("name", "") + a.get("joinphrase", "") for a in rec.get("artist-credit", []))


def first_artist(rec):
    ac = rec.get("artist-credit") or []
    return ac[0]["artist"]["id"] if ac and "artist" in ac[0] else None


def artist_matches(want, rec):
    w = norm(want)
    names = [norm(a.get("name")) for a in rec.get("artist-credit", [])] + [norm(credit_names(rec))]
    names += [norm(a["artist"].get("name")) for a in rec.get("artist-credit", []) if "artist" in a]
    return any(n and (n == w or n in w or w in n) for n in names)


def probe(row, cache):
    out = {"file": row["File"], "genre": row["Genre"], "title": row["Title"], "artist": row["Artist"]}
    years, artist_id = [], None

    rec = fetch(cache, "recording/" + row["MusicBrainz Id"], {"inc": "artist-credits"})
    out["id_found"] = rec is not None
    if rec:
        y = year(rec.get("first-release-date"))
        out["id_year"] = y
        if y:
            years.append(y)
        artist_id = first_artist(rec)
        out["recording_mbid"] = rec.get("id", "")

    q = 'recording:"%s" AND artist:"%s"' % (
        re.sub(r'(["\\])', r"\\\1", re.sub(r"\(.*?\)", "", row["Title"]).strip()),
        re.sub(r'(["\\])', r"\\\1", row["Artist"]),
    )
    res = fetch(cache, "recording", {"query": q, "limit": 100}) or {}
    want_t = norm(row["Title"])
    hits = [
        r for r in res.get("recordings", [])
        if int(r.get("score", 0)) >= MIN_SCORE and norm(r.get("title")) == want_t and artist_matches(row["Artist"], r)
    ]
    sy = [year(r.get("first-release-date")) for r in hits]
    sy = [y for y in sy if y]
    out["search_hits"] = len(hits)
    if sy:
        out["search_year"] = min(sy)
        years.append(min(sy))
    if not artist_id and hits:
        artist_id = first_artist(hits[0])

    out["year"] = min(years) if years else None
    out["artist_mbid"] = artist_id or ""
    if artist_id:
        a = fetch(cache, "artist/" + artist_id, {}) or {}
        out["artist_country"] = a.get("country") or ""
        out["artist_area"] = (a.get("area") or {}).get("name", "")
        out["artist_begin_area"] = (a.get("begin-area") or {}).get("name", "")
        out["artist_begin"] = year((a.get("life-span") or {}).get("begin"))
        out["artist_type"] = a.get("type") or ""
    return out


def quartiles(xs):
    if len(xs) < 4:
        return sorted(xs)
    q = statistics.quantiles(xs, n=4)
    return [min(xs), round(q[0]), round(q[1]), round(q[2]), max(xs)]


def summarize(rows):
    by = defaultdict(list)
    for r in rows:
        by[r["genre"]].append(r)
    out = {
        "source": "MusicBrainz core data (CC0), looked up from Harmonix Set IDs and title/artist search",
        "year_rule": "earliest first-release year across the Harmonix ID and matching search results",
        "tracks": len(rows),
        "with_year": sum(1 for r in rows if r.get("year")),
        "id_resolved": sum(1 for r in rows if r.get("id_found")),
        "genres": {},
    }
    for g, rs in sorted(by.items(), key=lambda kv: -len(kv[1])):
        ys = [r["year"] for r in rs if r.get("year")]
        dec = Counter((y // 10) * 10 for y in ys)
        out["genres"][g] = {
            "tracks": len(rs),
            "with_year": len(ys),
            "year_quartiles": quartiles(ys),
            "decades": {str(k): v for k, v in sorted(dec.items())},
            "artist_countries": dict(Counter(r.get("artist_country") or "?" for r in rs).most_common(6)),
        }
    return out


def main(meta, cache, summary_path):
    os.makedirs(cache, exist_ok=True)
    with open(meta, newline="") as fh:
        rows = list(csv.DictReader(fh))
    results = []
    for i, row in enumerate(rows, 1):
        results.append(probe(row, cache))
        if i % 50 == 0:
            print(f"{i}/{len(rows)}", file=sys.stderr, flush=True)
    cols = ["file", "genre", "title", "artist", "year", "id_found", "id_year", "search_hits", "search_year",
            "artist_country", "artist_area", "artist_begin_area", "artist_begin", "artist_type",
            "artist_mbid", "recording_mbid"]
    with open(os.path.join(cache, "tracks.csv"), "w", newline="") as fh:
        w = csv.DictWriter(fh, cols)
        w.writeheader()
        for r in results:
            w.writerow({c: r.get(c, "") for c in cols})
    with open(summary_path, "w") as fh:
        json.dump(summarize(results), fh, indent=1)
    print(json.dumps({k: v for k, v in summarize(results).items() if k != "genres"}))


if __name__ == "__main__":
    main(*sys.argv[1:4])
