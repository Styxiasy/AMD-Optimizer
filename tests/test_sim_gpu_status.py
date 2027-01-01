"""Tests for the simulation GPU selector and status-payload contract.

Covers the --sim-gpu / PULSETUNE_SIM_GPU flow (the simulation backend can
model any AMD Radeon card instead of only the RX 6650 XT reference), the
version field in the status payload, and the lightweight history slice that
keeps the 1s poll cheap.
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import VERSION as APP_VERSION  # noqa: E402
from engine.manager import ConflictError, Manager  # noqa: E402


class SimGpuSelectorTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="pulsetune-simgpu-")

    def tearDown(self):
        import shutil

        shutil.rmtree(self._tmp, ignore_errors=True)

    def _manager(self, **kwargs):
        return Manager(
            mode="sim",
            data_dir=self._tmp,
            sim_thermal_scale=0.004,
            start_monitor=False,
            **kwargs,
        )

    def test_default_sim_uses_rx_6650_xt_reference(self):
        manager = self._manager()
        self.assertEqual(manager.info["name"], "AMD Radeon RX 6650 XT")
        self.assertTrue(manager.card["matched"])

    def test_sim_gpu_name_models_the_requested_card(self):
        manager = self._manager(sim_gpu_name="AMD Radeon RX 7900 XTX")
        self.assertEqual(manager.info["name"], "AMD Radeon RX 7900 XTX")
        self.assertTrue(manager.card["matched"])
        self.assertEqual(manager.card["profile"], "RX 7900 XTX")
        # The simulation model derives stock clock, power, and VRAM from the
        # requested card, not the reference card.
        self.assertEqual(manager.card["board_power_w"], 355.0)
        self.assertEqual(manager.card["vram_gb"], 24)
        self.assertEqual(manager.info["stock"]["clock_mhz"], 2450)

    def test_sim_gpu_name_unknown_falls_back_to_generic_envelope(self):
        manager = self._manager(sim_gpu_name="AMD Radeon RX 0000 Unknown")
        self.assertEqual(manager.info["name"], "AMD Radeon RX 0000 Unknown")
        self.assertFalse(manager.card["matched"])
        self.assertIsNotNone(manager.card["safety"])

    def test_sim_gpu_name_does_not_affect_saved_safety_envelope(self):
        manager = self._manager(sim_gpu_name="AMD Radeon RX 6600")
        # The card envelope only seeds defaults; validated settings win.
        self.assertTrue(manager.card["matched"])
        self.assertIn("edge_limit_c", manager.safety)


class SavedEnvelopeMigrationTests(unittest.TestCase):
    """A 1.4.2 envelope moves onto the 1.4.3 fan defaults."""

    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="pulsetune-migrate-")

    def tearDown(self):
        import shutil

        shutil.rmtree(self._tmp, ignore_errors=True)

    def _manager_with_saved_safety(self, safety):
        import json

        path = Path(self._tmp) / "state.json"
        path.write_text(json.dumps({"safety": safety}), encoding="utf-8")
        return Manager(
            mode="sim",
            data_dir=self._tmp,
            sim_thermal_scale=0.004,
            start_monitor=False,
        )

    def test_old_floor_and_missing_stop_zone_are_upgraded(self):
        manager = self._manager_with_saved_safety(
            {
                "edge_target_c": 78.0,
                "edge_limit_c": 85.0,
                "hotspot_target_c": 90.0,
                "hotspot_limit_c": 100.0,
                "power_limit_cap_pct": 10.0,
                "max_clock_offset_pct": 8.0,
                "max_fan_pct": 100.0,
                "min_fan_pct": 35.0,
                "thermal_guard": True,
            }
        )
        self.assertEqual(manager.safety["min_fan_pct"], 20.0)
        self.assertEqual(manager.safety["fan_stop_c"], 50.0)
        manager.stop()

    def test_a_chosen_minimum_is_kept(self):
        manager = self._manager_with_saved_safety({"min_fan_pct": 45.0})
        self.assertEqual(manager.safety["min_fan_pct"], 45.0)
        self.assertEqual(manager.safety["fan_stop_c"], 50.0)
        manager.stop()


class StatusPayloadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.mkdtemp(prefix="pulsetune-status-")
        self.manager = Manager(
            mode="sim",
            data_dir=self._tmp,
            sim_thermal_scale=0.004,
            start_monitor=False,
        )

    def tearDown(self):
        import shutil

        shutil.rmtree(self._tmp, ignore_errors=True)
        self.manager.stop()

    def test_status_reports_the_package_version(self):
        status = self.manager.status()
        self.assertEqual(status.get("version"), APP_VERSION)

    def test_status_history_reuses_stored_entries_without_deepcopy(self):
        # The history slice must be cheap: the same sample dicts the monitor
        # stored, not a deep copy per poll.
        self.assertTrue(self.manager.history, "expected at least one stored sample")
        status = self.manager.status()
        self.assertIsInstance(status["history"], list)
        self.assertGreater(len(status["history"]), 0)
        stored_last = self.manager.history[-1]
        self.assertIs(status["history"][-1], stored_last)

    def test_start_auto_tune_twice_raises_conflict(self):
        self.manager.start_auto_tune({"step_seconds": 0.1, "use_builtin_load": False})
        try:
            with self.assertRaises(ConflictError):
                self.manager.start_auto_tune(
                    {"step_seconds": 0.1, "use_builtin_load": False}
                )
        finally:
            self.manager.cancel_auto_tune()


if __name__ == "__main__":
    unittest.main()
