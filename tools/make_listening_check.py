"""Make a listening-check set (spark_music/listening_check.py) from a dataset.

    .venv/bin/python -I tools/make_listening_check.py data/raw/dataset_v3_1 renders [--seed 1] [--roles 8] [--pairs 8]

The dataset needs roles.jsonl and descriptors.jsonl beside it.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from spark_music.listening_check import make_set  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("dataset")
ap.add_argument("renders")
ap.add_argument("--seed", type=int, default=1)
ap.add_argument("--roles", type=int, default=8, help="items per ending (stops, pauses, surprise, goes on)")
ap.add_argument("--pairs", type=int, default=8, help="comparisons per descriptor")
a = ap.parse_args()
print(make_set(Path(a.dataset), Path(a.renders), a.roles, a.pairs, a.seed))
