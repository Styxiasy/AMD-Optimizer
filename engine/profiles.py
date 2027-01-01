"""Profile definitions and helpers."""
from __future__ import annotations

import copy
import math
import re
import time
import uuid

from .safety import (
    MIN_CUSTOM_POWER_PCT,
    MAX_UNDERVOLT_MV,
    copy_public_resolved,
    resolve_settings,
    validate_safety,
    clock_step_mhz,
    max_clock_offset_mhz,
)

BUILTIN_PROFILES = [
    {
        "id": "stock",
        "name": "Safe Stock",
        "kind": "builtin",
        "description": "Factory tuning and factory fan control. This is the reference used by the auto-tuner.",
        "clock_offset_mhz": 0,
        "power_limit_pct": 0,
        "voltage_offset_mv": 0,
        "fan_preset": "stock",
    },
    {
        "id": "balanced",
        "name": "Balanced Cool",
        "kind": "builtin",
        "description": "Factory clocks and power with a smoother fan curve. More cooling headroom, less noise at low load.",
        "clock_offset_mhz": 0,
        "power_limit_pct": 0,
        "voltage_offset_mv": 0,
        "fan_preset": "balanced",
    },
    {
        "id": "quiet",
        "name": "Quiet & Cool",
        "kind": "builtin",
        "description": "Factory clocks and power with the quietest fan curve. The fan stays off until the card is genuinely warm.",
        "clock_offset_mhz": 0,
        "power_limit_pct": 0,
        "voltage_offset_mv": 0,
        "fan_preset": "quiet",
    },
    {
        "id": "power-safe",
        "name": "Max Power, Fan Safe",
        "kind": "builtin",
        "description": "Uses your full power ceiling and an active cooling curve. Clocks stay at stock, so this does not add overclock risk.",
        "clock_offset_mhz": 0,
        "power_limit_pct": "cap",
        "voltage_offset_mv": 0,
        "fan_preset": "aggressive",
    },
]

CUSTOM_FAN_PRESETS = ("stock", "quiet", "balanced", "aggressive")


def find_profile(profiles, profile_id):
    for profile in profiles:
        if profile.get("id") == profile_id:
            return profile
    return None


def slugify(value):
    slug = re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")
    return slug[:28] or "profile"


def _new_profile_id(prefix, name):
    return f"{prefix}-{slugify(name)}-{uuid.uuid4().hex[:4]}"


def make_custom_profile(data, safety, stock, ranges):
    """Validate user input and return a new saved profile dict."""
    if not isinstance(data, dict):
        raise ValueError("Profile data must be a JSON object.")
    name = str(data.get("name", "")).strip()
    if not name:
        raise ValueError("Give the profile a name.")
    if len(name) > 40:
        raise ValueError("Profile name must be 40 characters or less.")

    try:
        raw_offset = float(data.get("clock_offset_mhz", 0) or 0)
    except (TypeError, ValueError):
        raise ValueError("Core clock offset must be a number.") from None
    max_offset = max_clock_offset_mhz(safety, stock, ranges)
    if not math.isfinite(raw_offset) or raw_offset < 0 or raw_offset > max_offset + 0.01:
        raise ValueError(
            f"Core clock offset must be between 0 and {int(math.floor(max_offset))} MHz."
        )
    step = clock_step_mhz(stock, ranges)
    clock_offset = int(math.floor(raw_offset / step + 1e-9) * step)
    if abs(raw_offset - clock_offset) > 0.51:
        raise ValueError(f"Core clock offset must use {step} MHz steps.")

    try:
        raw_power = float(data.get("power_limit_pct", 0) or 0)
    except (TypeError, ValueError):
        raise ValueError("Power limit must be a number.") from None
    power_range = ranges.get("power") or {}
    power_min = max(float(power_range.get("min", -20)), MIN_CUSTOM_POWER_PCT)
    power_max = min(
        float(power_range.get("max", 20)),
        float(safety["power_limit_cap_pct"]),
    )
    if not math.isfinite(raw_power) or raw_power < power_min or raw_power > power_max + 0.01:
        raise ValueError(f"Power limit must be between {power_min:g}% and {power_max:g}%.")
    power = int(round(raw_power))

    try:
        raw_voltage = float(data.get("voltage_offset_mv", 0) or 0)
    except (TypeError, ValueError):
        raise ValueError("Voltage offset must be a number.") from None
    if (
        not math.isfinite(raw_voltage)
        or raw_voltage < MAX_UNDERVOLT_MV - 0.01
        or raw_voltage > 0.01
    ):
        raise ValueError(f"Voltage offset must be between {MAX_UNDERVOLT_MV:g} mV and 0 mV.")
    voltage_offset = int(round(raw_voltage / 10.0) * 10)

    fan_preset = data.get("fan_preset", "balanced")
    if fan_preset not in CUSTOM_FAN_PRESETS:
        raise ValueError("Fan preset must be stock, quiet, balanced, or aggressive.")

    now = time.time()
    return {
        "id": _new_profile_id("custom", name),
        "name": name,
        "kind": "custom",
        "description": str(data.get("description", "")).strip()[:160]
        or "Saved custom profile. Every setting is clamped to your safety limits.",
        "clock_offset_mhz": clock_offset,
        "power_limit_pct": power,
        "voltage_offset_mv": voltage_offset,
        "fan_preset": fan_preset,
        "created_at": now,
        "updated_at": now,
    }


def make_auto_profile(profile_data):
    """Create the saved profile produced by the auto-tuner."""
    name = str(profile_data.get("name") or "Auto-Tuned, Max Safe").strip()[:40]
    now = time.time()
    return {
        "id": _new_profile_id("auto", name),
        "name": name,
        "kind": "auto",
        "description": str(profile_data.get("description") or "").strip()[:200]
        or "Created by the auto-tuner with live temperature and frame-rate checks.",
        "clock_offset_mhz": int(profile_data.get("clock_offset_mhz", 0)),
        "power_limit_pct": int(profile_data.get("power_limit_pct", 0)),
        "voltage_offset_mv": int(profile_data.get("voltage_offset_mv", 0)),
        "fan_preset": "custom",
        "fan_curve": copy.deepcopy(profile_data.get("fan_curve")),
        "created_at": now,
        "updated_at": now,
        "stats": copy.deepcopy(profile_data.get("stats") or {}),
    }


def public_profile(profile, safety, stock, ranges, active_id=None):
    """Return a copy of a profile with resolved values for display."""
    public = copy.deepcopy(profile)
    try:
        resolved = resolve_settings(profile, safety, stock, ranges)
    except Exception:
        resolved = {
            "max_clock_mhz": stock.get("clock_mhz"),
            "clock_offset_mhz": 0,
            "voltage_mv": stock.get("voltage_mv"),
            "voltage_offset_mv": 0,
            "power_limit_pct": 0,
            "fan_curve": None,
        }
    public["resolved"] = copy_public_resolved(resolved)
    public["active"] = public.get("id") == active_id
    return public


def builtin_profiles():
    return copy.deepcopy(BUILTIN_PROFILES)
