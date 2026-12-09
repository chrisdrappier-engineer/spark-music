r"""Build a manifest of the fetched Mutopia MIDI files (PD and CC BY only).

Usage (from the repo root, after tools/fetch_mutopia.py):
    python3 -I tools/scan_mutopia.py data/raw/mutopia/catalogue.json data/raw/mutopia/src/ftp \
        data/raw/mutopia/midi data/raw/mutopia/unzipped data/raw/mutopia/manifest.jsonl

For every piece whose catalogue licence is PD or CC BY:
  - `-mids.zip` archives are unpacked into <unzipped>/<piece>/ with Python's
    zipfile, refusing absolute or `..` member names and non-.mid members;
  - the LilyPond sources' \header fields are read as text (composer,
    maintainer, copyright, license, mutopiainstrument, title, opus, date);
    CC BY pieces must credit the maintainer (typesetter), so those fields
    go into the manifest;
  - the pickup: LilyPond writes a pickup (\partial) at MIDI time 0 with no
    padding, so the bar grid is only known from the source. Each MIDI file is
    matched to the .ly file with its name (foo.mid or foo-2.mid <- foo.ly) and
    the files that one \includes; failing that, the whole piece's sources.
    The MIDI gets a pickup only when that text is unambiguous: no \partial
    (pickup 0), or one distinct \partial value and the text makes one MIDI
    file (one \score, or the piece has one MIDI file). Sources that change
    measure length by hand (\cadenzaOn, measurePosition, measureLength) or
    are ambiguous get pickup=None and stay out of the dataset.
Nothing downloaded is executed; .ly files are only read as text.
"""
import json
import re
import sys
import zipfile
from pathlib import Path

FIELDS = ("composer", "arranger", "mutopiacomposer", "maintainer", "copyright", "license", "mutopiainstrument",
          "instrument", "title", "mutopiatitle", "opus", "date", "source", "style", "mutopiastyle")
HEADER = re.compile(r'^\s*(' + "|".join(FIELDS) + r')\s*=\s*"((?:[^"\\]|\\.)*)"', re.M)
PARTIAL = re.compile(r"\\partial\s+(\d+)(\.*)(?:\s*\*\s*(\d+)(?:\s*/\s*(\d+))?)?")
FREE_TIME = re.compile(r"\\cadenzaOn|measurePosition|measureLength|\\partCombine.*\\partial")
DUR = {"1": 48, "2": 24, "4": 12, "8": 6, "16": 3, "32": 1.5, "64": 0.75, "breve": 96}


def partial_steps(m) -> float:
    d, dots, num, den = m.groups()
    if d not in DUR:
        return -1
    v = DUR[d]
    add = v
    for _ in dots:
        add /= 2
        v += add
    if num:
        v *= int(num) / (int(den) if den else 1)
    return v


def own_text(ly: Path, lys: dict) -> str:
    """A .ly file plus the local files it \\includes (one level deep is enough for Mutopia)."""
    text = lys[ly]
    for inc in re.findall(r'\\include\s+"([^"]+)"', text):
        p = (ly.parent / inc).resolve()
        for cand, t in lys.items():
            if cand.resolve() == p:
                text += "\n" + t
    return text


def pickup_rule(text: str, one_midi: bool):
    partials = {partial_steps(m) for m in PARTIAL.finditer(text)}
    if FREE_TIME.search(text) or -1 in partials:
        return None, "free time or odd \\partial"
    if not partials:
        return 0, "no \\partial"
    if len(partials) == 1 and one_midi:
        return partials.pop(), "single \\partial"
    return None, "several \\partial values or several MIDI files"


def unzip_safe(zp: Path, dest: Path) -> list[Path]:
    out = []
    with zipfile.ZipFile(zp) as z:
        for info in z.infolist():
            name = info.filename
            if info.is_dir():
                continue
            parts = Path(name).parts
            if name.startswith(("/", "\\")) or ".." in parts or re.match(r"^[A-Za-z]:", name):
                print(f"  refused zip member {name!r} in {zp}", file=sys.stderr)
                continue
            if not name.lower().endswith((".mid", ".midi")):
                continue
            target = dest / Path(name).name
            if info.file_size > 20_000_000:
                continue
            dest.mkdir(parents=True, exist_ok=True)
            target.write_bytes(z.read(info))
            out.append(target)
    return out


def track_info(path: Path) -> list[dict]:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from spark_music.midi import read_smf
    try:
        _, tracks = read_smf(path.read_bytes())
    except Exception as e:
        return [{"error": str(e)}]
    return [{"name": t["name"], "program": t["program"], "notes": len(t["notes"])} for t in tracks if t["notes"]]


def main(catalogue, src_root, midi_root, unzip_root, out_path):
    cat = json.load(open(catalogue))
    src_root, midi_root, unzip_root = Path(src_root), Path(midi_root), Path(unzip_root)
    n_out = 0
    with open(out_path, "w") as out:
        for key, entry in sorted(cat.items()):
            if entry.get("lic") not in ("PD", "CC BY"):
                continue
            d = midi_root / key
            if not d.is_dir():
                continue
            mids = sorted(d.glob("*.mid"))
            for zp in sorted(d.glob("*-mids.zip")):
                mids += sorted(unzip_safe(zp, unzip_root / key))
            if not mids:
                continue
            lys = {}
            for ly in sorted((src_root / key).rglob("*.ly")):
                try:
                    lys[ly] = ly.read_text(errors="replace")
                except OSError:
                    pass
            text = "\n".join(lys.values())
            hdr: dict[str, list[str]] = {}
            for k, v in HEADER.findall(text):
                if v not in hdr.setdefault(k, []):
                    hdr[k].append(v)
            by_stem = {ly.stem: ly for ly in lys}
            for m in mids:
                stem = m.stem
                own = by_stem.get(stem) or by_stem.get(re.sub(r"-\d+$", "", stem))
                if own is not None:
                    src = own_text(own, lys)
                    one_midi = len(re.findall(r"\\score\s*\{", src)) <= 1 or len(mids) == 1
                    where = "own .ly"
                else:
                    src, one_midi, where = text, len(mids) == 1, "all sources"
                pickup, why = pickup_rule(src, one_midi)
                why += f" ({where})"
                rec = {"piece": key, "midi": str(m), "licence": entry["lic"],
                       "catalogue": {k: entry.get(k) for k in ("title", "mutopiatitle", "mutopiacomposer",
                                                               "mutopiainstrument", "date", "copyright")},
                       "header": {k: v[:4] for k, v in hdr.items()},
                       "pickup": pickup, "pickup_rule": why, "midi_files_in_piece": len(mids),
                       "tracks": track_info(m)}
                out.write(json.dumps(rec, ensure_ascii=False) + "\n")
                n_out += 1
    print(f"{n_out} MIDI files", file=sys.stderr)


if __name__ == "__main__":
    main(*sys.argv[1:6])
