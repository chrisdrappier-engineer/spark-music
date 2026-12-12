# spark-music

A small transformer that writes piano, chamber and orchestral music, trained
only on public-domain scores. It runs on an NVIDIA DGX Spark. You ask for an
era, a composer's manner, a length and a lineup (solo piano, a string
quartet, voice and piano, a classical orchestra…), and it writes a new
piece, renders it on sampled instruments and puts it in a web player, where
you can listen and rate it.

**Status (2026-12-12):**
- **Current model:** the 50M multi-instrument model `v3_1-50m`, trained on
  dataset v3.1, writes the pieces in the player, the options in the Discover
  tab and the bar candidates in the Compose tab.
- **Discover:** the main way to make music now. You build a piece by
  choosing among four options for each section, with almost no text
  ([docs/discover.md](docs/discover.md)). Solo piano, sections in order, for now.
- **Quality:** its output is still too simple. The diagnosis is thin training
  data, and three pieces of work follow from it:
  - **More data:** an OMR run is reading the public-domain IMSLP scans on
    archive.org into new training data ([docs/omr-full-run.md](docs/omr-full-run.md)).
  - **Bar roles:** every training bar gets a role by rule (opening, half
    cadence, full cadence…), so the model can learn to write to a role
    ([docs/role-labels.md](docs/role-labels.md)).
  - **An early retrain** after a week of OMR data tests whether more data is
    the fix.

## The one hard rule: clean IP

What this makes may be released, so the training data has to be clean end
to end:
- The model trains only on scores whose composition is verifiably out of
  copyright: the composer died before 1931, or it's a traditional tune.
- Sources whose provenance can't be checked are out. That includes MAESTRO,
  Lakh, GiantMIDI and MuseData-derived KernScores.
- So is the output of any model with undisclosed or non-commercial training
  data: NotaGen, MusicGen, YuE, ACE-Step, Suno, Udio and the like.

Every source, its licence and the credit it asks for are listed in
[data/ATTRIBUTION.md](data/ATTRIBUTION.md).

## Quick start

```bash
sudo apt install csound                       # Csound 6.18, LGPL-2.1+
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/pip install torch --index-url https://download.pytorch.org/whl/cu130   # GB10 / aarch64
.venv/bin/python -m unittest discover tests
```

Listen to what's already been made:

```bash
.venv/bin/python -m spark_music serve --host 100.117.217.58   # then open http://<host>:8770
```

On the Spark, the player runs at https://spark-664c.tail4bf051.ts.net:8771,
and you can install it on a phone as an app. See [docs/player.md](docs/player.md).

Make new pieces. This needs a trained checkpoint and a dataset in
`data/raw/`; [docs/data.md](docs/data.md) and [docs/model.md](docs/model.md)
cover both.

```bash
.venv/bin/python -I tools/generate_pieces.py data/raw/models/piano-25m/best.pt data/raw/dataset renders \
    --plan baroque:Johann_Sebastian_Bach:90 romantic:Frederic_Chopin:100
```

## How it works

1. **Select** scores from PDMX, OpenScore, Mutopia and the Chopin Institute
   whose composers are out of copyright → [docs/data.md](docs/data.md)
2. **Tokenize** them: notes, bars, keys, dynamics, instruments, plus era,
   style and composer tags → [docs/data.md](docs/data.md), every token →
   [docs/tokens.md](docs/tokens.md), planned descriptor tokens →
   [docs/descriptor-tokens.md](docs/descriptor-tokens.md)
3. **Train** a decoder-only transformer on those tokens → [docs/model.md](docs/model.md)
4. **Generate** candidates, reject any that copy a training passage, and keep
   the most natural one → [docs/model.md](docs/model.md)
5. **Render** it on sampled pianos or an ensemble → [docs/rendering.md](docs/rendering.md)
6. **Listen and rate** in the player. Ratings go to an append-only taste log
   that will steer the model later → [docs/player.md](docs/player.md),
   [docs/taste-data.md](docs/taste-data.md)
7. **Discover** a piece in the player's Discover tab: pick among four
   options for each section, drag them into place, hear every change in time
   while the piece loops → [docs/discover.md](docs/discover.md)
8. **Compose bar by bar** in the Compose tab, the older, wordier route: fill
   an 8-bar period slot by slot, choosing among candidate bars for each role,
   with Koch's extensions → [docs/bar-roles.md](docs/bar-roles.md)

## Repository map

| path | what's there |
|---|---|
| `spark_music/` | the package: score readers, tokens, model, generation, rendering, the player server (`web.py`), Discover (`discover.py`), the studio (`studio.py`) and the taste log (`taste.py`) |
| `spark_music/player/` | the web player's page, service worker, manifest and icons |
| `tools/` | command-line steps: fetch and filter data, build datasets, train, generate, re-render, back up |
| `tests/` | unit tests (`python -m unittest discover tests`) |
| `data/` | small committed summaries and [ATTRIBUTION.md](data/ATTRIBUTION.md). `data/raw/` (downloads, datasets, checkpoints) and `data/taste/` are gitignored |
| `renders/` | generated pieces (gitignored) |
| `deploy/systemd/` | user units: the player, backups, the thermal guard, the OMR corpus jobs, reminders |
| `docs/` | everything in depth (below) |
| `overnight/` | briefs and reports from unattended runs on the Spark |

## Documentation

- [docs/data.md](docs/data.md): selecting scores, datasets v1–v3.1, the copyright checks
- [docs/model.md](docs/model.md): training, generation, the loop guard, comparing checkpoints
- [docs/rendering.md](docs/rendering.md): piano samples, ensembles, the SoundFont
- [docs/player.md](docs/player.md): the web player and its tabs, ratings and the taste log, installing it as an app
- [docs/discover.md](docs/discover.md): Discover, building a piece by choosing: design, how it works, what's next
- [docs/taste-data.md](docs/taste-data.md): the design for collecting the user's judgements
- [docs/backups.md](docs/backups.md): what gets backed up and how
- [docs/thermal-guard.md](docs/thermal-guard.md): alerts and pausing training when the Spark runs hot
- [docs/bar-roles.md](docs/bar-roles.md): the bar-role vocabulary (English textbooks and Koch) behind the Compose tab
- [docs/role-labels.md](docs/role-labels.md): labelling every training bar with its role, by rule
- [docs/tokens.md](docs/tokens.md): every token in the vocabulary
- [docs/descriptor-tokens.md](docs/descriptor-tokens.md): per-bar descriptors (busyness, voices, register, motion, tension), measured by rule
- [docs/provenance-rules.md](docs/provenance-rules.md): the rules every OMR file must pass before it's used or published
- [docs/composition-books.md](docs/composition-books.md) and [docs/reading-list.md](docs/reading-list.md): the theory books read for the vocabulary
- [docs/omr-pilot.md](docs/omr-pilot.md): can OMR turn public-domain scans into training data? (yes, with a filter)
- [docs/omr-full-run.md](docs/omr-full-run.md): the full OMR run over the IMSLP mirror, and the early retrain
- [docs/genre-map.md](docs/genre-map.md): the genre map from the early research
- [docs/legacy-knob-engine.md](docs/legacy-knob-engine.md): the retired procedural engine, kept for reference
- [data/ATTRIBUTION.md](data/ATTRIBUTION.md): sources, licences and credits

## License

The code and documentation are released under [MIT No Attribution](LICENSE).
Third-party data keeps its own terms; see [data/ATTRIBUTION.md](data/ATTRIBUTION.md).

spark-music is a standalone project. It isn't part of spark-voice or the
Assistant.
