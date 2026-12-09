# Rendering: from notes to audio

Every generated piece gets a folder `renders/<dir>/`, which is gitignored:

| file | what it holds |
|---|---|
| `mix.wav` | the audio |
| `piece.mid` | the notes |
| `meta.json` | checkpoint, tags, sampling settings, stats and the memorisation check |
| `sections.json` | 8-bar spans, for the player's timeline |
| `mix_<bank>.wav` | the same piece on other pianos, listed as takes in `meta.json` |

## Solo piano

`spark_music/piano.py` plays the notes on the FluidR3_GM piano through
Csound, with a little performance:
- phrase-end rubato and a final ritardando;
- velocities from the dynamics;
- a simple bass pedal;
- gentle reverb.

### Sampled pianos

`spark_music/sampler.py` plays pieces on multi-layer piano samples, in numpy
rather than Csound. It has:
- the nearest loudness layer by velocity, and one loudness curve;
- dampers, none above E6;
- a sustain pedal re-taken at bar lines and at new bass notes: none for
  baroque, light for classical, full for romantic and later;
- a synthetic hall.

The samples are not committed. Download them into `data/raw/samples/`:

| bank | instrument | licence | source |
|---|---|---|---|
| `upright_kw` | Kawai upright, 2 layers | CC0 1.0 | FreePats `UprightPianoKW-SFZ+FLAC-20220221.7z`, extracted to `upright_kw/sfz/` |
| `iowa_steinway` | Steinway model B, mf/ff per key (pp is too noisy) | "used for any projects, without restrictions" | the AIFFs linked from theremin.music.uiowa.edu/MISpiano.html, in `iowa_steinway/aiff/` |
| (not used yet) | Salamander Grand, Yamaha C5, 16 layers | CC BY 3.0 (credit Alexander Holm) | FreePats `SalamanderGrandPiano-SFZ+FLAC-V3+20200602.tar.gz` and the SF2, in `salamander/` |

`tools/rerender_pianos.py` writes `mix_<bank>.wav` next to each piece's
`mix.wav`, which is the FluidR3 take, and lists the takes in `meta.json`.
The [player](player.md) offers a choice of piano, and the Kawai upright is
the default.

```bash
.venv/bin/python -I tools/rerender_pianos.py renders
```

## Ensembles

Anything other than solo piano is played by `spark_music/ensemble.py` on
sampled instruments:
- VSCO 2 Community Edition (CC0): strings, woodwinds, brass, harp and timpani;
- VCSL (CC0): harpsichord, organ and recorder;
- piano parts: the Kawai upright.

Voices are played by strings (violin, viola or cello, by register), because
no clean sung samples exist.

## The FluidR3_GM SoundFont

FluidR3_GM (MIT, Frank Wen) is not committed. Get it from the Ubuntu package
without installing it system-wide:

```bash
mkdir -p data/raw/soundfonts && cd /tmp && apt-get download fluid-soundfont-gm
dpkg-deb -x fluid-soundfont-gm_*.deb fluid && cd -
cp /tmp/fluid/usr/share/sounds/sf2/FluidR3_GM.sf2 data/raw/soundfonts/
cp /tmp/fluid/usr/share/doc/fluid-soundfont-gm/copyright data/raw/soundfonts/FluidR3_GM.copyright
```

Or set `SPARK_MUSIC_SOUNDFONT` to another GM `.sf2` and run
`.venv/bin/python -I tools/scan_soundfont.py` again. Under Csound 6.18, some
presets play NaN or silence on particular keys. The scan records those keys
in `spark_music/soundfont_keys.json`, and such notes borrow the nearest
working key's sample at the right pitch. Without a SoundFont, the
[retired engine's](legacy-knob-engine.md) synth voices and `drum_kit=synth`
still work.
