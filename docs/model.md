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

## Generation

`spark_music/generate.py` samples with temperature and top-p under a small
grammar mask. It continues past the context with a sliding window and ends
on a bar line.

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
