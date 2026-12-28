import sys
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.safety import DEFAULT_SAFETY, resolve_settings  # noqa: E402
from engine.tuner import run_auto_tune  # noqa: E402

STOCK = {"clock_mhz": 2635, "voltage_mv": 1150, "power_limit_pct": 0}
RANGES = {
    "clock": {"min": 2300, "max": 2950, "step": 25},
    "voltage": {"min": 900, "max": 1200, "step": 5},
    "power": {"min": -20, "max": 20, "step": 1},
}


class FakeTunerProvider:
    """A deterministic card. Decisions are easy to calculate by hand."""

    def __init__(self, hotspot_base=87.5, cooling_gain=3.0, hard_at=None, fps_clock_gain=0.0004):
        self.hotspot_base = hotspot_base
        self.cooling_gain = cooling_gain
        self.hard_at = hard_at
        self.fps_clock_gain = fps_clock_gain
        self.resolved = resolve_settings({"fan_preset": "stock"}, DEFAULT_SAFETY, STOCK, RANGES)
        self.applied_count = 0
        self.reset_count = 0
        self.last_profile = None

    def apply(self, profile):
        self.applied_count += 1
        self.last_profile = dict(profile)
        self.resolved = resolve_settings(profile, DEFAULT_SAFETY, STOCK, RANGES)

    def reset(self):
        self.reset_count += 1
        self.resolved = resolve_settings({"fan_preset": "stock"}, DEFAULT_SAFETY, STOCK, RANGES)

    def sample(self):
        r = self.resolved
        power = r["power_limit_pct"]
        offset = r["clock_offset_mhz"]
        cooling = self.cooling_gain if r["fan_curve"] else 0.0
        hotspot = self.hotspot_base + power * 0.4 + offset * 0.02 - cooling
        if self.hard_at is not None:
            hotspot = max(hotspot, self.hard_at)
        edge = hotspot - 12.0
        fps = 100.0 * (1.0 + self.fps_clock_gain * offset) * (1.0 + 0.002 * power)
        return {
            "ts": time.time(),
            "edge_c": round(edge, 2),
            "hotspot_c": round(hotspot, 2),
            "power_w": round(160 + power * 1.5, 1),
            "clock_mhz": 2635 + offset,
            "fan_pct": 80.0 if r["fan_curve"] else 60.0,
            "fps": round(fps, 2),
            "loaded": True,
        }


def run(provider, **kwargs):
    return run_auto_tune(
        apply_fn=provider.apply,
        reset_fn=provider.reset,
        sample_fn=provider.sample,
        stock=STOCK,
        ranges=RANGES,
        safety=kwargs.pop("safety", DEFAULT_SAFETY),
        step_seconds=kwargs.pop("step_seconds", 0.035),
        **kwargs,
    )


class TunerTests(unittest.TestCase):
    def test_best_safe_profile_is_chosen(self):
        provider = FakeTunerProvider()
        result = run(provider)
        self.assertEqual(result["status"], "completed", result["message"])
        # Power +10 with cooling passes at 88.5 C. +50 MHz passes at 89.5 C.
        # +100 MHz would hit 90.5 C, so the tuner must stop at +50.
        self.assertEqual(result["best"]["clock_offset_mhz"], 50)
        self.assertEqual(result["best"]["power_limit_pct"], 10)
        self.assertIn("profile", result)
        self.assertEqual(result["profile"]["clock_offset_mhz"], 50)
        self.assertEqual(result["profile"]["voltage_offset_mv"], 0)
        self.assertIsNotNone(result["profile"]["fan_curve"])
        self.assertIsNotNone(result["fps_gain_pct"])
        self.assertGreater(result["fps_gain_pct"], 3.5)
        self.assertLess(result["fps_gain_pct"], 4.5)
        self.assertEqual(provider.resolved["clock_offset_mhz"], 50)
        self.assertEqual(provider.resolved["power_limit_pct"], 10)
        labels = [(t["kind"], t["result"]) for t in result["trials"]]
        self.assertEqual(labels[0], ("baseline", "baseline"))
        self.assertIn(("clock", "thermal_stop"), labels)
        self.assertLessEqual(result["peak_hotspot_c"], DEFAULT_SAFETY["hotspot_target_c"])

    def test_hard_limit_aborts_and_resets(self):
        provider = FakeTunerProvider(hard_at=101.0)
        result = run(provider)
        self.assertEqual(result["status"], "failed")
        self.assertIn("hard thermal limit", result["message"].lower())
        self.assertIsNone(result["profile"])
        self.assertGreaterEqual(provider.reset_count, 1)
        # After the aborted trial, the provider must be back on stock settings.
        self.assertIsNone(provider.resolved["fan_curve"])
        self.assertEqual(provider.resolved["power_limit_pct"], 0)

    def test_lower_power_is_used_when_max_power_is_too_hot(self):
        # Base 87.5, cooling -3, power +10 => 88.5 (pass) is too cool to force
        # the fallback. Raise base so +10 hits the target and +5 passes.
        safety = DEFAULT_SAFETY
        provider = FakeTunerProvider(hotspot_base=89.0, cooling_gain=3.0)
        # +10% power => 89 + 4 - 3 = 90.0 => thermal stop. 0% power => 86.0 pass.
        result = run(provider, safety=safety)
        self.assertEqual(result["status"], "completed", result["message"])
        self.assertEqual(result["best"]["power_limit_pct"], 0)
        results = [(t["power_limit_pct"], t["result"]) for t in result["trials"] if t["kind"] == "power"]
        self.assertEqual(results[0], (10, "thermal_stop"))
        self.assertEqual(results[1][1], "pass")
        # +200 MHz lands exactly on the 90 C target, so the tuner keeps +150 MHz.
        self.assertEqual(result["best"]["clock_offset_mhz"], 150)

    def test_no_clock_gain_keeps_base_clock(self):
        provider = FakeTunerProvider(fps_clock_gain=0.0)
        result = run(provider)
        self.assertEqual(result["status"], "completed", result["message"])
        self.assertEqual(result["best"]["clock_offset_mhz"], 0)
        self.assertEqual(result["best"]["power_limit_pct"], 10)
        clock_trials = [t for t in result["trials"] if t["kind"] == "clock"]
        self.assertEqual(clock_trials[0]["result"], "no_gain")
        self.assertEqual(provider.resolved["clock_offset_mhz"], 0)

    def test_cancel_calls_reset(self):
        provider = FakeTunerProvider()
        stop = threading.Event()

        def progress(update):
            if update.get("phase") == "baseline":
                stop.set()

        result = run(provider, progress_cb=progress, stop_event=stop)
        self.assertEqual(result["status"], "cancelled")
        self.assertIsNone(result["profile"])
        self.assertGreaterEqual(provider.reset_count, 1)
        self.assertIsNone(provider.resolved["fan_curve"])

    def test_progress_includes_live_trials(self):
        provider = FakeTunerProvider()
        seen = []

        def progress(update):
            seen.append((update["phase"], len(update.get("trials") or [])))

        result = run(provider, progress_cb=progress)
        self.assertEqual(result["status"], "completed")
        self.assertTrue(any(count >= 1 for _, count in seen))
        self.assertEqual(seen[-1][0], "done")


class StabilityFake(FakeTunerProvider):
    """Fake card that can change behavior during the stability window."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.in_stability = False
        self.fps_factor = 1.0
        self.hotspot_add = 0.0
        self.hotspot_only_add = 0.0
        self.raise_sample = False
        self.no_temps = False

    def sample(self):
        if self.raise_sample:
            raise RuntimeError("sensor bus busy")
        data = super().sample()
        if self.no_temps:
            data["edge_c"] = None
            data["hotspot_c"] = None
            return data
        if self.in_stability:
            if data.get("fps") is not None:
                data["fps"] = round(data["fps"] * self.fps_factor, 2)
            if self.hotspot_add:
                data["hotspot_c"] = round(data["hotspot_c"] + self.hotspot_add, 2)
                data["edge_c"] = round(data["edge_c"] + self.hotspot_add, 2)
            if self.hotspot_only_add:
                data["hotspot_c"] = round(data["hotspot_c"] + self.hotspot_only_add, 2)
        return data


def run_with_stability(provider, rollback_fn=None, reset_fn=None, step_seconds=0.035, stability_seconds=0.06):
    phase = {"name": ""}
    original_apply = provider.apply

    def apply_fn(profile):
        provider.in_stability = phase["name"] == "finalizing"
        original_apply(profile)

    def progress(update):
        phase["name"] = update["phase"]

    return run_auto_tune(
        apply_fn=apply_fn,
        reset_fn=reset_fn or provider.reset,
        sample_fn=provider.sample,
        stock=STOCK,
        ranges=RANGES,
        safety=DEFAULT_SAFETY,
        step_seconds=step_seconds,
        stability_seconds=stability_seconds,
        progress_cb=progress,
        rollback_fn=rollback_fn,
        rollback_label="Previous Safe",
    )


class StabilityCheckTests(unittest.TestCase):
    def test_stability_check_passes_and_is_reported(self):
        provider = StabilityFake()
        result = run_with_stability(provider)
        self.assertEqual(result["status"], "completed", result["message"])
        self.assertIn("Stability check passed", result["message"])
        stability = result["stability"]
        self.assertIsNotNone(stability["avg_fps"])
        self.assertLess(stability["fps_drop_pct"], stability["fps_drop_limit_pct"])
        self.assertFalse(stability["temp_approach"])
        self.assertFalse(stability["fps_dropped"])
        self.assertEqual(result["best"]["clock_offset_mhz"], 50)
        self.assertEqual(provider.resolved["clock_offset_mhz"], 50)

    def test_fps_drop_during_stability_restores_previous_profile(self):
        provider = StabilityFake()
        provider.fps_factor = 0.80
        restored = []

        def rollback_fn():
            restored.append(True)
            provider.apply({
                "id": "previous",
                "fan_preset": "stock",
                "clock_offset_mhz": 0,
                "power_limit_pct": -10,
                "voltage_offset_mv": 0,
            })

        result = run_with_stability(provider, rollback_fn=rollback_fn)
        self.assertEqual(result["status"], "rolled_back", result["message"])
        self.assertIsNone(result["profile"])
        self.assertEqual(restored, [True])
        self.assertEqual(provider.reset_count, 0)
        self.assertEqual(provider.resolved["power_limit_pct"], -10)
        self.assertIsNone(provider.resolved["fan_curve"])
        self.assertTrue(result["stability"]["fps_dropped"])
        self.assertGreaterEqual(result["stability"]["fps_drop_pct"], 3.0)
        self.assertIn("FPS dropped", result["message"])
        self.assertIn("previous safe profile", result["message"].lower())
        self.assertIn("not saved", result["message"])
        self.assertEqual(result["rolled_back_to"], "Previous Safe")

    def test_hotspot_approaching_limit_restores_previous_profile(self):
        provider = StabilityFake()
        provider.hotspot_only_add = 8.0  # best 89.5 -> 97.5 C, under 100 but within 3 C
        restored = []

        def rollback_fn():
            restored.append(True)
            provider.apply({
                "id": "previous",
                "fan_preset": "stock",
                "clock_offset_mhz": 0,
                "power_limit_pct": -5,
                "voltage_offset_mv": 0,
            })

        result = run_with_stability(provider, rollback_fn=rollback_fn)
        self.assertEqual(result["status"], "rolled_back", result["message"])
        self.assertEqual(len(restored), 1)
        self.assertTrue(result["stability"]["temp_approach"])
        self.assertFalse(result["stability"]["fps_dropped"])
        self.assertIn("approached the safety limits", result["message"])
        self.assertEqual(provider.resolved["power_limit_pct"], -5)

    def test_failed_previous_profile_restore_falls_back_to_factory(self):
        provider = StabilityFake()
        provider.fps_factor = 0.80

        def broken_rollback():
            raise RuntimeError("previous profile rejected")

        result = run_with_stability(provider, rollback_fn=broken_rollback)
        self.assertEqual(result["status"], "rolled_back", result["message"])
        self.assertTrue(result["reset_ok"])
        self.assertGreaterEqual(provider.reset_count, 1)
        self.assertEqual(provider.resolved["power_limit_pct"], 0)
        self.assertIn("factory settings were restored", result["message"].lower())
        self.assertIn("previous profile rejected", result["message"])

    def test_sample_exception_fails_safely_and_resets(self):
        provider = FakeTunerProvider()

        def broken_sample():
            raise RuntimeError("sensor bus busy")

        provider.sample = broken_sample
        result = run(provider)
        self.assertEqual(result["status"], "failed")
        self.assertIn("Could not read GPU sensors", result["message"])
        self.assertIn("sensor bus busy", result["message"])
        self.assertGreaterEqual(provider.reset_count, 1)
        self.assertTrue(result["reset_ok"])

    def test_no_temperature_reading_fails_the_trial(self):
        provider = StabilityFake()
        provider.no_temps = True
        result = run_with_stability(provider)
        self.assertEqual(result["status"], "failed")
        self.assertIn("No valid temperature reading", result["message"])
        self.assertIsNone(result["profile"])
        self.assertGreaterEqual(provider.reset_count, 1)

    def test_failed_reset_is_reported_not_hidden(self):
        provider = StabilityFake(hard_at=101.0)

        def broken_reset():
            provider.reset_count += 1
            raise RuntimeError("driver busy")

        result = run_with_stability(provider, reset_fn=broken_reset)
        self.assertEqual(result["status"], "failed")
        self.assertIn("Factory reset FAILED", result["message"])
        self.assertIn("driver busy", result["message"])
        self.assertNotIn("Factory settings were restored.", result["message"])
        self.assertFalse(result["reset_ok"])
        self.assertGreaterEqual(provider.reset_count, 1)


if __name__ == "__main__":
    unittest.main()
