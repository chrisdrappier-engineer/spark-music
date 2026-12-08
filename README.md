# spark-music

Short procedural music loops for the DGX Spark. Sounds come from
[Csound](https://csound.com): synthesis and physical models (oscillators, FM,
filtered noise, plucked, blown and bowed waveguides) plus sampled instruments
from FluidR3_GM, an MIT-licensed General MIDI SoundFont (pianos, guitars,
horns, saxes, strings, organs, basses and drum kits). Every note comes from
Euclidean rhythms and Markov or random-walk choices. No copyrighted songs,
recordings or MIDI files and no trained music models go in. The rule is
clean IP, not "synthesis only".

This is a standalone project. It is not part of spark-voice or the Assistant.

## Layers

1. **Engine**: `compose.py` turns settings into notes. `synth.py` applies timing feel and
   pitch drift, writes a Csound score, and renders it with `orchestra.orc`, one
   output channel per part plus a stereo reverb. Then it pans, mixes and compresses.
   Synth voices: lead `fm | pluck | clarinet | flute | bowed`, chords
   `pad | epiano | organ | pluck`, bass `sub | acid | pluck`. Sampled voices
   (`samples.py`): lead `piano | guitar | overdrive | sax | tenor_sax |
   muted_trumpet | horn | trombone | violin | harmonica | vibes`, chords `piano |
   rhodes | clean_guitar | acoustic_guitar | power_guitar | strings | horns |
   hammond | choir` (guitars strum), bass `electric | picked | upright |
   fretless`. `drum_kit` is `synth` or a GM kit: `standard | room | power |
   electronic | 808 | jazz | brush`. The stage presets use sampled voices.
1b. **Structure** (`compose.FORMS`): a form is a list of sections. Each names
   its material (A, B, C: a 4-bar chord phrase plus a melodic motif, made once)
   and its role (intro, verse, chorus, bridge, solo, breakdown, outro: drum feel,
   energy, which parts play). Returning material comes back varied by
   `1 - repetition`. Fills and turnaround chords mark section changes, and songs
   end on the tonic.
   **The default form is `sampled`** (`forms.py`): a walk through measured
   section-to-section transitions, with section lengths drawn from measured
   bar-length histograms and song length from the measured sections-per-song
   range. The source is `data/form_stats.json`, aggregate statistics from 2,907
   annotated songs (Billboard 1958–1991, SALAMI, Harmonix; see
   `data/ATTRIBUTION.md`). Stage picks the corpus and `form_temperature` sets
   how strictly it is followed: avant-garde pools everything, flattened;
   scene leans on live recordings and jazz; industry on recent pop and 1980s
   charts, sharpened; traditionalist on 1950s–60s charts, sharpest. That
   stage mapping is our reading of Lena & Peterson's Table 1 (codification),
   not something the data shows.
   Hand-written templates remain available: `loop` (`bars` long), `aaba`,
   `pop`, `jam`, `blues`, `through`.
2. **Controls** (`settings.py`, `describe.py`): about a dozen knobs (syncopation,
   swing, tempo drift, microtonal drift, brightness, FM index, grit,
   compression, reverb…), the three voice choices, and `form`, `form_temperature`, `section_bars`,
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
.venv/bin/python -m spark_music serve --host 100.117.217.58   # web player on the tailnet, port 8770
```

The web player lists every render, newest first, with what made it (stage
preset or your prompt plus the model's reasoning), a plain-language summary
of the sound, and a clickable section timeline. It can also make new clips.
It binds to 127.0.0.1 unless `--host` is given; it has no login, so keep it on
localhost or the tailnet.

Each render goes to `renders/<timestamp>-<tag>/` and contains:
`mix.wav` (stereo), `stems/*.wav` (six dry mono parts plus a stereo `reverb.wav`, all at one gain), `piece.mid`
(on the grid, with section markers, rounded to semitones; swing, drift and microtones exist only in
the audio), `sections.txt` / `sections.json` (the song map), `settings.json` (re-renders exactly), `meta.json`
(how it was made, for the player), and `reason.txt` (for `describe`).

`describe` calls an OpenAI-compatible endpoint. The default is the Spark's local vLLM
(`http://127.0.0.1:18002/v1`, `gemma-4-26b-a4b-nvfp4`). Override it with
`SPARK_MUSIC_LLM_URL` / `SPARK_MUSIC_LLM_MODEL`.

## Sampled instruments

The SoundFont is not committed. Get FluidR3_GM (MIT, Frank Wen) from the
Ubuntu package without installing it system-wide:

```bash
mkdir -p data/raw/soundfonts && cd /tmp && apt-get download fluid-soundfont-gm
dpkg-deb -x fluid-soundfont-gm_*.deb fluid && cd -
cp /tmp/fluid/usr/share/sounds/sf2/FluidR3_GM.sf2 data/raw/soundfonts/
cp /tmp/fluid/usr/share/doc/fluid-soundfont-gm/copyright data/raw/soundfonts/FluidR3_GM.copyright
```

Or set `SPARK_MUSIC_SOUNDFONT` to another GM `.sf2` and rerun
`.venv/bin/python -I tools/scan_soundfont.py`. Under Csound 6.18 some presets
play NaN or silence on particular keys. The scan records those keys in
`spark_music/soundfont_keys.json`, and such notes borrow the nearest working
key's sample at the right pitch. Without a SoundFont, the synth voices and
`drum_kit=synth` still work.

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
