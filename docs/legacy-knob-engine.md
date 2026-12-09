# Retired: the procedural engine (knobs)

The first version composed with Euclidean rhythms and random-walk melodies,
steered by "stage" presets and a dozen knobs. It sounded random and every
prompt sounded the same, so it is retired, and the web player no longer
offers it. The code and the CLI commands (`stage`, `describe`, `render`)
still work, and are described here for reference.

## Layers

### Engine

`compose.py` turns settings into notes. `synth.py` applies timing feel and
pitch drift, writes a Csound score, and renders it with `orchestra.orc`: one
output channel per part, plus a stereo reverb. Then it pans, mixes and
compresses.

| part | synth voices | sampled voices (`samples.py`) |
|---|---|---|
| lead | `fm`, `pluck`, `clarinet`, `flute`, `bowed` | `piano`, `guitar`, `overdrive`, `sax`, `tenor_sax`, `muted_trumpet`, `horn`, `trombone`, `violin`, `harmonica`, `vibes` |
| chords | `pad`, `epiano`, `organ`, `pluck` | `piano`, `rhodes`, `clean_guitar`, `acoustic_guitar`, `power_guitar`, `strings`, `horns`, `hammond`, `choir` (guitars strum) |
| bass | `sub`, `acid`, `pluck` | `electric`, `picked`, `upright`, `fretless` |

`drum_kit` is `synth` or a GM kit: `standard`, `room`, `power`, `electronic`,
`808`, `jazz` or `brush`. The stage presets use sampled voices, which need
the [FluidR3_GM SoundFont](rendering.md#the-fluidr3_gm-soundfont).

### Structure

A form (`compose.FORMS`) is a list of sections. Each section names:
- its **material**: A, B or C, each a 4-bar chord phrase plus a melodic
  motif, made once;
- its **role**: intro, verse, chorus, bridge, solo, breakdown or outro. The
  role sets the drum feel, the energy and which parts play.

Returning material comes back varied by `1 - repetition`. Fills and
turnaround chords mark section changes, and songs end on the tonic.

**The default form is `sampled`** (`forms.py`). It is a walk through measured
section-to-section transitions:
- section lengths come from measured bar-length histograms;
- song length comes from the measured range of sections per song.

The source is `data/form_stats.json`: aggregate statistics from 2,907
annotated songs (Billboard 1958–1991, SALAMI, Harmonix; see
[data/ATTRIBUTION.md](../data/ATTRIBUTION.md)).

The stage picks the corpus, and `form_temperature` sets how strictly it is
followed:
- **avant-garde** pools everything, flattened;
- **scene** leans on live recordings and jazz;
- **industry** leans on recent pop and 1980s charts, sharpened;
- **traditionalist** leans on 1950s–60s charts, sharpest.

That stage mapping is our reading of Lena & Peterson's Table 1
(codification), not something the data shows.

Hand-written templates remain available: `loop` (`bars` long), `aaba`,
`pop`, `jam`, `blues` and `through`.

### Controls

`settings.py` and `describe.py` hold the controls:
- about a dozen knobs: syncopation, swing, tempo drift, microtonal drift,
  brightness, FM index, grit, compression, reverb and others;
- the three voice choices;
- `form`, `form_temperature`, `section_bars`, `repetition` (how literally
  motifs return) and `arc` (how much the arrangement builds and drops).

The presets follow Lena & Peterson's genre life cycle: 1 avant-garde,
2 scene, 3 industry, 4 traditionalist. `describe` asks a local LLM to set the
knobs from a plain-English description.

### You

Each render writes stems and a MIDI file, so you can arrange and edit it in a
DAW. Copyright only covers the parts you author yourself; generated parts
aren't protected.

## Use

```bash
sudo apt install csound           # Csound 6.18, LGPL-2.1+
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m spark_music stage 2 --seed 7
.venv/bin/python -m spark_music stage 3 --set key=E tempo_bpm=128 bars=16
.venv/bin/python -m spark_music stage 4 --set lead_voice=bowed chord_voice=organ
.venv/bin/python -m spark_music describe "dusty late-night blues, a bit out of tune"
.venv/bin/python -m spark_music render renders/<dir>/settings.json
```

Each render goes to `renders/<timestamp>-<tag>/` and contains:

| file | what it holds |
|---|---|
| `mix.wav` | the stereo mix |
| `stems/*.wav` | six dry mono parts plus a stereo `reverb.wav`, all at one gain |
| `piece.mid` | the notes on the grid, with section markers, rounded to semitones (swing, drift and microtones exist only in the audio) |
| `sections.txt`, `sections.json` | the song map |
| `settings.json` | everything needed to re-render it exactly |
| `meta.json` | how it was made |
| `reason.txt` | the LLM's reasoning, for `describe` |

`describe` calls an OpenAI-compatible endpoint. The default is the Spark's
local vLLM (`http://127.0.0.1:18002/v1`, `gemma-4-26b-a4b-nvfp4`). Override
it with `SPARK_MUSIC_LLM_URL` and `SPARK_MUSIC_LLM_MODEL`.

## Form statistics

```bash
# downloads go in data/raw/ (gitignored); see data/ATTRIBUTION.md for sources
python3 -I tools/extract_form_stats.py data/raw data/form_stats.json

# release years and artist countries for Harmonix tracks (MusicBrainz core data, CC0;
# about 1 request a second, cached in data/raw/musicbrainz/)
python3 -I tools/probe_musicbrainz.py data/raw/harmonix/x/harmonixset-main/dataset/metadata.csv \
    data/raw/musicbrainz data/musicbrainz_summary.json

# Wikidata genres for Billboard + Harmonix, mapped to Lena & Peterson's musics (CC0; run after the above)
python3 -I tools/probe_wikidata.py data/raw data/raw/wikidata data/wikidata_genre_summary.json
```

See also [genre-map.md](genre-map.md) and [reading-list.md](reading-list.md),
the research behind the stage mapping.
