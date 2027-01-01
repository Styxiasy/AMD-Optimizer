import copy
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.profiles import make_custom_profile  # noqa: E402
from engine.safety import (  # noqa: E402
    DEFAULT_SAFETY,
    clock_step_mhz,
    fan_curve,
    max_clock_offset_mhz,
    resolve_settings,
    safety_status,
    sanitize_fan_curve,
    validate_safety,
)

STOCK = {"clock_mhz": 2635, "voltage_mv": 1150, "power_limit_pct": 0}
RANGES = {
    "clock": {"min": 2300, "max": 2950, "step": 25},
    "voltage": {"min": 900, "max": 1200, "step": 5},
    "power": {"min": -20, "max": 20, "step": 1},
}


class SafetyTests(unittest.TestCase):
    def test_defaults_are_valid(self):
        self.assertEqual(validate_safety(DEFAULT_SAFETY), DEFAULT_SAFETY)

    def test_validate_rejects_out_of_range(self):
        with self.assertRaises(ValueError):
            validate_safety({"hotspot_limit_c": 120})
        with self.assertRaises(ValueError):
            validate_safety({"power_limit_cap_pct": 30})
        with self.assertRaises(ValueError):
            validate_safety({"edge_target_c": 84, "edge_limit_c": 85})
        with self.assertRaises(ValueError):
            validate_safety({"hotspot_target_c": 100, "hotspot_limit_c": 100})
        with self.assertRaises(ValueError):
            validate_safety({"thermal_guard": "yes"})

    def test_validate_partial_update_keeps_base(self):
        result = validate_safety({"power_limit_cap_pct": 5})
        self.assertEqual(result["power_limit_cap_pct"], 5.0)
        self.assertEqual(result["hotspot_limit_c"], DEFAULT_SAFETY["hotspot_limit_c"])

    def test_fan_curves_are_monotonic_and_reach_max_at_limit(self):
        for preset in ("quiet", "balanced", "aggressive"):
            curve = fan_curve(preset, DEFAULT_SAFETY)
            self.assertEqual(len(curve), 9)
            temps = [p[0] for p in curve]
            speeds = [p[1] for p in curve]
            self.assertEqual(temps, sorted(temps))
            self.assertEqual(len(set(temps)), len(temps))
            self.assertEqual(speeds, sorted(speeds))
            self.assertEqual(temps[-1], int(DEFAULT_SAFETY["edge_limit_c"]))
            self.assertEqual(speeds[-1], int(DEFAULT_SAFETY["max_fan_pct"]))
            self.assertGreaterEqual(min(speeds), 0)
            self.assertLessEqual(max(speeds), DEFAULT_SAFETY["max_fan_pct"])
        self.assertIsNone(fan_curve("stock", DEFAULT_SAFETY))

    def test_default_min_fan_allows_a_stop_zone(self):
        self.assertEqual(DEFAULT_SAFETY["min_fan_pct"], 20.0)
        self.assertEqual(DEFAULT_SAFETY["fan_stop_c"], 50.0)

    def test_quiet_and_balanced_start_with_the_fan_stopped(self):
        for preset in ("quiet", "balanced"):
            curve = fan_curve(preset, DEFAULT_SAFETY)
            self.assertEqual(curve[0][1], 0)
            self.assertGreater(curve[1][1], 0)
            # The fan only starts climbing above the stop temperature.
            self.assertGreaterEqual(curve[0][0], DEFAULT_SAFETY["fan_stop_c"])
        quiet = fan_curve("quiet", DEFAULT_SAFETY)
        balanced = fan_curve("balanced", DEFAULT_SAFETY)
        # Quiet keeps the fan off five degrees longer than balanced.
        self.assertEqual(quiet[0][0], balanced[0][0] + 5)

    def test_aggressive_never_stops_the_fan(self):
        curve = fan_curve("aggressive", DEFAULT_SAFETY)
        self.assertEqual(curve[0][1], int(DEFAULT_SAFETY["min_fan_pct"]))
        self.assertEqual(curve[0][0], int(DEFAULT_SAFETY["fan_stop_c"]))

    def test_fan_stop_uses_the_hardware_minimum_when_it_cannot_stop(self):
        curve = fan_curve("balanced", DEFAULT_SAFETY, {"min": 30, "max": 100})
        self.assertEqual(curve[0][1], 30)
        curve = fan_curve("balanced", DEFAULT_SAFETY, {"min": 0, "max": 100})
        self.assertEqual(curve[0][1], 0)

    def test_curve_is_gentler_than_the_old_one(self):
        # No step in the balanced ramp may jump more than 15 points, and the
        # curve has to stay quiet through the middle of the range.
        curve = fan_curve("balanced", DEFAULT_SAFETY)
        speeds = [point[1] for point in curve]
        steps = [b - a for a, b in zip(speeds, speeds[1:])]
        self.assertLessEqual(max(steps[1:]), 15)
        at_70 = dict(curve)[72]
        self.assertLessEqual(at_70, 55)

    def test_sanitize_keeps_the_stop_zone_and_floors_the_rest(self):
        custom = [[40, 0], [50, 0], [60, 15], [70, 35], [85, 100]]
        clean = sanitize_fan_curve(custom, DEFAULT_SAFETY)
        self.assertEqual(clean[0][1], 0)          # below the stop temperature
        self.assertEqual(clean[1][1], 0)          # at the stop temperature
        self.assertGreaterEqual(clean[2][1], 20)  # floored above it
        self.assertEqual(clean[-1][1], int(DEFAULT_SAFETY["max_fan_pct"]))

    def test_validate_rejects_a_stop_temperature_too_close_to_the_target(self):
        with self.assertRaises(ValueError):
            validate_safety({"fan_stop_c": 70, "edge_target_c": 78})
        with self.assertRaises(ValueError):
            validate_safety({"fan_stop_c": 70})
        self.assertEqual(validate_safety({"fan_stop_c": 60})["fan_stop_c"], 60.0)

    def test_card_envelopes_pick_up_the_new_defaults(self):
        card = {"edge_target_c": 78.0, "edge_limit_c": 85.0, "min_fan_pct": 20.0}
        safety = validate_safety(card, base=card)
        self.assertEqual(safety["fan_stop_c"], DEFAULT_SAFETY["fan_stop_c"])
        self.assertEqual(safety["max_fan_pct"], DEFAULT_SAFETY["max_fan_pct"])

    def test_resolve_clamps_everything(self):
        profile = {
            "clock_offset_mhz": 10_000,
            "power_limit_pct": 100,
            "voltage_offset_mv": 100,
            "fan_preset": "aggressive",
        }
        resolved = resolve_settings(profile, DEFAULT_SAFETY, STOCK, RANGES)
        max_offset = max_clock_offset_mhz(DEFAULT_SAFETY, STOCK, RANGES)
        self.assertLessEqual(resolved["clock_offset_mhz"], max_offset)
        self.assertLessEqual(resolved["max_clock_mhz"], STOCK["clock_mhz"] + max_offset)
        self.assertEqual(resolved["power_limit_pct"], 10)
        self.assertEqual(resolved["voltage_mv"], STOCK["voltage_mv"])
        self.assertEqual(resolved["voltage_offset_mv"], 0)
        self.assertIsNotNone(resolved["fan_curve"])

    def test_resolve_negative_values_and_step_alignment(self):
        profile = {
            "clock_offset_mhz": 37,
            "power_limit_pct": -5,
            "voltage_offset_mv": -57,
            "fan_preset": "balanced",
        }
        resolved = resolve_settings(profile, DEFAULT_SAFETY, STOCK, RANGES)
        # 50 MHz auto-tune/search step means 37 floors to 0? No: profile resolution
        # uses the hardware step (25 MHz), so 37 floors to 25.
        self.assertEqual(resolved["clock_offset_mhz"], 25)
        self.assertEqual(resolved["power_limit_pct"], -5)
        self.assertEqual(resolved["voltage_offset_mv"], -55)
        self.assertEqual(resolved["voltage_mv"], STOCK["voltage_mv"] - 55)

    def test_clock_ceiling_respects_safety_and_hardware(self):
        safety = validate_safety({"max_clock_offset_pct": 10})
        self.assertAlmostEqual(max_clock_offset_mhz(safety, STOCK, RANGES), 263.5, places=1)
        tight_range = {"clock": {"min": 2300, "max": 2700, "step": 25}}
        self.assertEqual(max_clock_offset_mhz(safety, STOCK, tight_range), 65.0)
        self.assertEqual(clock_step_mhz(STOCK, RANGES), 50)

    def test_resolved_power_cannot_exceed_changed_cap(self):
        safety = validate_safety({"power_limit_cap_pct": 3})
        for requested in ("cap", 10, 20, 3):
            resolved = resolve_settings({"power_limit_pct": requested}, safety, STOCK, RANGES)
            self.assertEqual(resolved["power_limit_pct"], 3)
        resolved = resolve_settings({"power_limit_pct": -30}, safety, STOCK, RANGES)
        self.assertEqual(resolved["power_limit_pct"], -20)

    def test_safety_status_levels(self):
        ok = safety_status({"edge_c": 70, "hotspot_c": 85}, DEFAULT_SAFETY)
        self.assertEqual(ok["level"], "ok")
        watch = safety_status({"edge_c": 79, "hotspot_c": 88}, DEFAULT_SAFETY)
        self.assertEqual(watch["level"], "watch")
        danger = safety_status({"edge_c": 86, "hotspot_c": 95}, DEFAULT_SAFETY)
        self.assertEqual(danger["level"], "danger")
        # Edge 86 C is above the 85 C hard limit, so headroom is negative.
        self.assertLess(danger["edge_headroom_c"], 0)

    def test_custom_profile_validation(self):
        base = {
            "name": "Test profile",
            "clock_offset_mhz": 50,
            "power_limit_pct": 5,
            "voltage_offset_mv": -20,
            "fan_preset": "aggressive",
        }
        profile = make_custom_profile(base, DEFAULT_SAFETY, STOCK, RANGES)
        self.assertEqual(profile["clock_offset_mhz"], 50)
        self.assertEqual(profile["power_limit_pct"], 5)
        self.assertEqual(profile["voltage_offset_mv"], -20)
        self.assertEqual(profile["kind"], "custom")
        for bad in (
            {"name": ""},
            {"clock_offset_mhz": 999},
            {"clock_offset_mhz": 13},
            {"power_limit_pct": 50},
            {"voltage_offset_mv": 10},
            {"fan_preset": "jet"},
        ):
            data = copy.deepcopy(base)
            data.update(bad)
            with self.assertRaises(ValueError):
                make_custom_profile(data, DEFAULT_SAFETY, STOCK, RANGES)


if __name__ == "__main__":
    unittest.main()
