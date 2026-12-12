#!/usr/bin/env python3
"""Thermal guard for long training runs on the Spark: alerts, and pauses training while it's too hot.

Run once a minute by a systemd timer (deploy/systemd/spark-thermal-guard.*). Each pass:

1. reads the GPU (nvidia-smi: temperature, power, clock, thermal slowdown), the board's ACPI thermal
   zones, the NVMe drive and the fans (hwmon);
2. decides, from those readings and the state kept from earlier passes:
   - **pause**: GPU at or above PAUSE_AT (or the GPU reports thermal slowdown) on two passes in a row →
     every training process is frozen with SIGSTOP. Nothing is lost: the process keeps its memory and
     continues exactly where it was on SIGCONT;
   - **resume**: once the GPU is at or below RESUME_AT (well under PAUSE_AT, so it doesn't flap) →
     SIGCONT;
   - **alert** (ntfy, the same `spark-alerts` topic as spark-health, no model or harness involved):
     hot for several passes, a pause, a resume, a pause lasting long, a fan reading 0 rpm while the GPU
     is busy on FAN_PASSES passes in a row (one 0 rpm read is a sensor glitch this board produces now and
     then), an NVMe drive running hot, or anything at the emergency level;
3. appends one line per pass to ~/.local/state/spark-thermal-guard/temps-YYYY-MM.jsonl.

Training processes are found by command line (TRAIN_PATTERNS, default `tools/train.py`). Only those are
ever paused; the Assistant's services are never touched.

Note: a paused run's wall clock keeps going, so time spent paused counts against `train.py --minutes`.
Give long runs a generous cap.

Thresholds can be changed in ~/.config/spark-thermal-guard/guard.env (KEY=value lines):
PAUSE_AT, RESUME_AT, WARN_AT, EMERGENCY_AT, NVME_WARN_AT (°C), WARN_PASSES, FAN_PASSES, LONG_PAUSE_MIN,
REALERT_MIN, TRAIN_PATTERNS (comma separated).

    python3 thermal_guard.py            # one pass (what the timer runs)
    python3 thermal_guard.py --status   # print the readings and the decision, change nothing
    python3 thermal_guard.py --test-alert
"""

from __future__ import annotations

import datetime as dt
import json
import os
import signal
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path

HOME = Path.home()
STATE_DIR = Path(os.environ.get("THERMAL_GUARD_DIR", HOME / ".local/state/spark-thermal-guard"))
CONFIG = Path(os.environ.get("THERMAL_GUARD_ENV", HOME / ".config/spark-thermal-guard/guard.env"))
NTFY_ENV = Path(os.environ.get("THERMAL_GUARD_NTFY_ENV", HOME / ".config/spark-voice/ntfy.env"))
ALERT_TOPIC_DEFAULT = "spark-alerts"

DEFAULTS = {
    "WARN_AT": 85.0,        # GPU °C: alert after WARN_PASSES passes at or above this
    "PAUSE_AT": 90.0,       # GPU °C: pause training after two passes at or above this
    "RESUME_AT": 78.0,      # GPU °C: resume when at or below this
    "EMERGENCY_AT": 95.0,   # GPU or board °C: pause at once and alert at the highest priority
    "NVME_WARN_AT": 70.0,   # drive °C: alert after WARN_PASSES passes
    "WARN_PASSES": 3,
    "LONG_PAUSE_MIN": 60,   # alert again if training has been paused this long
    "REALERT_MIN": 30,      # repeat a standing warning at most this often
    "BUSY_W": 30.0,         # GPU power above this counts as busy (for the fan check)
    "FAN_PASSES": 2,        # busy passes in a row with a fan at 0 rpm before alerting
    "TRAIN_PATTERNS": "tools/train.py",
}
# nvidia-smi clock event reasons that mean the GPU is slowing itself down for heat.
THERMAL_REASONS = 0x20 | 0x40  # SW thermal slowdown, HW thermal slowdown


def now() -> dt.datetime:
    return dt.datetime.now().astimezone()


def read_env(path: Path) -> dict[str, str]:
    out = {}
    try:
        for line in path.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except OSError:
        pass
    return out


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    for k, v in read_env(CONFIG).items():
        if k in cfg:
            cfg[k] = type(DEFAULTS[k])(v) if not isinstance(DEFAULTS[k], str) else v
    return cfg


# ------------------------------------------------------------------ readings

def read_gpu() -> dict:
    q = "temperature.gpu,power.draw,clocks.sm,clocks_event_reasons.active,utilization.gpu"
    try:
        out = subprocess.run(["nvidia-smi", f"--query-gpu={q}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[0]
    except (OSError, subprocess.SubprocessError, IndexError):
        return {"error": "nvidia-smi failed"}
    f = [x.strip() for x in out.split(",")]

    def num(x):
        try:
            return float(x)
        except ValueError:
            return None
    reasons = int(f[3], 16) if f[3].startswith("0x") else 0
    return {"temp": num(f[0]), "power": num(f[1]), "clock": num(f[2]), "util": num(f[4]),
            "thermal_slowdown": bool(reasons & THERMAL_REASONS)}


def read_hwmon(root: Path = Path("/sys/class/hwmon")) -> dict:
    board, nvme, fans = [], [], []
    for h in sorted(root.glob("hwmon*")):
        try:
            name = (h / "name").read_text().strip()
        except OSError:
            continue
        if name == "acpi_fan":
            try:
                fans.append(int((h / "fan1_input").read_text()))
            except (OSError, ValueError):
                pass
            continue
        try:
            t = int((h / "temp1_input").read_text()) / 1000
        except (OSError, ValueError):
            continue
        if name.startswith("acpitz"):
            board.append(t)
        elif name == "nvme":
            nvme.append(t)
    return {"board_max": max(board) if board else None, "nvme": max(nvme) if nvme else None, "fans": fans}


def training_pids(patterns: list[str], proc: Path = Path("/proc")) -> list[int]:
    me = os.getpid()
    pids = []
    for d in proc.iterdir():
        if not d.name.isdigit() or int(d.name) == me:
            continue
        try:
            cmd = (d / "cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        # Only Python processes running a training script, never a shell or grep that mentions it.
        if "python" in cmd.split(" ")[0] and any(p in cmd for p in patterns):
            pids.append(int(d.name))
    return sorted(pids)


# ------------------------------------------------------------------ decision

def decide(r: dict, state: dict, cfg: dict, t: dt.datetime) -> tuple[str | None, list[dict], dict]:
    """Pure decision: (action "pause"/"resume"/None, alerts to send, new state). No side effects."""
    s = dict(state)
    alerts: list[dict] = []
    gpu = r.get("gpu", {})
    temp = gpu.get("temp")
    board = r.get("board_max")
    hot_now = temp is not None and (temp >= cfg["PAUSE_AT"] or gpu.get("thermal_slowdown"))
    emergency = (temp is not None and temp >= cfg["EMERGENCY_AT"]) or (board is not None and board >= cfg["EMERGENCY_AT"])
    s["hot_passes"] = s.get("hot_passes", 0) + 1 if hot_now else 0
    s["warn_passes"] = s.get("warn_passes", 0) + 1 if (temp is not None and temp >= cfg["WARN_AT"]) else 0
    nvme = r.get("nvme")
    s["nvme_passes"] = s.get("nvme_passes", 0) + 1 if (nvme is not None and nvme >= cfg["NVME_WARN_AT"]) else 0
    paused = bool(s.get("paused_since"))
    action = None
    desc = describe(r)

    def due(key: str) -> bool:
        last = s.get(key)
        return not last or (t - dt.datetime.fromisoformat(last)).total_seconds() >= cfg["REALERT_MIN"] * 60

    if not paused and (emergency or s["hot_passes"] >= 2):
        action = "pause"
        s["paused_since"] = t.isoformat()
        s.pop("long_pause_alerted", None)
        level = "urgent" if emergency else "high"
        n = len(r.get("training", []))
        what = f"Paused {n} training process{'es' if n != 1 else ''}" if n else "No training running to pause"
        alerts.append({"title": "Spark too hot: training paused" if n else "Spark too hot",
                       "lines": [f"{what}. {desc}",
                                 f"It resumes on its own at or below {cfg['RESUME_AT']:.0f} °C."],
                       "priority": level, "tags": "fire"})
    elif paused and temp is not None and temp <= cfg["RESUME_AT"] and not gpu.get("thermal_slowdown") and not emergency:
        action = "resume"
        since = dt.datetime.fromisoformat(s.pop("paused_since"))
        s.pop("long_pause_alerted", None)
        mins = round((t - since).total_seconds() / 60)
        alerts.append({"title": "Spark cooled down: training resumed",
                       "lines": [f"Paused {mins} min. {desc}"], "priority": "default", "tags": "white_check_mark"})
    elif paused:
        mins = (t - dt.datetime.fromisoformat(s["paused_since"])).total_seconds() / 60
        if mins >= cfg["LONG_PAUSE_MIN"] and not s.get("long_pause_alerted"):
            s["long_pause_alerted"] = True
            alerts.append({"title": "Training still paused: Spark not cooling",
                           "lines": [f"Paused {mins:.0f} min and still above {cfg['RESUME_AT']:.0f} °C. {desc}",
                                     "Check the vents, the fans and the room."],
                           "priority": "high", "tags": "warning"})
        if emergency and due("last_emergency"):
            s["last_emergency"] = t.isoformat()
            alerts.append({"title": "Spark at emergency temperature", "lines": [desc],
                           "priority": "urgent", "tags": "fire"})

    if action is None and not paused and s["warn_passes"] >= cfg["WARN_PASSES"] and due("last_warn"):
        s["last_warn"] = t.isoformat()
        alerts.append({"title": "Spark running hot", "lines": [f"{desc} Training pauses at {cfg['PAUSE_AT']:.0f} °C."],
                       "priority": "default", "tags": "thermometer"})
    if s["nvme_passes"] >= cfg["WARN_PASSES"] and due("last_nvme"):
        s["last_nvme"] = t.isoformat()
        alerts.append({"title": "Spark SSD running hot", "lines": [desc], "priority": "default", "tags": "thermometer"})
    busy = (gpu.get("power") or 0) >= cfg["BUSY_W"]
    fan_zero = busy and any(f == 0 for f in r.get("fans", []))
    s["fan_passes"] = s.get("fan_passes", 0) + 1 if fan_zero else 0
    if s["fan_passes"] >= cfg["FAN_PASSES"] and due("last_fan"):
        s["last_fan"] = t.isoformat()
        alerts.append({"title": "Spark fan reads 0 rpm under load", "lines": [desc, "A fan may have failed."],
                       "priority": "high", "tags": "warning"})
    return action, alerts, s


def describe(r: dict) -> str:
    g = r.get("gpu", {})
    parts = []
    if g.get("temp") is not None:
        parts.append(f"GPU {g['temp']:.0f} °C")
    if r.get("board_max") is not None:
        parts.append(f"board {r['board_max']:.0f} °C")
    if r.get("nvme") is not None:
        parts.append(f"SSD {r['nvme']:.0f} °C")
    if g.get("power") is not None:
        parts.append(f"{g['power']:.0f} W")
    if r.get("fans"):
        parts.append("fans " + "/".join(str(f) for f in r["fans"]) + " rpm")
    if g.get("thermal_slowdown"):
        parts.append("GPU slowing itself for heat")
    return ", ".join(parts) + "."


# ------------------------------------------------------------------ effects

def signal_all(pids: list[int], sig: int) -> list[int]:
    done = []
    for pid in pids:
        try:
            os.kill(pid, sig)
            done.append(pid)
        except (ProcessLookupError, PermissionError):
            pass
    return done


def publish(alert: dict) -> bool:
    env = read_env(NTFY_ENV)
    if not (env.get("NTFY_URL") and env.get("NTFY_TOKEN")):
        return False
    topic = env.get("NTFY_ALERT_TOPIC") or ALERT_TOPIC_DEFAULT
    req = urllib.request.Request(
        f"{env['NTFY_URL'].rstrip('/')}/{topic}", data="\n".join(alert["lines"]).encode(), method="POST",
        headers={"Authorization": f"Bearer {env['NTFY_TOKEN']}", "Title": alert["title"],
                 "Priority": alert["priority"], "Tags": alert["tags"]})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status < 300
    except (urllib.error.URLError, OSError):
        return False


def readings(cfg: dict) -> dict:
    r = {"gpu": read_gpu(), **read_hwmon()}
    r["training"] = training_pids([p.strip() for p in cfg["TRAIN_PATTERNS"].split(",") if p.strip()])
    return r


def main(argv: list[str]) -> int:
    cfg = load_config()
    t = now()
    if "--test-alert" in argv:
        ok = publish({"title": "Thermal guard test", "lines": ["Test alert from the Spark's thermal guard."],
                      "priority": "low", "tags": "thermometer"})
        print("sent" if ok else f"not sent (check {NTFY_ENV})")
        return 0 if ok else 1
    state_file = STATE_DIR / "state.json"
    try:
        state = json.loads(state_file.read_text())
    except (OSError, ValueError):
        state = {}
    r = readings(cfg)
    action, alerts, new = decide(r, state, cfg, t)
    if "--status" in argv:
        print(json.dumps({"readings": r, "state": state, "would": action,
                          "alerts": [a["title"] for a in alerts]}, indent=2))
        return 0
    if action == "pause":
        new["paused_pids"] = signal_all(r["training"], signal.SIGSTOP)
    elif action == "resume":
        # Resume what we paused, and any training process found stopped now (e.g. after a guard restart).
        signal_all(sorted(set(new.pop("paused_pids", [])) | set(r["training"])), signal.SIGCONT)
    elif new.get("paused_since"):
        # New training processes started while paused are paused too.
        extra = [p for p in r["training"] if p not in new.get("paused_pids", [])]
        new["paused_pids"] = new.get("paused_pids", []) + signal_all(extra, signal.SIGSTOP)
    sent = [a["title"] for a in alerts if publish(a)]
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    tmp = state_file.with_suffix(".tmp")
    tmp.write_text(json.dumps(new))
    tmp.replace(state_file)
    with (STATE_DIR / f"temps-{t:%Y-%m}.jsonl").open("a") as f:
        f.write(json.dumps({"t": t.isoformat(timespec="seconds"), **r, "action": action, "alerts": sent,
                            "paused": bool(new.get("paused_since"))}) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
