"""Fetch composers and their life dates from Wikidata (CC0), for the PDMX
copyright filter.

Usage (from the repo root):
    python3 -I tools/fetch_composers.py data/raw/wikidata/composers.json

Collects every human whose occupation is composer or songwriter (or one of a
few common kinds of composer), with birth and death years, sitelink count, and labels
and aliases in the languages PDMX uploaders mostly write in. Queries are
split by birth decade so none times out; results are cached per decade.
"""
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ENDPOINT = "https://query.wikidata.org/sparql"
UA = "spark-music-probe/0.1 (research script)"
LANGS = ("en", "de", "fr", "it", "es", "nl", "pt", "pl", "cs", "sv", "da", "ru", "hu", "ca", "la", "fi", "nb")


def sparql(query, tries=3):
    url = ENDPOINT + "?" + urllib.parse.urlencode({"query": query, "format": "json"})
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.load(r)["results"]["bindings"]
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            wait = 5 * (i + 1)
            print(f"  retry in {wait}s: {e}", file=sys.stderr)
            time.sleep(wait)
    raise RuntimeError("Wikidata query kept failing")


def occupations():
    # Matching every subclass (hundreds) makes the queries time out; nearly
    # every composer also carries plain "composer" or "songwriter".
    return ["Q36834", "Q753110"]


def decade(occ, start, end, cache: Path):
    f = cache / f"composers_{start}_{end}.json"
    if f.exists():
        return json.loads(f.read_text())
    if end - start > 1:
        try:
            return _query(occ, start, end, f)
        except RuntimeError:
            mid = (start + end) // 2
            print(f"  splitting {start}-{end}", file=sys.stderr)
            return decade(occ, start, mid, cache) + decade(occ, mid, end, cache)
    return _query(occ, start, end, f)


def _query(occ, start, end, f):
    langs = ", ".join(f'"{l}"' for l in LANGS)
    occ_values = " ".join(f"wd:{o}" for o in occ)
    q = f"""
SELECT ?p (YEAR(MIN(?b)) AS ?born) (YEAR(MAX(?d)) AS ?died) (SAMPLE(?sl) AS ?links)
       (GROUP_CONCAT(DISTINCT ?name; SEPARATOR="\\u001f") AS ?names) WHERE {{
  VALUES ?occ {{ {occ_values} }}
  ?p wdt:P106 ?occ ; wdt:P31 wd:Q5 ; wdt:P569 ?b .
  FILTER(YEAR(?b) >= {start} && YEAR(?b) < {end})
  OPTIONAL {{ ?p wdt:P570 ?d }}
  ?p wikibase:sitelinks ?sl .
  {{ ?p rdfs:label ?name }} UNION {{ ?p skos:altLabel ?name }}
  FILTER(LANG(?name) IN ({langs}))
}} GROUP BY ?p"""
    rows = sparql(q)
    out = [{"id": r["p"]["value"].rsplit("/", 1)[1],
            "born": int(r["born"]["value"]) if "born" in r else None,
            "died": int(r["died"]["value"]) if "died" in r else None,
            "links": int(r["links"]["value"]),
            "names": sorted(set(r["names"]["value"].split("\u001f")))} for r in rows]
    f.write_text(json.dumps(out))
    time.sleep(2)
    return out


def main(out_path):
    out = Path(out_path)
    cache = out.parent
    cache.mkdir(parents=True, exist_ok=True)
    occ = occupations()
    print(f"{len(occ)} occupation classes", file=sys.stderr)
    spans = [(1000, 1500)] + [(y, y + 10) for y in range(1500, 1800, 10)] + \
            [(y, y + 5) for y in range(1800, 2015, 5)]
    people = {}
    for a, b in spans:
        rows = decade(occ, a, b, cache)
        for p in rows:
            people[p["id"]] = p
        print(f"born {a}-{b}: {len(rows)}", file=sys.stderr)
    out.write_text(json.dumps(sorted(people.values(), key=lambda p: p["id"])))
    print(f"{len(people)} composers -> {out}", file=sys.stderr)


if __name__ == "__main__":
    main(sys.argv[1])
