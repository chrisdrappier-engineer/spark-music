import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
import thermal_guard as tg  # noqa: E402

T0 = dt.datetime(2026, 12, 9, 20, 0, tzinfo=dt.timezone.utc)
CFG = dict(tg.DEFAULTS)


def reading(temp, board=60.0, nvme=50.0, fans=(2500, 2500), power=55.0, slowdown=False, training=(101,)):
    return {"gpu": {"temp": temp, "power": power, "clock": 2470.0, "util": 90.0, "thermal_slowdown": slowdown},
            "board_max": board, "nvme": nvme, "fans": list(fans), "training": list(training)}


def run(temps, state=None, **kw):
    """Feed one reading per minute; return [(action, [alert titles])] and the final state."""
    state = state or {}
    out = []
    for i, t in enumerate(temps):
        action, alerts, state = tg.decide(reading(t, **kw), state, CFG, T0 + dt.timedelta(minutes=i))
        out.append((action, [a["title"] for a in alerts]))
    return out, state


class Decide(unittest.TestCase):
    def test_cool_does_nothing(self):
        out, state = run([70, 72, 71])
        self.assertEqual(out, [(None, [])] * 3)
        self.assertNotIn("paused_since", state)

    def test_one_hot_reading_does_not_pause(self):
        out, _ = run([91, 80])
        self.assertEqual([a for a, _ in out], [None, None])

    def test_two_hot_readings_pause_then_cool_resumes(self):
        out, state = run([91, 92, 85, 79, 78])
        self.assertEqual([a for a, _ in out], [None, "pause", None, None, "resume"])
        self.assertIn("Spark too hot: training paused", out[1][1])
        self.assertIn("Spark cooled down: training resumed", out[4][1])
        self.assertNotIn("paused_since", state)

    def test_hysteresis_no_resume_between_thresholds(self):
        out, state = run([91, 91, 84, 82, 80])
        self.assertEqual([a for a, _ in out], [None, "pause", None, None, None])
        self.assertIn("paused_since", state)

    def test_emergency_pauses_at_once_urgent(self):
        action, alerts, _ = tg.decide(reading(96), {}, CFG, T0)
        self.assertEqual(action, "pause")
        self.assertEqual(alerts[0]["priority"], "urgent")

    def test_board_emergency_pauses(self):
        action, _, _ = tg.decide(reading(80, board=97), {}, CFG, T0)
        self.assertEqual(action, "pause")

    def test_thermal_slowdown_counts_as_hot(self):
        out, _ = run([80, 80], slowdown=True)
        self.assertEqual(out[1][0], "pause")

    def test_warning_after_three_passes_and_not_repeated_soon(self):
        out, _ = run([86, 86, 86, 86, 87])
        titles = [t for _, ts in out for t in ts]
        self.assertEqual(titles.count("Spark running hot"), 1)
        self.assertIn("Spark running hot", out[2][1])

    def test_long_pause_alerts_once(self):
        temps = [91, 91] + [85] * 70
        out, _ = run(temps)
        titles = [t for _, ts in out for t in ts]
        self.assertEqual(titles.count("Training still paused: Spark not cooling"), 1)

    def test_fan_zero_under_load_twice_alerts(self):
        out, _ = run([70, 70], fans=(2500, 0))
        self.assertEqual(out[0][1], [])
        self.assertIn("Spark fan reads 0 rpm under load", out[1][1])

    def test_single_fan_zero_glitch_is_quiet(self):
        # One 0 rpm read between normal ones (seen 2026-12-12 07:37) is a sensor glitch, not a failure.
        state, titles = {}, []
        for i, fans in enumerate([(3058, 3159), (0, 3157), (3061, 3166), (0, 3160), (3064, 3169)]):
            _, alerts, state = tg.decide(reading(58, fans=fans), state, CFG, T0 + dt.timedelta(minutes=i))
            titles += [a["title"] for a in alerts]
        self.assertEqual(titles, [])

    def test_fan_zero_count_resets_when_idle(self):
        _, _, state = tg.decide(reading(70, fans=(0, 0)), {}, CFG, T0)
        _, _, state = tg.decide(reading(40, fans=(0, 0), power=5), state, CFG, T0 + dt.timedelta(minutes=1))
        _, alerts, _ = tg.decide(reading(70, fans=(0, 0)), state, CFG, T0 + dt.timedelta(minutes=2))
        self.assertEqual(alerts, [])

    def test_fan_zero_idle_is_quiet(self):
        _, alerts, _ = tg.decide(reading(40, fans=(0, 0), power=5), {}, CFG, T0)
        self.assertEqual(alerts, [])

    def test_hot_ssd_alerts(self):
        out, _ = run([60, 60, 60], nvme=75)
        self.assertIn("Spark SSD running hot", out[2][1])

    def test_no_training_still_alerts(self):
        action, alerts, _ = tg.decide(reading(96, training=()), {}, CFG, T0)
        self.assertEqual(action, "pause")
        self.assertEqual(alerts[0]["title"], "Spark too hot")

    def test_missing_gpu_reading_is_safe(self):
        r = reading(70)
        r["gpu"] = {"error": "nvidia-smi failed"}
        action, alerts, _ = tg.decide(r, {}, CFG, T0)
        self.assertIsNone(action)
        self.assertEqual(alerts, [])


class Readings(unittest.TestCase):
    def test_hwmon(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            for name, files in {"hwmon0": {"name": "acpi_fan", "fan1_input": "2544"},
                                "hwmon2": {"name": "acpitz_0", "temp1_input": "76500"},
                                "hwmon3": {"name": "acpitz_1", "temp1_input": "67100"},
                                "hwmon9": {"name": "nvme", "temp1_input": "53850"},
                                "hwmon10": {"name": "mt7925_phy0", "temp1_input": "68000"}}.items():
                (root / name).mkdir()
                for f, v in files.items():
                    (root / name / f).write_text(v + "\n")
            r = tg.read_hwmon(root)
        self.assertEqual(r, {"board_max": 76.5, "nvme": 53.85, "fans": [2544]})

    def test_training_pids_only_python(self):
        with tempfile.TemporaryDirectory() as d:
            proc = Path(d)
            for pid, cmd in {"10": [".venv/bin/python", "-I", "tools/train.py", "data"],
                             "11": ["/bin/bash", "-c", "grep tools/train.py log"],
                             "12": ["/usr/bin/python3", "-m", "http.server"]}.items():
                (proc / pid).mkdir()
                (proc / pid / "cmdline").write_bytes(b"\0".join(c.encode() for c in cmd) + b"\0")
            (proc / "self").mkdir()
            self.assertEqual(tg.training_pids(["tools/train.py"], proc), [10])


if __name__ == "__main__":
    unittest.main()
