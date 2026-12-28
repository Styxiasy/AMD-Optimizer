"""GPU providers: live AMD ADLX backend re-export and simulation backend.

The live ADLX backend lives in engine/adlx_live.py. This module keeps the
calibrated simulation model and the provider factory, and re-exports the live
error types and smoke-test helpers for the rest of the app.
"""
from __future__ import annotations

import copy
import math
import random
import time

from .adlx_live import (  # noqa: F401
    AdlxProvider,
    ProviderError,
    ProviderUnavailable,
    build_smoke_report,
    run_hardware_smoke_test,
    simulation_smoke_report,
)
from .safety import resolve_settings

AUTO_FAN_CURVE = [
    [40, 0],
    [50, 22],
    [60, 38],
    [70, 55],
    [78, 70],
    [85, 90],
    [92, 100],
]


def _clamp(value, low, high):
    return max(low, min(high, value))


def _interp_curve(points, temp):
    if not points:
        return 0.0
    if temp <= points[0][0]:
        return float(points[0][1])
    if temp >= points[-1][0]:
        return float(points[-1][1])
    for (t0, s0), (t1, s1) in zip(points, points[1:]):
        if t0 <= temp <= t1:
            if t1 == t0:
                return float(s1)
            ratio = (temp - t0) / float(t1 - t0)
            return float(s0) + (float(s1) - float(s0)) * ratio
    return float(points[-1][1])


class SimProvider:
    """A thermal and performance model for demos, tests, and non-Windows hosts.

    It is deliberately simple: one core clock target, one power ceiling, one
    voltage target, and a first-order temperature model. It follows the same
    safety rules as the live backend, so the tuner logic can be tested.
    """

    mode = "simulation"
    tuning_blocked_reason = None

    def __init__(self, thermal_time_scale=1.0):
        self._thermal_scale = max(0.002, float(thermal_time_scale))
        self._rng = random.Random(6650)
        self._stock = {
            "clock_mhz": 2635,
            "voltage_mv": 1150,
            "power_limit_pct": 0,
            "memory_clock_mhz": 1750,
        }
        self._ranges = {
            "clock": {"min": 2300, "max": 2950, "step": 25},
            "voltage": {"min": 900, "max": 1200, "step": 5},
            "power": {"min": -20, "max": 20, "step": 1},
            "fan": {"min": 0, "max": 100, "step": 1},
            "fan_temp": {"min": 30, "max": 100, "step": 1},
            "memory": {"min": 1700, "max": 1900, "step": 25},
        }
        self._edge = 42.0
        self._hotspot = 54.0
        self._last_ts = time.monotonic()
        self.reset()

    def info(self):
        return {
            "name": "AMD Radeon RX 6650 XT",
            "architecture": "RDNA 2",
            "vram_gb": 8,
            "vram_total_mb": 8192,
            "board_power_w": 180,
            "backend": "Simulation model",
            "is_simulation": True,
            "stock": copy.deepcopy(self._stock),
            "ranges": copy.deepcopy(self._ranges),
            "capabilities": {
                "temperature": True,
                "hotspot": True,
                "fan": True,
                "power": True,
                "clock": True,
                "voltage": True,
                "fps": True,
                "tuning": True,
                "auto_tune": True,
            },
        }

    def reset(self):
        resolved = {
            "max_clock_mhz": self._stock["clock_mhz"],
            "clock_offset_mhz": 0,
            "voltage_mv": self._stock["voltage_mv"],
            "voltage_offset_mv": 0,
            "power_limit_pct": 0,
            "fan_curve": None,
        }
        self._settings = resolved
        return {"applied": copy.deepcopy(resolved), "warnings": []}

    def apply(self, profile, safety):
        resolved = resolve_settings(profile, safety, self._stock, self._ranges)
        self._settings = resolved
        return {"applied": copy.deepcopy(resolved), "warnings": []}

    def sample(self, workload=None):
        workload = workload or {}
        now = time.monotonic()
        dt = _clamp(now - self._last_ts, 0.0, 5.0)
        self._last_ts = now

        load = _clamp(float(workload.get("load", 0.0)), 0.0, 1.0)
        active = load > 0.05
        settings_data = self._settings
        stock_clock = float(self._stock["clock_mhz"])
        stock_voltage = float(self._stock["voltage_mv"])

        clock_target = float(settings_data["max_clock_mhz"])
        clock_gain = max(0.0, (clock_target - stock_clock) / stock_clock)
        voltage_ratio = float(settings_data["voltage_mv"]) / stock_voltage

        curve = settings_data.get("fan_curve")

        # Power demand rises with clock and voltage. The power limit is a cap.
        demand = 172.0 * (1.0 + 1.25 * clock_gain) * (voltage_ratio ** 1.5)
        power_cap = max(60.0, 180.0 * (1.0 + float(settings_data["power_limit_pct"]) / 100.0))
        power_ratio = min(1.0, power_cap / demand)
        power_active = min(demand, power_cap)
        power_w = 14.0 + (power_active - 14.0) * load

        def fan_for_temp(temp):
            if curve:
                return _interp_curve(curve, temp)
            if not active and temp < 48.0:
                return 0.0
            return _interp_curve(AUTO_FAN_CURVE, temp)

        # Find the self-consistent equilibrium (fan curve and temperature affect
        # each other). This avoids a fake overshoot when the model is sped up.
        edge_eq = max(self._edge, 36.0)
        for _ in range(20):
            fan_guess = _clamp(fan_for_temp(edge_eq), 0.0, 100.0)
            factor_guess = max(0.25, 0.35 + 0.65 * fan_guess / 100.0)
            next_edge = 36.0 + (power_w / 180.0) * 31.0 / factor_guess
            if abs(next_edge - edge_eq) < 0.01:
                edge_eq = next_edge
                break
            edge_eq = next_edge
        fan = _clamp(fan_for_temp(edge_eq), 0.0, 100.0)
        fan_factor = max(0.25, 0.35 + 0.65 * fan / 100.0)
        hotspot_eq = edge_eq + 9.0 + (power_w / 180.0) * 6.5 / fan_factor

        tau_edge = (7.0 if active else 16.0) * self._thermal_scale
        tau_hotspot = tau_edge * 0.75
        alpha_edge = 1.0 - math.exp(-dt / tau_edge)
        alpha_hotspot = 1.0 - math.exp(-dt / tau_hotspot)
        self._edge += (edge_eq - self._edge) * alpha_edge
        self._hotspot += (hotspot_eq - self._hotspot) * alpha_hotspot

        edge_c = round(self._edge + self._rng.uniform(-0.15, 0.15), 1)
        hotspot_c = round(max(edge_c + 5.0, self._hotspot + self._rng.uniform(-0.25, 0.25)), 1)

        if active:
            throttle = 1.0 - 0.035 * (1.0 - power_ratio)
            clock_mhz = int(round(clock_target * throttle * (0.985 + 0.015 * load)))
            fps = (
                100.0
                * (1.0 + 0.90 * clock_gain)
                * (1.0 - 0.80 * (1.0 - power_ratio))
                * (0.55 + 0.45 * load)
                + self._rng.gauss(0.0, 0.25)
            )
            fps = round(max(1.0, fps), 1)
            voltage_mv = int(round(settings_data["voltage_mv"]))
        else:
            clock_mhz = 800
            fps = None
            voltage_mv = 750 if self._edge < 50 else int(settings_data["voltage_mv"])

        usage = round(_clamp(2.0 + 98.0 * load + self._rng.uniform(-0.8, 0.8), 0.0, 100.0), 1)
        vram_used = int(round(1024 + 5700 * load + (220 if active else 0)))
        fan_rpm = int(round(3000 * fan / 100.0)) if fan > 0 else 0

        return {
            "ts": time.time(),
            "edge_c": edge_c,
            "hotspot_c": hotspot_c,
            "fan_pct": round(fan, 1),
            "fan_rpm": fan_rpm,
            "power_w": round(power_w, 1),
            "clock_mhz": clock_mhz,
            "voltage_mv": voltage_mv,
            "usage_pct": usage,
            "vram_used_mb": vram_used,
            "vram_total_mb": 8192,
            "fps": fps,
        }

    def run_smoke_test(self, sample_count=3, interval=0.35):
        return simulation_smoke_report(self.info())

    def close(self):
        return None


def create_provider(mode="auto", sim_thermal_scale=1.0):
    """Return (provider, fallback_reason).

    mode: 'auto' and 'live' try ADLX first, 'sim' forces the model.
    """
    requested = (mode or "auto").lower()
    if requested == "sim":
        return SimProvider(sim_thermal_scale), None
    try:
        return AdlxProvider(), None
    except Exception as exc:
        return SimProvider(sim_thermal_scale), str(exc)
