"""Fetch Mutopia MIDI files (PD and CC BY pieces only) into data/raw/mutopia/midi/<piece>/.

Usage: python3 -I tools/fetch_mutopia.py data/raw/mutopia/catalogue.json data/raw/mutopia/midi
Skips pieces already fetched; 0.3 s between requests. Downloads .mid and -mids.zip
files only (tools/scan_mutopia.py unpacks the zips safely).
"""
import json, re, sys, time, urllib.request
from pathlib import Path
cat = json.load(open(sys.argv[1])); out = Path(sys.argv[2])
BASE = "https://www.mutopiaproject.org/ftp/"
def get(u):
    req = urllib.request.Request(u, headers={"User-Agent": "spark-music-data-fetch"})
    with urllib.request.urlopen(req, timeout=60) as r:
        return r.read()
done = fail = 0
for k, v in sorted(cat.items()):
    if v["lic"] not in ("PD", "CC BY"):
        continue
    d = out / k
    if d.exists() and any(d.iterdir()):
        continue
    try:
        html = get(BASE + k + "/").decode("utf8", "replace")
        names = [n for n in re.findall(r'href="([^"?/][^"]*)"', html) if n.endswith((".mid", "-mids.zip"))]
        if not names:
            fail += 1; print("no midi", k, flush=True); continue
        d.mkdir(parents=True, exist_ok=True)
        for n in names:
            (d / Path(n).name).write_bytes(get(BASE + k + "/" + n)); time.sleep(0.3)
        done += 1
    except Exception as e:
        fail += 1; print("error", k, e, flush=True)
    time.sleep(0.3)
    if done % 100 == 0: print("done", done, "fail", fail, flush=True)
print("finished", done, fail)
