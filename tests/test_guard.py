import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.guard import ThermalGuard, emergency_profile  # noqa: E402
from engine.safety import DEFAULT_SAFETY, validate_safety  # noqa: E402

OK_SAMPLE = {"edge_c": 70.0, "hotspot_c": 84.0}
WATCH_SAMPLE = {"edge_c": 79.0, "hotspot_c": 88.0}
DANGER_SAMPLE = {"edge_c": 84.0, "hotspot_c": 101.0}


class GuardTests(unittest.TestCase):
    def test_starts_ok(self):
        guard = ThermalGuard()
        decision = guard.evaluate(OK_SAMPLE, DEFAULT_SAFETY)
        self.assertEqual(decision.level, "ok")
        self.assertEqual(decision.action, "none")
        self.assertEqual(guard.state, "ok")

    def test_watch_does_not_act(self):
        guard = ThermalGuard()
        decision = guard.evaluate(WATCH_SAMPLE, DEFAULT_SAFETY)
        self.assertEqual(decision.level, "watch")
        self.assertEqual(decision.action, "none")
        self.assertEqual(guard.state, "watch")

    def test_first_danger_degrades_then_falls_back(self):
        guard = ThermalGuard()
        first = guard.evaluate(DANGER_SAMPLE, DEFAULT_SAFETY)
        self.assertEqual(first.level, "danger")
        self.assertEqual(first.action, "degrade")
        self.assertEqual(guard.state, "degraded")
        actions = []
        for _ in range(6):
            actions.append(guard.evaluate(DANGER_SAMPLE, DEFAULT_SAFETY).action)
        self.assertEqual(actions[0], "none")
        self.assertIn("fallback", actions)
        self.assertEqual(guard.state, "fallback")

    def test_recovery_requires_cool_window(self):
        guard = ThermalGuard()
        self.assertEqual(guard.evaluate(DANGER_SAMPLE, DEFAULT_SAFETY).action, "degrade")
        recovered = False
        for _ in range(20):
            decision = guard.evaluate(OK_SAMPLE, DEFAULT_SAFETY)
            if decision.recovered:
                recovered = True
                break
        self.assertTrue(recovered)
        self.assertEqual(guard.state, "ok")
        self.assertFalse(guard.degraded)
        self.assertFalse(guard.fallback)

    def test_disabled_guard_never_acts(self):
        safety = validate_safety({"thermal_guard": False})
        guard = ThermalGuard()
        for _ in range(10):
            decision = guard.evaluate(DANGER_SAMPLE, safety)
            self.assertEqual(decision.action, "none")
        self.assertEqual(guard.state, "ok")

    def test_emergency_profile_within_limits(self):
        safety = DEFAULT_SAFETY
        emergency = emergency_profile()
        self.assertLess(emergency["power_limit_pct"], 0)
        self.assertEqual(emergency["clock_offset_mhz"], 0)
        self.assertEqual(emergency["voltage_offset_mv"], 0)
        self.assertEqual(emergency["fan_preset"], "aggressive")
        self.assertGreaterEqual(safety["power_limit_cap_pct"] + emergency["power_limit_pct"], -20 + 10)


if __name__ == "__main__":
    unittest.main()
