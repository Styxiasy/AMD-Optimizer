"""Thermal guard with hysteresis.

The guard watches edge and hotspot temperature. At a hard limit it asks the
manager to cut power and raise the fan. If the hard limit stays active, it
asks for a factory reset. It only reports 'ok' again after a cool-down window.
"""
from __future__ import annotations

from dataclasses import dataclass

DANGER_SAMPLES_FOR_FALLBACK = 5
COOL_SAMPLES_FOR_RECOVERY = 12


@dataclass
class GuardDecision:
    level: str
    action: str
    recovered: bool = False


class ThermalGuard:
    def __init__(self):
        self.reset()

    def reset(self):
        self.watch_count = 0
        self.danger_count = 0
        self.stable_count = 0
        self.state = "ok"
        self.degraded = False
        self.fallback = False
        self.recovered_pending = False

    def evaluate(self, sample, safety):
        edge = sample.get("edge_c") if sample else None
        hotspot = sample.get("hotspot_c") if sample else None

        danger = (edge is not None and edge >= float(safety["edge_limit_c"])) or (
            hotspot is not None and hotspot >= float(safety["hotspot_limit_c"])
        )
        watch = (edge is not None and edge >= float(safety["edge_target_c"])) or (
            hotspot is not None and hotspot >= float(safety["hotspot_target_c"])
        )

        if not safety.get("thermal_guard", True):
            recovered = self.degraded or self.fallback
            self.reset()
            return GuardDecision("ok", "none", recovered=recovered)

        if danger:
            self.danger_count += 1
            self.watch_count = 0
            self.stable_count = 0
            if self.fallback:
                self.state = "fallback"
                return GuardDecision("danger", "none")
            if not self.degraded:
                self.degraded = True
                self.state = "degraded"
                return GuardDecision("danger", "degrade")
            if self.danger_count >= DANGER_SAMPLES_FOR_FALLBACK:
                self.fallback = True
                self.state = "fallback"
                return GuardDecision("danger", "fallback")
            self.state = "degraded"
            return GuardDecision("danger", "none")

        self.danger_count = 0
        recovering = self.degraded or self.fallback

        if watch:
            self.watch_count += 1
            self.stable_count = 0
            if self.fallback:
                self.state = "fallback"
            elif self.degraded:
                self.state = "degraded"
            else:
                self.state = "watch"
            return GuardDecision("watch" if not recovering else "ok", "none")

        self.watch_count = 0
        if recovering:
            self.stable_count += 1
            if self.stable_count >= COOL_SAMPLES_FOR_RECOVERY:
                was_degraded = self.degraded
                was_fallback = self.fallback
                self.degraded = False
                self.fallback = False
                self.state = "ok"
                self.stable_count = 0
                return GuardDecision("ok", "none", recovered=True)
            self.state = "fallback" if self.fallback else "degraded"
            return GuardDecision("ok", "none")
        self.state = "ok"
        return GuardDecision("ok", "none")


def emergency_profile():
    return {
        "id": "guard-emergency",
        "name": "Thermal guard · Emergency cooling",
        "kind": "guard",
        "clock_offset_mhz": 0,
        "power_limit_pct": -10,
        "voltage_offset_mv": 0,
        "fan_preset": "aggressive",
    }
