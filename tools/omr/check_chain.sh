#!/bin/bash
# Phase 4 of docs/omr-full-run.md: OMR accuracy outside songs (string quartets, orchestra).
# Run by spark-music-omr-check.service; safe to rerun after a power cut: finished steps are
# skipped (keys-done markers, pages already rendered or read), and check.done ends it for good.
set -euo pipefail
cd "$HOME/opencode/spark-music"
P=".venv/bin/python -I -u tools/omr_pilot.py"
D=data/raw/omr
args_quartets="--corpus quartets --n 12 --max-pages 60"
args_orchestra="--corpus orchestra --n 8 --max-pages 80"
for c in quartets orchestra; do
  if [ ! -f $D/check-$c/keys-done ]; then
    v="args_$c"; $P keys $D/check-$c ${!v}
    touch $D/check-$c/keys-done
  fi
done
# the batch run, if one is going, finishes first so homr runs alone
while pgrep -f "tools/omr_corpus.py run" >/dev/null; do sleep 60; done
for c in quartets orchestra; do
  [ -f $D/check-$c/keys.json ] || { echo "$c: no answer keys in the mirror, skipped"; continue; }
  $P fetch $D/check-$c
  $P run $D/check-$c --tool homr
  $P score $D/check-$c --tool homr
done
date > $D/check.done
echo "done $(date)"
