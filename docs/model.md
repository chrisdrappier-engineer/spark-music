# The model: training and generation

## Model and training

`spark_music/model.py` is a decoder-only transformer (RoPE, SwiGLU,
2048-token context). `tools/train.py` trains it on random bar-aligned windows
of the [token datasets](data.md), with random transposition (-5 to +6
semitones) and early stopping on validation loss. Checkpoints go to
`data/raw/models/`, which is gitignored.

The 25M model needs about 7 GB of GPU memory, which leaves room for the
Assistant to keep running.

```bash
.venv/bin/python -I tools/train.py data/raw/dataset data/raw/models/piano-25m --minutes 150
```

### Checkpoints

| Checkpoint | Data | Size | Best val loss | Notes |
|---|---|---|---|---|
| `piano-25m`, `piano-v2` | v1, v2 (solo piano) | 25M | n/a | the first player pieces |
| `v3-25m` | v3 | 25M | n/a | first multi-instrument model |
| `v3-50m` | v3 | 50M | 0.577 | |
| **`v3_1-50m`** | v3.1 | 48.7M (d640, 10 layers) | **0.562** | current: player batches and the Compose tab |

`v3_1-50m` overfits. Validation loss bottoms out near step 12.5k and is flat
after step 10k, while training loss keeps falling. It saw about 525M tokens,
roughly 11 epochs of v3.1. The fix being tried is more data, not a bigger
model; see [omr-full-run.md](omr-full-run.md).

Long runs on the Spark take the Assistant's GPU and most of its memory, so
the Assistant stack is stopped for them. The [thermal guard](thermal-guard.md)
pauses training while the GPU is too hot.

## Generation

`spark_music/generate.py` samples with temperature and top-p under a small
grammar mask. It continues past the context with a sliding window and ends
on a bar line.

The interactive writer (`BarWriter` in `spark_music/studio.py`, used by
Discover and Compose) keeps a key/value cache (`MusicLM.forward(idx, cache,
start)`), so each new token costs one step instead of the whole context. Ten
2-bar phrases take about a second where they took 20–30 seconds before.

`tools/generate_pieces.py` handles a request like this:
1. It writes several candidates.
2. It rejects any candidate that shares an 8-bar passage with a training
   piece. The comparison ignores transposition.
3. It keeps the candidate whose statistics sit closest to the training set's
   (`spark_music/analysis.py`).
4. It [renders](rendering.md) that one into `renders/<dir>/`.

A composer tag means "write in this composer's manner". Every piece is new
music by the model, and the memorisation check keeps near-copies of training
pieces out.

### Loop guard

Left alone, the model's main failure was repeating the bar it had just
written, up to 19 identical bars in a row. Real scores almost never do that.
`LoopGuard` in `spark_music/generate.py` re-writes a finished bar, up to 6
times at a rising temperature, when it would:
- be the third identical bar in a row;
- push repetition within 4 bars past 12%, the level found in real music;
- push total exact repetition past 25%, likewise.

`--no-loop-guard` turns it off. `--seeds` writes given drafts without the
candidate search.

### Commands

```bash
# piano pieces: era:composer:seconds (composer tags are in data/dataset_summary.json)
.venv/bin/python -I tools/generate_pieces.py data/raw/models/piano-25m/best.pt data/raw/dataset renders \
    --plan baroque:Johann_Sebastian_Bach:90 romantic:Frederic_Chopin:100 folk::70

# multi-instrument pieces: era:composer:seconds:mode:lineup:style
.venv/bin/python -I tools/generate_pieces.py data/raw/models/v3-25m/best.pt data/raw/dataset_v3 renders \
    --plan "classical:Joseph_Haydn:90::violin,viola,cello:ensemble" "romantic:Franz_Schubert:90::piano,voice:ensemble"

# compare checkpoints without listening: repetition, scale consistency, memorisation
.venv/bin/python -I tools/check_model.py data/raw/dataset_v3 out.json ckpt1.pt ckpt2.pt
```
