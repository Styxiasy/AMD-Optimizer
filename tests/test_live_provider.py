"""Live ADLX hardening, smoke test, and manager fail-safe tests.

No AMD hardware is used here. A fake module mirrors the official amd-adlx
surface and records every call, so the tests can prove the smoke test and the
preflight checks never call reset or tuning setters when a driver call is
missing or rejected.
"""
import copy
import shutil
import subprocess
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.adlx_live import (  # noqa: E402
    AdlxProvider,
    ProviderError,
    ProviderUnavailable,
    run_hardware_smoke_test,
)
from engine.manager import Manager  # noqa: E402
from engine.providers import SimProvider  # noqa: E402
from engine.safety import DEFAULT_SAFETY, resolve_settings  # noqa: E402

WRITE_CALLS = {
    "ResetToFactory",
    "SetPowerLimit",
    "SetGPUVoltage",
    "SetGPUMaxFrequency",
    "SetFanTuningStates",
    "SetTemperature",
    "SetFanSpeed",
}


class FakeResult:
    def __init__(self, name):
        self.name = name

    def __str__(self):
        return f"ADLX_RESULT.{self.name}"


def make_adlx(**options):
    """Build a fake ADLX module. options mirror amd-adlx objects and results."""
    calls = []
    adlx = types.SimpleNamespace()
    adlx.__version__ = "1.0.4"
    adlx.calls = calls

    init_result = options.get("init_result", "ADLX_OK")
    reset_results = list(options.get("reset_results", ["ADLX_OK"]))
    setter_results = options.get("setter_results", {})
    support = {"gfx": True, "power": True, "fan": True, **options.get("support", {})}
    metric_values = {
        "GPUTemperature": 62.0,
        "GPUHotspotTemperature": 74.0,
        "GPUClockSpeed": 2500,
        "GPUVRAMClockSpeed": 1750,
        "GPUPower": 150.0,
        "GPUTotalBoardPower": 160.0,
        "GPUFanSpeed": 1800,
        "GPUFanDuty": 50.0,
        "GPUVRAM": 3000,
        "GPUVoltage": 1100,
        "GPUUsage": 90.0,
        **options.get("metrics", {}),
    }
    gpu_name = options.get("gpu_name", "AMD Radeon RX 6650 XT")

    def result_for(method):
        return FakeResult(setter_results.get(method, "ADLX_OK"))

    # ---- GPU ---------------------------------------------------------------
    gpu = types.SimpleNamespace()
    gpu.Name = lambda: gpu_name
    gpu.DeviceId = lambda: "0x73EF"
    gpu.Type = lambda: "GPUTYPE_DISCRETE"
    gpu.TotalVRAM = lambda: 8192

    # ---- manual graphics tuning -------------------------------------------
    gfx1 = types.SimpleNamespace()
    gfx1.GetGPUTuningRanges = lambda: {
        "frequency_range": {"min_value": 2300, "max_value": 2950, "step": 25},
        "voltage_range": {"min_value": 900, "max_value": 1200, "step": 5},
    }
    gfx2 = types.SimpleNamespace()
    gfx2.GetGPUMaxFrequencyRange = lambda: {"min_value": 2300, "max_value": 2950, "step": 25}
    gfx2.GetGPUMaxFrequencyDefault = lambda: 2635
    gfx2.GetGPUMaxFrequency = lambda: 2635
    gfx2.GetGPUVoltageRange = lambda: {"min_value": 900, "max_value": 1200, "step": 5}
    gfx2.GetGPUVoltageDefault = lambda: 1150
    gfx2.GetGPUVoltage = lambda: 1150
    gfx2.SetGPUMaxFrequency = lambda value: (calls.append("SetGPUMaxFrequency"), result_for("SetGPUMaxFrequency"))[1]
    gfx2.SetGPUVoltage = lambda value: (calls.append("SetGPUVoltage"), result_for("SetGPUVoltage"))[1]

    # ---- manual power tuning ----------------------------------------------
    power = types.SimpleNamespace()
    power.GetPowerLimitRange = lambda: {"min_value": -20, "max_value": 20, "step": 1}
    power.GetPowerLimitDefault = lambda: 0
    power.GetPowerLimit = lambda: 0
    power.SetPowerLimit = lambda value: (calls.append("SetPowerLimit"), result_for("SetPowerLimit"))[1]

    # ---- manual fan tuning -------------------------------------------------
    fan = types.SimpleNamespace()
    fan.GetFanTuningRanges = lambda: {
        "speed_range": {"min_value": 0, "max_value": 100, "step": 1},
        "temperature_range": {"min_value": 30, "max_value": 100, "step": 1},
    }
    fan_state_holder = {}

    def make_fan_states():
        states = []
        for _ in range(6):
            state = types.SimpleNamespace()
            state.SetTemperature = lambda value: calls.append("SetTemperature")
            state.SetFanSpeed = lambda value: calls.append("SetFanSpeed")
            states.append(state)
        fan_state_holder["states"] = states
        return states

    fan.GetFanTuningStates = lambda: make_fan_states()
    fan.GetDefaultFanTuningStates = lambda: make_fan_states()
    fan.SetFanTuningStates = lambda states: (calls.append("SetFanTuningStates"), result_for("SetFanTuningStates"))[1]

    # ---- tuning service ----------------------------------------------------
    tuning = types.SimpleNamespace()
    tuning.IsSupportedManualGFXTuning = lambda g: support["gfx"]
    tuning.IsSupportedManualPowerTuning = lambda g: support["power"]
    tuning.IsSupportedManualFanTuning = lambda g: support["fan"]
    tuning.GetManualGFXTuning1 = lambda g: gfx1 if support["gfx"] else None
    tuning.GetManualGFXTuning2 = lambda g: gfx2 if support["gfx"] else None
    tuning.GetManualPowerTuning = lambda g: power if support["power"] else None
    tuning.GetManualFanTuning = lambda g: fan if support["fan"] else None

    def reset_to_factory(gpu_arg):
        calls.append("ResetToFactory")
        name = reset_results.pop(0) if reset_results else "ADLX_OK"
        return FakeResult(name)

    tuning.ResetToFactory = reset_to_factory
    tuning.IsAtFactory = lambda g: options.get("at_factory", True)

    # ---- performance monitoring -------------------------------------------
    metrics = types.SimpleNamespace()
    for name, value in metric_values.items():
        setattr(metrics, name, (lambda v=value: v))

    fps_obj = types.SimpleNamespace()
    fps_obj.FPS = lambda: options.get("fps", 0)

    pms = types.SimpleNamespace()
    pms.GetCurrentGPUMetrics = lambda g: None if options.get("metrics_none") else metrics
    pms.GetCurrentFPS = lambda: fps_obj

    # ---- system and helper -------------------------------------------------
    system = types.SimpleNamespace()
    system.GetGPUs = lambda: [gpu]
    system.GetGPUTuningServices = lambda: tuning if options.get("tuning_service", True) else None
    system.GetPerformanceMonitoringServices = lambda: pms if options.get("pms_service", True) else None

    helper = types.SimpleNamespace()
    helper.Initialize = lambda: (calls.append("Initialize"), FakeResult(init_result))[1]
    helper.Terminate = lambda: calls.append("Terminate")
    helper.QueryVersion = lambda: "2024.1"
    helper.GetSystemServices = lambda: system

    adlx.ADLXHelper = lambda: helper
    adlx._objects = {
        "tuning": tuning,
        "gfx1": gfx1,
        "gfx2": gfx2,
        "power": power,
        "fan": fan,
        "pms": pms,
        "metrics": metrics,
        "helper": helper,
        "system": system,
    }
    adlx._fan_states = fan_state_holder

    for dotted in options.get("missing", ()):
        obj_name, attr = dotted.split(".", 1)
        delattr(adlx._objects[obj_name], attr)
    return adlx


def ok_profile(**overrides):
    profile = {
        "id": "test",
        "name": "Test profile",
        "clock_offset_mhz": 0,
        "power_limit_pct": 0,
        "voltage_offset_mv": 0,
        "fan_preset": "stock",
    }
    profile.update(overrides)
    return profile


class FakeLiveProvider:
    """A tiny live-mode provider used to test Manager fail-safe behavior."""

    mode = "live"
    tuning_blocked_reason = None

    def __init__(self):
        sim = SimProvider(thermal_time_scale=0.01)
        self._info = sim.info()
        self._info["backend"] = "Fake ADLX (test)"
        self._info["is_simulation"] = False
        self._info.pop("capabilities", None)
        self._sim = sim
        self.fail_reset = False
        self.fail_sample = False
        self.reset_calls = 0
        self.apply_calls = []

    def info(self):
        return copy.deepcopy(self._info)

    def reset(self):
        self.reset_calls += 1
        if self.fail_reset:
            raise ProviderError(
                "ADLX rejected factory reset (ResetToFactory): ADLX_FAIL.",
                stage="reset",
                call="ResetToFactory",
                result="ADLX_FAIL",
                hint="Reset tuning in AMD Software: Adrenalin.",
            )
        self.tuning_blocked_reason = None
        resolved = resolve_settings(
            {"id": "stock"}, DEFAULT_SAFETY, self._info["stock"], self._info["ranges"]
        )
        return {"applied": copy.deepcopy(resolved), "warnings": []}

    def apply(self, profile, safety):
        if self.tuning_blocked_reason:
            raise ProviderError(
                f"Tuning is blocked: {self.tuning_blocked_reason}",
                stage="apply",
                hint="Reset to stock first.",
            )
        resolved = resolve_settings(profile, safety, self._info["stock"], self._info["ranges"])
        self.apply_calls.append(copy.deepcopy(resolved))
        return {"applied": copy.deepcopy(resolved), "warnings": []}

    def sample(self, workload=None):
        if self.fail_sample:
            raise ProviderError(
                "GPU temperature reading is missing (GPUTemperature returned no value).",
                stage="sensor",
                call="GPUTemperature",
                result="NO_TEMPERATURE",
                hint="Run the read-only smoke test.",
            )
        return {
            "ts": time.time(),
            "edge_c": 62.0,
            "hotspot_c": 74.0,
            "fan_pct": 45.0,
            "fan_rpm": 1400,
            "power_w": 120.0,
            "clock_mhz": 2500,
            "voltage_mv": 1100,
            "usage_pct": 90.0,
            "vram_used_mb": 4000,
            "vram_total_mb": 8192,
            "vram_clock_mhz": 1750,
            "fps": None,
        }

    def run_smoke_test(self, sample_count=3, interval=0.35):
        return {"id": "fake-smoke", "status": "pass", "read_only": True, "checks": []}

    def close(self):
        pass


class AdlxProviderTests(unittest.TestCase):
    def test_smoke_test_is_read_only_and_passes_on_full_fake(self):
        adlx = make_adlx()
        report = run_hardware_smoke_test(adlx, sample_count=2, interval=0)
        self.assertEqual(report["status"], "pass", report)
        self.assertTrue(report["read_only"])
        self.assertEqual(report["mode"], "live")
        self.assertEqual(report["adlx_version"], "2024.1")
        self.assertEqual(report["package_version"], "1.0.4")
        self.assertEqual(report["sample_count"], 2)
        checks = {check["id"]: check for check in report["checks"]}
        self.assertEqual(checks["read-only"]["status"], "pass")
        self.assertEqual(checks["temperature"]["status"], "pass")
        self.assertEqual(checks["hotspot"]["status"], "pass")
        writes = WRITE_CALLS.intersection(adlx.calls)
        self.assertEqual(writes, set(), adlx.calls)
        self.assertIn("Initialize", adlx.calls)
        self.assertIn("Terminate", adlx.calls)

    def test_smoke_test_reports_missing_setter_without_calling_reset(self):
        adlx = make_adlx(missing=("power.SetPowerLimit",))
        report = run_hardware_smoke_test(adlx, sample_count=1, interval=0)
        self.assertEqual(report["status"], "fail")
        checks = {check["id"]: check for check in report["checks"]}
        self.assertEqual(checks["power-tuning"]["status"], "fail")
        self.assertIn("SetPowerLimit", checks["power-tuning"]["detail"])
        self.assertIn("missing", checks["power-tuning"]["detail"].lower())
        self.assertEqual(checks["read-only"]["status"], "pass")
        self.assertEqual(WRITE_CALLS.intersection(adlx.calls), set(), adlx.calls)

    def test_smoke_test_reports_initialize_rejection(self):
        adlx = make_adlx(init_result="ADLX_ADL_INIT_ERROR")
        report = run_hardware_smoke_test(adlx, sample_count=1, interval=0)
        self.assertEqual(report["status"], "fail")
        checks = {check["id"]: check for check in report["checks"]}
        self.assertEqual(checks["adlx-init"]["status"], "fail")
        self.assertIn("ADLX_ADL_INIT_ERROR", checks["adlx-init"]["detail"])
        self.assertTrue(checks["adlx-init"]["hint"])
        self.assertEqual(WRITE_CALLS.intersection(adlx.calls), set())

    def test_smoke_test_reports_missing_temperature(self):
        adlx = make_adlx(missing=("metrics.GPUTemperature",))
        report = run_hardware_smoke_test(adlx, sample_count=1, interval=0)
        self.assertEqual(report["status"], "fail")
        checks = {check["id"]: check for check in report["checks"]}
        self.assertEqual(checks["temperature"]["status"], "fail")
        self.assertIn("GPUTemperature", checks["temperature"]["detail"])

    def test_smoke_test_accepts_missing_optional_hotspot_with_warning(self):
        adlx = make_adlx(missing=("metrics.GPUHotspotTemperature",))
        report = run_hardware_smoke_test(adlx, sample_count=1, interval=0)
        self.assertEqual(report["status"], "warn", report)
        checks = {check["id"]: check for check in report["checks"]}
        self.assertEqual(checks["hotspot"]["status"], "warn")
        self.assertEqual(checks["temperature"]["status"], "pass")

    def test_missing_tuning_service_fails_live_start_but_smoke_diagnoses_it(self):
        adlx = make_adlx(tuning_service=False)
        report = run_hardware_smoke_test(adlx, sample_count=1, interval=0)
        self.assertEqual(report["status"], "fail")
        checks = {check["id"]: check for check in report["checks"]}
        self.assertEqual(checks["tuning-service"]["status"], "fail")

        adlx2 = make_adlx(tuning_service=False)
        with self.assertRaises(ProviderUnavailable) as caught:
            AdlxProvider(adlx_module=adlx2)
        self.assertIn("missing required functions", str(caught.exception).lower())
        self.assertEqual(WRITE_CALLS.intersection(adlx2.calls), set())

    def test_missing_reset_blocks_live_start_with_named_call(self):
        adlx = make_adlx(missing=("tuning.ResetToFactory",))
        with self.assertRaises(ProviderUnavailable) as caught:
            AdlxProvider(adlx_module=adlx)
        self.assertIn("ResetToFactory", str(caught.exception))
        self.assertEqual(WRITE_CALLS.intersection(adlx.calls), set())

    def test_missing_clock_setter_fails_preflight_before_any_write(self):
        adlx = make_adlx(missing=("gfx2.SetGPUMaxFrequency",))
        provider = AdlxProvider(adlx_module=adlx)
        self.assertFalse(provider.info()["capabilities"]["clock"])
        with self.assertRaises(ProviderError) as caught:
            provider.apply(ok_profile(clock_offset_mhz=50), DEFAULT_SAFETY)
        message = str(caught.exception)
        self.assertIn("SetGPUMaxFrequency", message)
        self.assertIn("No settings were changed", message)
        self.assertEqual(caught.exception.stage, "apply")
        self.assertEqual(WRITE_CALLS.intersection(adlx.calls), set(), adlx.calls)
        provider.close()

    def test_missing_power_setter_fails_preflight_before_any_write(self):
        adlx = make_adlx(missing=("power.SetPowerLimit",))
        provider = AdlxProvider(adlx_module=adlx)
        with self.assertRaises(ProviderError) as caught:
            provider.apply(ok_profile(power_limit_pct=10, fan_preset="aggressive"), DEFAULT_SAFETY)
        message = str(caught.exception)
        self.assertIn("SetPowerLimit", message)
        self.assertIn("No settings were changed", message)
        self.assertEqual(WRITE_CALLS.intersection(adlx.calls), set(), adlx.calls)
        provider.close()

    def test_rejected_setter_rolls_back_to_factory(self):
        adlx = make_adlx(setter_results={"SetPowerLimit": "ADLX_FAIL"})
        provider = AdlxProvider(adlx_module=adlx)
        with self.assertRaises(ProviderError) as caught:
            provider.apply(ok_profile(power_limit_pct=10), DEFAULT_SAFETY)
        message = str(caught.exception)
        self.assertIn("ADLX_FAIL", message)
        self.assertIn("Rollback: factory settings were restored", message)
        self.assertEqual(caught.exception.result, "ADLX_FAIL")
        self.assertEqual(adlx.calls.count("ResetToFactory"), 2)
        self.assertIsNone(provider.tuning_blocked_reason)
        provider.close()

    def test_failed_rollback_blocks_further_tuning_until_reset(self):
        adlx = make_adlx(
            setter_results={"SetPowerLimit": "ADLX_FAIL"},
            reset_results=["ADLX_OK", "ADLX_FAIL"],
        )
        provider = AdlxProvider(adlx_module=adlx)
        with self.assertRaises(ProviderError) as caught:
            provider.apply(ok_profile(power_limit_pct=10), DEFAULT_SAFETY)
        message = str(caught.exception)
        self.assertIn("Rollback FAILED", message)
        self.assertIn("ADLX_FAIL", message)
        self.assertTrue(provider.tuning_blocked_reason)
        self.assertIsNone(provider._applied["fan_curve"])

        # A second apply is refused before any driver write.
        calls_before = list(adlx.calls)
        with self.assertRaises(ProviderError) as blocked:
            provider.apply(ok_profile(clock_offset_mhz=50), DEFAULT_SAFETY)
        self.assertIn("blocked", str(blocked.exception).lower())
        self.assertEqual(adlx.calls, calls_before)

        # A successful factory reset clears the block.
        provider.reset()
        self.assertIsNone(provider.tuning_blocked_reason)
        provider.close()

    def test_sample_rejects_missing_edge_temperature(self):
        adlx = make_adlx(metrics={"GPUTemperature": None})
        provider = AdlxProvider(adlx_module=adlx)
        with self.assertRaises(ProviderError) as caught:
            provider.sample()
        self.assertEqual(caught.exception.stage, "sensor")
        self.assertEqual(caught.exception.call, "GPUTemperature")
        self.assertEqual(caught.exception.result, "NO_TEMPERATURE")
        self.assertIn("GPUTemperature", str(caught.exception))
        provider.close()

    def test_sample_allows_missing_hotspot(self):
        adlx = make_adlx(missing=("metrics.GPUHotspotTemperature",))
        provider = AdlxProvider(adlx_module=adlx)
        sample = provider.sample()
        self.assertEqual(sample["edge_c"], 62.0)
        self.assertIsNone(sample["hotspot_c"])
        self.assertFalse(provider.info()["capabilities"]["hotspot"])
        provider.close()

    def test_missing_metrics_interface_is_a_provider_error(self):
        adlx = make_adlx(metrics_none=True)
        provider = AdlxProvider(adlx_module=adlx)
        with self.assertRaises(ProviderError) as caught:
            provider.sample()
        self.assertEqual(caught.exception.call, "GetCurrentGPUMetrics")
        self.assertIn("GetCurrentGPUMetrics", str(caught.exception))
        provider.close()

    def test_cli_smoke_test_fails_cleanly_off_windows(self):
        result = subprocess.run(
            [sys.executable, "app.py", "--smoke-test"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 1, output)
        self.assertIn("available only on Windows", output)
        self.assertIn("PulseTune", output)
        self.assertIn("does not reset, tune, or change", output)
        self.assertIn("Result: FAIL", output)


class ManagerFailSafeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pulsetune-live-test-")
        self.managers = []

    def tearDown(self):
        for manager in self.managers:
            manager.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_manager(self, provider):
        manager = Manager(
            mode="live",
            data_dir=self.tmp,
            start_monitor=False,
            provider=provider,
        )
        self.managers.append(manager)
        return manager

    def test_three_sensor_failures_reset_and_block_tuning(self):
        provider = FakeLiveProvider()
        provider.fail_sample = True
        manager = self.make_manager(provider)
        self.assertIsNone(manager.current_reading)
        self.assertEqual(manager.sensor_errors, 1)
        with manager.lock:
            manager._tick_locked()
            manager._tick_locked()
        self.assertEqual(manager.sensor_errors, 3)
        self.assertTrue(manager.sensor_lockout)
        self.assertEqual(provider.reset_calls, 2)  # startup + lockout reset
        data = manager.status()
        self.assertFalse(data["sensor"]["ok"])
        self.assertTrue(data["sensor"]["blocked"])
        self.assertTrue(data["sensor"]["lockout"])
        self.assertIn("GPUTemperature", data["sensor"]["error"])

        with self.assertRaises(ProviderError) as caught:
            manager.apply_profile("power-safe")
        self.assertIn("sensors are not ready", str(caught.exception))
        self.assertEqual(provider.apply_calls, [])

        # Readings return; the next successful tick clears the lockout.
        provider.fail_sample = False
        with manager.lock:
            manager._tick_locked()
        self.assertFalse(manager.sensor_lockout)
        self.assertTrue(manager.status()["sensor"]["ok"])
        manager.apply_profile("power-safe")
        self.assertEqual(len(provider.apply_calls), 1)

    def test_startup_reset_failure_blocks_tuning_until_reset_works(self):
        provider = FakeLiveProvider()
        provider.fail_reset = True
        manager = self.make_manager(provider)
        data = manager.status()
        self.assertIn("Factory reset at startup failed", data["tuning_blocked_reason"])
        with self.assertRaises(ProviderError) as caught:
            manager.apply_profile("power-safe")
        self.assertIn("tuning is blocked", str(caught.exception).lower())
        self.assertEqual(provider.apply_calls, [])
        provider.fail_reset = False
        manager.reset_stock()
        self.assertIsNone(manager.status()["tuning_blocked_reason"])
        manager.apply_profile("power-safe")
        self.assertEqual(len(provider.apply_calls), 1)

    def test_stability_rollback_restores_previous_profile_without_saving_auto(self):
        from engine import manager as manager_module

        manager = Manager(
            mode="sim",
            data_dir=self.tmp,
            sim_thermal_scale=0.004,
            start_monitor=True,
        )
        self.managers.append(manager)
        manager.apply_profile("balanced")
        previous_count = len(manager.saved_profiles)

        def fake_tuner(**kwargs):
            self.assertEqual(kwargs["rollback_label"], "Balanced Cool")
            self.assertGreater(kwargs["stability_seconds"], 0)
            kwargs["rollback_fn"]()
            return {
                "status": "rolled_back",
                "message": (
                    "Stability check failed: FPS dropped 12% during the stability check. "
                    "Rolled back to the previous safe profile (Balanced Cool)."
                ),
                "started_at": time.time() - 2,
                "finished_at": time.time(),
                "duration_s": 2.0,
                "profile": None,
                "baseline": {},
                "best": {},
                "trials": [],
                "fps_gain_pct": None,
                "peak_hotspot_c": None,
                "peak_edge_c": None,
                "fps_available": True,
                "step_seconds": 0.08,
                "step_mhz": 50,
                "stability": {"fps_dropped": True, "fps_drop_pct": 12.0},
                "reset_ok": True,
            }

        original = manager_module.run_auto_tune
        manager_module.run_auto_tune = fake_tuner
        try:
            manager.start_auto_tune({"step_seconds": 0.08, "use_builtin_load": True})
            deadline = time.time() + 5
            while manager.tuner_thread is not None and time.time() < deadline:
                time.sleep(0.02)
        finally:
            manager_module.run_auto_tune = original
        data = manager.status()
        self.assertFalse(data["tuner"]["active"])
        self.assertEqual(data["tuner"]["result"]["status"], "rolled_back")
        self.assertEqual(data["active_profile_id"], "balanced")
        self.assertEqual(data["active_profile"]["name"], "Balanced Cool")
        self.assertEqual(len(manager.saved_profiles), previous_count)
        self.assertTrue(any("Stability check failed" in e["message"] for e in data["events"]))


if __name__ == "__main__":
    unittest.main()
