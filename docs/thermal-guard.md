# Thermal guard

`tools/thermal_guard.py`, run every minute by `deploy/systemd/spark-thermal-guard.timer`
(installed copy in `~/.local/share/spark-thermal-guard/`), watches the GPU, board, SSD and fans.
It sends phone alerts through ntfy (`spark-alerts`, the same path as spark-health) when the
Spark runs hot, a fan reads 0 rpm under load on two checks in a row, or the SSD runs hot. At 90 °C (or when the GPU
reports thermal slowdown) on two passes in a row, it freezes every `tools/train.py` process
with SIGSTOP. It resumes them with SIGCONT at 78 °C or below. It pauses at once at 95 °C. A
paused run loses nothing, but its `--minutes` clock keeps running. Thresholds can be changed
in `~/.config/spark-thermal-guard/guard.env`. History is in
`~/.local/state/spark-thermal-guard/temps-YYYY-MM.jsonl`. `--status` prints the readings and
the decision without acting.
