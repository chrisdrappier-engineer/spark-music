# spark-music

Short procedural music loops for the DGX Spark. Every sound comes from
[Csound](https://csound.com) synthesis or physical models: oscillators, FM,
filtered noise, and plucked, blown and bowed waveguides. Every note comes
from Euclidean rhythms and Markov or random-walk choices. No recordings,
samples, SoundFonts, MIDI files or trained music models go in. (Csound ships a
small General MIDI SoundFont; spark-music never loads it.)

This is a standalone project. It is not part of spark-voice or the Assistant.

## Layers

1. **Engine**: `compose.py` turns settings into notes. `synth.py` applies timing feel and
   pitch drift, writes a Csound score, and renders it with `orchestra.orc`, one
   output channel per part plus a stereo reverb. Then it pans, mixes and compresses.
   Voices: lead `fm | pluck | clarinet | flute | bowed`, chords
   `pad | epiano | organ | pluck`, bass `sub | acid | pluck`.
1b. **Structure** (`compose.FORMS`): a form is a list of sections. Each names
   its material (A, B, C: a 4-bar chord phrase plus a melodic motif, made once)
   and its role (intro, verse, chorus, bridge, solo, breakdown, outro: drum feel,
   energy, which parts play). Returning material comes back varied by
   `1 - repetition`. Fills and turnaround chords mark section changes, and songs
   end on the tonic. Forms: `loop` (old behaviour, `bars` long), `aaba`, `pop`,
   `jam`, `blues`, `through`.
   **These forms are hand-designed** from common Western conventions. They are
   not derived from data, and the stage→form mapping is our own assumption.
   Lena & Peterson's research codes genres' social traits, not song form.
   Don't treat this output as a training distribution without widening it first.
   `data/form_stats.json` has measured form statistics from 2,907 annotated songs
   (Billboard 1958–1991 by decade, SALAMI by class, Harmonix by genre). See
   `data/ATTRIBUTION.md`. The composer doesn't use them yet.
2. **Controls** (`settings.py`, `describe.py`): about a dozen knobs (syncopation,
   swing, tempo drift, microtonal drift, brightness, FM index, grit,
   compression, reverb…), the three voice choices, and `form`, `section_bars`,
   `repetition` (how literally motifs return) and `arc` (how much the arrangement
   builds and drops). Presets follow Lena & Peterson's genre life cycle:
   1 avant-garde, 2 scene, 3 industry, 4 traditionalist. `describe` asks
   a local LLM to set the knobs from a plain-English description.
3. **You**: each render writes stems and a MIDI file, so you can arrange and edit it in a DAW.
   Copyright only covers the parts you author yourself. Generated parts aren't protected.

## Use

```bash
sudo apt install csound           # Csound 6.18, LGPL-2.1+
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python -m spark_music stage 2 --seed 7
.venv/bin/python -m spark_music stage 3 --set key=E tempo_bpm=128 bars=16
.venv/bin/python -m spark_music stage 4 --set lead_voice=bowed chord_voice=organ
.venv/bin/python -m spark_music describe "dusty late-night blues, a bit out of tune"
.venv/bin/python -m spark_music render renders/<dir>/settings.json
.venv/bin/python -m unittest discover tests
```

Each render goes to `renders/<timestamp>-<tag>/` and contains:
`mix.wav` (stereo), `stems/*.wav` (six dry mono parts plus a stereo `reverb.wav`, all at one gain), `piece.mid`
(on the grid, with section markers, rounded to semitones; swing, drift and microtones exist only in
the audio), `sections.txt` (the song map), `settings.json` (re-renders exactly), and `reason.txt` (for `describe`).

`describe` calls an OpenAI-compatible endpoint. The default is the Spark's local vLLM
(`http://127.0.0.1:18002/v1`, `gemma-4-26b-a4b-nvfp4`). Override it with
`SPARK_MUSIC_LLM_URL` / `SPARK_MUSIC_LLM_MODEL`.

## Form statistics

```bash
# downloads go in data/raw/ (gitignored); see data/ATTRIBUTION.md for sources
python3 -I tools/extract_form_stats.py data/raw data/form_stats.json

# release years and artist countries for Harmonix tracks (MusicBrainz core data, CC0;
# ~1 request/s, cached in data/raw/musicbrainz/)
python3 -I tools/probe_musicbrainz.py data/raw/harmonix/x/harmonixset-main/dataset/metadata.csv \
    data/raw/musicbrainz data/musicbrainz_summary.json

# Wikidata genres for Billboard + Harmonix, mapped to Lena & Peterson's musics (CC0; run after the above)
python3 -I tools/probe_wikidata.py data/raw data/raw/wikidata data/wikidata_genre_summary.json
```
