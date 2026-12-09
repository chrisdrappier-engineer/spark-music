# spark-music

Piano, chamber and orchestral music written by a small transformer trained
only on public-domain scores, for the DGX Spark. From dataset v3 on, every
note carries its instrument, so the model writes for a requested lineup
(solo piano, string quartet, voice and piano, a classical orchestra...).

The one hard rule is clean IP: the user may release what this makes, so the
training data must be clean end to end. The model trains only on scores whose
composition is verifiably out of copyright, never on MAESTRO, Lakh, GiantMIDI,
MuseData-derived KernScores, or on the output of models with undisclosed or
non-commercial training data (NotaGen, MusicGen, YuE, ACE-Step, Suno/Udio…).

This is a standalone project. It is not part of spark-voice or the Assistant.

## How it works

1. **Data**: [PDMX](https://arxiv.org/abs/2409.10831) (CC BY 4.0), about 254k
   MuseScore scores in MusicXML. Uploaders' "public domain" tags cover their
   engravings, not the compositions, and include pop, film and game arrangements. So
   `tools/fetch_composers.py` pulls every composer on Wikidata (CC0) with life
   dates, and `tools/filter_pdmx.py` keeps a score only if its composer died
   before 1931 (`safe`) or it is a traditional tune (`trad`), after dropping
   modern-genre scores, media/franchise/jazz titles, scores naming an arranger
   who isn't out of copyright, and lyricist-only credits. Names are matched in
   full, by initials ("J. S. Bach"), with 19th-century abbreviations expanded
   ("Chas.", "Wm.", "Rev." dropped) and by partial given names ("J. Lincoln
   Hall" = Joseph Lincoln Hall); every person a name could mean must be out of
   copyright. Scores with no composer stay out: few have two-hand texture, and
   those include film, game and musical arrangements. Counts:
   `data/pdmx_selection_summary.json`.
2. **Dataset**: `tools/build_dataset.py` takes keyboard scores (piano, or up
   to two harpsichord/organ/piano parts) and, from `safe` composers only,
   ensemble scores of 2-6 parts (quartets, choirs, songs, trios) folded onto
   the keyboard. It keeps those with real two-hand texture, reads them
   (`spark_music/score.py`, a fast MusicXML reader on a 1/12-quarter grid that
   sounds transposing instruments at concert pitch), and writes REMI-style
   tokens (`spark_music/tokens.py`): `BAR`, time signature, key, tempo, `POS`
   (onset in the bar), dynamics, `PITCH`, `DUR`. Each piece is prefixed with
   - an era tag from the composer's death year: renaissance before 1630,
     baroque before 1770, classical to 1820, romantic to 1900, early modern to
     1930, folk for trad;
   - a style tag: `keyboard` (idiomatic piano writing), `hymn` (hymns,
     chorales, part-songs in block chords: a texture classifier fitted on 19
     known hymn writers vs. 7 piano composers, 97% accurate) or `ensemble`;
   - a composer tag for composers with 15+ pieces.

   KEY tokens say major or minor (`analysis.label_modes`: the score's key
   signature rarely does). Training samples pieces by length x style weight
   (keyboard 1, ensemble 0.5, hymn 0.35), so hymns, a quarter of the first
   model's data, are now 6% of what it sees. A copyright melody check
   compares the top line of every weakly attributed piece (`trad`, or a name
   matched only by abbreviation/partial given names) with every score by a
   composer who is or may be in copyright; an 8-bar match drops it. A
   provenance manifest (PDMX path and id, composer string, status, Wikidata
   id, style) goes to `data/raw/dataset_v2/pieces.jsonl`; counts go to
   `data/dataset_v2_summary.json` (the first model's set:
   `data/dataset_summary.json`).

   | | first model | v2 |
   |---|---|---|
   | pieces | 4,838 | 9,858 |
   | tokens | 8.2M | 16.9M |
   | classical era | 0.43M | 1.09M |
   | idiomatic keyboard / hymn / ensemble tokens | 6.1M / 2.0M / 0 | 6.2M / 2.0M / 8.7M |
   | pieces labelled minor | (not labelled) | 1,373 |

   **Dataset v3** (`tools/build_dataset_v3.py`, counts in
   `data/dataset_v3_summary.json`, provenance per piece in
   `data/raw/dataset_v3/pieces.jsonl` with `source`, `licence` and credit):
   12,561 pieces, 40.4M tokens from PDMX, OpenScore Lieder, String Quartets
   and Orchestra (CC0), and Mutopia (public domain and CC BY; MIDI read by
   `spark_music/midi.py`, bar lines from the LilyPond sources via
   `tools/scan_mutopia.py`). Ensembles keep their real instruments: each
   part gets one of ~28 classes (`spark_music/instruments.py`), the piece's
   lineup goes into the prefix (`INST_violin INST_viola INST_cello`) and an
   `INST` token names the instrument whenever it changes (and at the start of
   every bar). Pieces are de-duplicated across sources by 8-bar melody
   passages. **v3.1** (`--with-nifc`, `data/dataset_v3_1_summary.json`) adds the
   Chopin Institute's CC BY 4.0 Humdrum collections (`spark_music/kern.py`):
   13,268 pieces, 44.7M tokens.

3. **Model**: `spark_music/model.py`, a decoder-only transformer (RoPE,
   SwiGLU, 2048-token context), trained by `tools/train.py` on random
   bar-aligned windows with random transposition (-5..+6 semitones) and
   early stopping on validation loss. Checkpoints go to `data/raw/models/`.
4. **Generation**: `spark_music/generate.py` samples with temperature and
   top-p under a small grammar mask, continues past the context with a
   sliding window, and ends on a bar line. `tools/generate_pieces.py` writes
   several candidates per request, rejects any that share an 8-bar passage
   (transposition-invariant) with a training piece, keeps the one whose
   statistics sit closest to the training set's (`spark_music/analysis.py`),
   and renders it.
5. **Rendering**: anything other than solo piano is played by
   `spark_music/ensemble.py` on sampled instruments: VSCO 2 Community Edition
   (CC0) strings, woodwinds, brass, harp and timpani, VCSL (CC0)
   harpsichord, organ and recorder, piano parts on the Kawai upright. Voices
   are played by strings (violin, viola or cello by register): no clean
   sung samples exist. Solo piano:
   `spark_music/piano.py` plays the notes on the FluidR3_GM
   piano through Csound with a little performance: phrase-end rubato, a final
   ritardando, velocities from dynamics, a simple bass pedal and gentle
   reverb. Each piece gets `renders/<dir>/` with `mix.wav`, `piece.mid`,
   `meta.json` (checkpoint, tags, sampling settings, stats, memorisation
   check) and `sections.json` (8-bar spans for the player).

## Use

```bash
sudo apt install csound                       # Csound 6.18, LGPL-2.1+
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu130   # GB10 / aarch64

# data (PDMX extracted to data/raw/pdmx/, see data/ATTRIBUTION.md)
.venv/bin/python -I tools/fetch_composers.py data/raw/wikidata/composers.json
.venv/bin/python -I tools/filter_pdmx.py data/raw/pdmx/PDMX.csv data/raw/wikidata/composers.json \
    data/raw/pdmx/selected.csv data/pdmx_selection_summary.json
.venv/bin/python -I tools/build_dataset.py data/raw/pdmx/selected.csv data/raw/dataset_v2 data/dataset_v2_summary.json

# train (about 7 GB of GPU memory for the 25M model; leaves the Assistant running)
.venv/bin/python -I tools/train.py data/raw/dataset data/raw/models/piano-25m --minutes 150

# dataset v3 (after fetching Mutopia: tools/fetch_mutopia.py, tools/scan_mutopia.py; see data/ATTRIBUTION.md)
.venv/bin/python -I tools/build_dataset_v3.py data/raw/dataset_v3 data/dataset_v3_summary.json [--with-nifc]
# compare checkpoints without listening: repetition, scale consistency, memorisation
.venv/bin/python -I tools/check_model.py data/raw/dataset_v3 out.json ckpt1.pt ckpt2.pt
# multi-instrument pieces: era:composer:seconds:mode:lineup:style
.venv/bin/python -I tools/generate_pieces.py data/raw/models/v3-25m/best.pt data/raw/dataset_v3 renders \
    --plan "classical:Joseph_Haydn:90::violin,viola,cello:ensemble" "romantic:Franz_Schubert:90::piano,voice:ensemble"

# write, check and render pieces: era:composer:seconds (composer tags are in data/dataset_summary.json)
.venv/bin/python -I tools/generate_pieces.py data/raw/models/piano-25m/best.pt data/raw/dataset renders \
    --plan baroque:Johann_Sebastian_Bach:90 romantic:Frederic_Chopin:100 folk::70

# the same pieces on other pianos (samples in data/raw/samples/, see "Piano samples" below)
.venv/bin/python -I tools/rerender_pianos.py renders

.venv/bin/python -m spark_music serve --host 100.117.217.58   # web player on the tailnet, port 8770
# HTTPS on the tailnet (one-time, needs root; 8443 is taken by ntfy):
#   sudo tailscale serve --bg --https=8771 http://100.117.217.58:8770
#   -> https://spark-664c.tail4bf051.ts.net:8771
.venv/bin/python -m unittest discover tests
```

### Piano samples

`spark_music/sampler.py` plays pieces on multi-layer piano samples (numpy,
not Csound): nearest loudness layer by velocity, one loudness curve, dampers
(none above E6), a sustain pedal re-taken at bar lines and new bass notes
(none for baroque, light for classical, full for romantic and later), and a
synthetic hall. The samples are not committed; download them into
`data/raw/samples/`:

| bank | instrument | licence | source |
|---|---|---|---|
| `upright_kw` | Kawai upright, 2 layers | CC0 1.0 | FreePats `UprightPianoKW-SFZ+FLAC-20220221.7z`, extracted to `upright_kw/sfz/` |
| `iowa_steinway` | Steinway model B, mf/ff per key (pp is too noisy) | "used for any projects, without restrictions" | the AIFFs linked from theremin.music.uiowa.edu/MISpiano.html, in `iowa_steinway/aiff/` |
| (not used yet) | Salamander Grand, Yamaha C5, 16 layers | CC BY 3.0 (credit Alexander Holm) | FreePats `SalamanderGrandPiano-SFZ+FLAC-V3+20200602.tar.gz` and the SF2, in `salamander/` |

`tools/rerender_pianos.py` writes `mix_<bank>.wav` next to each piece's
`mix.wav` (FluidR3) and lists the takes in `meta.json`; the player shows a
button per piano.

Sampling runs with a loop guard (`spark_music/generate.py`, `LoopGuard`): the
model's main failure was repeating the bar it had just written (up to 19
identical bars in a row), which real scores almost never do. A finished bar
that would be the third identical bar in a row, or push close-range (within
4 bars) or total exact repetition past real-music levels (12% and 25%), is
re-written, up to 6 times at a rising temperature. `--no-loop-guard` turns it
off; `--seeds` writes given drafts without the candidate search.

### Web player

`spark_music/web.py` serves the page in `spark_music/player/`. It lists every
piece under its batch, with era and composer tags, length, star rating and an
8-bar timeline you can click to jump. A "Details" toggle shows the key,
stats, model, sampling and download links. When the notes fit a different
scale than the written key, the card says so in plain words (relative
major/minor keys don't count). Filter by era, composer (the list follows the
era) and rating. Sort by batch, rating, length or number. Filters are saved
in the browser.

One sticky bar at the bottom plays everything: play/pause, previous, next, a
seek bar, the piano choice, and auto-advance through the filtered list.
"Play these" starts at the top of the list.

**Ratings, notes and listening go to the taste log.** Click 1–5 stars (click
the same star again to clear) and "Add a note" to write what you hear. The
player appends each change, plus play, pause, seek, skip, ended and piano
changes, as an event to `data/taste/events.jsonl` through
`POST /api/events`. The log is append-only. A piece's current stars and note
are folded from it (latest wins), and nothing is written into `renders/`.
Each event about a piece carries a `ref`: title, checkpoint, step, seed,
conditioning and the sha1 of `piece.mid`. So a judgement still points at
reproducible music after its render folder is trashed. The log is gitignored
and personal, so it has its own backup:
`tools/backup_taste.py` runs hourly from
`deploy/systemd/spark-music-taste-backup.timer`. It copies the log to
`~/backups/spark-music-taste/` only when it has changed, verifies each copy,
and checks that the log is still append-only. Install the timer with
`cp deploy/systemd/spark-music-taste-backup.* ~/.config/systemd/user/ && systemctl --user daemon-reload && systemctl --user enable --now spark-music-taste-backup.timer`.
Run `tools/backup_taste.py --check` to verify the newest backup. Event shapes are described in
`spark_music/taste.py`, and the design they follow is in
[docs/taste-data.md](docs/taste-data.md). `serve --taste <dir>` moves the log.

**Keyboard:** <kbd>space</kbd> play/pause, <kbd>n</kbd>/<kbd>p</kbd>
next/previous, <kbd>←</kbd>/<kbd>→</kbd> 10 s back/forward, <kbd>1</kbd>–<kbd>5</kbd>
rate what's playing, <kbd>0</kbd> clears the rating.

**Install it as an app (PWA).** Open the HTTPS address,
https://spark-664c.tail4bf051.ts.net:8771. Service workers need HTTPS, so the
plain :8770 address plays but can't be installed. On iPhone, use Safari →
Share → Add to Home Screen. On Android, use Chrome → Install app. The
installed app gets lock-screen and headset controls through the Media
Session API (play, pause, next, previous, seek) and shows the piece title on
the lock screen. The service worker caches only the page shell and icons;
audio and the piece list always come from the server. The icons are drawn
by `tools/make_player_icons.py` (Pillow). Re-run it to change them and
commit the PNGs. The page version is a hash of the files in
`spark_music/player/`, so after a restart browsers pick up a new player.

The server binds to 127.0.0.1 unless `--host` is given. It has no login, so
keep it on localhost or the tailnet. A composer tag means "write in this
composer's manner": every piece is new music by the model, and the
memorisation check keeps near-copies of training pieces out.

## Retired: the procedural engine (knobs)

The first version composed with Euclidean rhythms and random-walk melodies,
steered by "stage" presets and a dozen knobs. It sounded random and every
prompt sounded the same, so it is retired: the web player no longer offers
it. The code and CLI (`stage`, `describe`, `render`) still work and are
described below for reference.

### Layers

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

### Use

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

(The web player used to show these renders and make new ones; it now shows
model pieces only.)

Each render goes to `renders/<timestamp>-<tag>/` and contains:
`mix.wav` (stereo), `stems/*.wav` (six dry mono parts plus a stereo `reverb.wav`, all at one gain), `piece.mid`
(on the grid, with section markers, rounded to semitones; swing, drift and microtones exist only in
the audio), `sections.txt` / `sections.json` (the song map), `settings.json` (re-renders exactly), `meta.json`
(how it was made, for the player), and `reason.txt` (for `describe`).

`describe` calls an OpenAI-compatible endpoint. The default is the Spark's local vLLM
(`http://127.0.0.1:18002/v1`, `gemma-4-26b-a4b-nvfp4`). Override it with
`SPARK_MUSIC_LLM_URL` / `SPARK_MUSIC_LLM_MODEL`.

### Sampled instruments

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

### Form statistics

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

## Thermal guard

`tools/thermal_guard.py`, run every minute by `deploy/systemd/spark-thermal-guard.timer`
(installed copy in `~/.local/share/spark-thermal-guard/`), watches the GPU, board, SSD and fans.
It sends phone alerts through ntfy (`spark-alerts`, the same path as spark-health) when the
Spark runs hot, a fan reads 0 rpm under load, or the SSD runs hot. At 90 °C (or when the GPU
reports thermal slowdown) on two passes in a row, it freezes every `tools/train.py` process
with SIGSTOP. It resumes them with SIGCONT at 78 °C or below. It pauses at once at 95 °C. A
paused run loses nothing, but its `--minutes` clock keeps running. Thresholds can be changed
in `~/.config/spark-thermal-guard/guard.env`. History is in
`~/.local/state/spark-thermal-guard/temps-YYYY-MM.jsonl`. `--status` prints the readings and
the decision without acting.
