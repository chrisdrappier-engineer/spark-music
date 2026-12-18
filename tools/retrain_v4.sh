#!/bin/bash
# Unattended v4 retrain: wait for the OMR reading to finish, rebuild the dataset, train
# with the whole Spark, and bring the Assistant back. Plan: docs/omr-full-run.md.
#
#   tools/retrain_v4.sh arm [DEADLINE]   start it as a systemd user unit (survives logout)
#   tools/retrain_v4.sh run DEADLINE     what the unit runs
#   tools/retrain_v4.sh restore          start the Assistant again (the unit always ends with this)
#
# Cancel:  systemctl --user stop spark-music-retrain-v4.service
# If the reading isn't finished by DEADLINE (anything `date -d` reads), it stops without
# training: the Assistant would otherwise go down at a time nobody agreed to.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/.."

UNIT=spark-music-retrain-v4
READING=spark-music-omr-run.service
STACK=(nemo-speech.service nemo-stt-parakeet.service nemo-tts-cuda.service spark-model.service)
DATA=data/raw/dataset_v4
SUMMARY=data/dataset_v4_summary.json
MODEL=data/raw/models/v4-50m
LOG=data/raw/retrain_v4.log
PY=.venv/bin/python

say() { echo "$(date '+%F %T') $*"; }
note() {  # title, text: ntfy; never fails the run
  say "$1: $2"
  $PY -I -c 'import sys; sys.path.insert(0, "tools"); from omr_corpus import notify; notify(sys.argv[1], [sys.argv[2]])' \
    "$1" "$2" || say "could not send the notification"
}
give_up() { note "Retrain stopped" "$1"; exit 1; }

check_dataset() {  # v3.1 unchanged inside v4, and at least as much OMR music as the early build
  $PY -I - "$DATA" "$SUMMARY" <<'EOF'
import json, sys
import numpy as np
data, summary = sys.argv[1:]
base = "data/raw/dataset_v3_1"
a, b = (np.load(f"{d}/tokens.npy", mmap_mode="r") for d in (base, data))
assert np.array_equal(a, b[:len(a)]), "v3.1 tokens changed"
assert json.load(open(f"{base}/vocab.json")) == json.load(open(f"{data}/vocab.json")), "vocabulary changed"
val = [[json.loads(l) for l in open(f"{d}/pieces.jsonl")] for d in (base, data)]
assert max(p["offset"] + p["length"] for p in val[1]) <= len(b), "offsets past the end"
val = [[p for p in rows if p["split"] == "val"] for rows in val]
assert val[0] == val[1], "validation pieces changed"
new, early = (json.load(open(p))["omr"]["tokens"] for p in (summary, "data/dataset_v4_early_summary.json"))
assert new >= early, f"less OMR music than the early build: {new} < {early}"
print(f"dataset OK: {len(b)/1e6:.1f}M tokens, {new/1e6:.1f}M from scans (early build {early/1e6:.1f}M)")
EOF
}

run() {
  local deadline; deadline=$(date -d "$1" +%s)
  say "waiting for $READING to finish, until $(date -d "@$deadline")"
  # Exit status 4 = every accepted file read. 0 = it looks again in 30 min; anything else restarts too.
  until [ "$(systemctl --user show $READING -p ActiveState --value)" = failed ] &&
        [ "$(systemctl --user show $READING -p ExecMainStatus --value)" = 4 ]; do
    [ "$(date +%s)" -lt "$deadline" ] || give_up "The reading wasn't finished by the deadline, so training didn't start. The Assistant is still up."
    sleep 60
  done
  say "reading finished; rebuilding the dataset"
  [ ! -e "$MODEL" ] || give_up "$MODEL already exists; not training over it."
  mkdir -p "$DATA"
  { $PY -I tools/omr_to_pieces.py --workers 10 &&
    $PY -I tools/build_dataset_v4.py "$DATA" "$SUMMARY" --workers=10; } > "$DATA/build.log" 2>&1 ||
    give_up "The dataset rebuild failed; see $DATA/build.log. The Assistant is still up."
  check_dataset || give_up "The rebuilt dataset failed its checks; see $LOG. The Assistant is still up."
  [ "$(date +%s)" -lt "$deadline" ] || give_up "The dataset is ready, but the deadline passed, so training didn't start."

  note "Training started" "The Assistant is down for about 4 to 5 hours and comes back by itself."
  systemctl --user stop "${STACK[@]}"
  sleep 20
  free -g
  # v3_1-50m's settings (from its checkpoint). It ran 188 min and stopped by itself; the
  # 270 min cap only bounds the downtime, and time the thermal guard pauses counts too.
  mkdir -p "$(dirname "$MODEL")"
  if $PY -I tools/train.py "$DATA" "$MODEL" --d 640 --layers 10 --heads 10 --total-steps 15000 \
       --minutes 270 > "$MODEL.out" 2>&1; then
    note "Training finished" "$(tail -n 1 "$MODEL.out") (v3_1-50m: 0.562). The Assistant is starting, about 5 minutes."
  else
    note "Training failed" "See $MODEL.out. The Assistant is starting, about 5 minutes."
    exit 1
  fi
}

case "${1:-}" in
  arm)
    deadline=${2:-"tomorrow 11:00"}
    when=$(date -d "$deadline" '+%F %T')
    systemd-run --user --collect --unit=$UNIT --description="spark-music: v4 retrain when the OMR reading finishes" \
      -p WorkingDirectory="$PWD" -p StandardOutput="append:$PWD/$LOG" -p StandardError=inherit \
      -p ExecStopPost="$PWD/tools/retrain_v4.sh restore" \
      "$PWD/tools/retrain_v4.sh" run "$when" ;;
  run) run "$2" ;;
  restore)  # starting a service that is already up does nothing
    say "making sure the Assistant is up"
    systemctl --user start --no-block "${STACK[@]}" ;;
  check) check_dataset ;;
  *) sed -n 2,11p "$0"; exit 2 ;;
esac
