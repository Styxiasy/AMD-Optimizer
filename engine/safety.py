"""Safety limits, fan curves, and profile resolution.

All tuning requests pass through this module. Providers never receive an
unclamped value. The defaults stay well below AMD's absolute hotspot limit
and never raise voltage above stock. CARD holds the RX 6650 XT reference
values used when no per-card envelope is supplied.
"""
from __future__ import annotations

import copy
import math

CARD = {
    "name": "AMD Radeon RX 6650 XT",
    "architecture": "RDNA 2",
    "vram_gb": 8,
    "board_power_w": 180,
}

DEFAULT_SAFETY = {
    "edge_target_c": 78.0,
    "edge_limit_c": 85.0,
    "hotspot_target_c": 90.0,
    "hotspot_limit_c": 100.0,
    "power_limit_cap_pct": 10.0,
    "max_clock_offset_pct": 8.0,
    "max_fan_pct": 100.0,
    "min_fan_pct": 20.0,
    "fan_stop_c": 50.0,
    "thermal_guard": True,
}

SAFETY_RANGES = {
    "edge_target_c": (65.0, 82.0),
    "edge_limit_c": (78.0, 90.0),
    "hotspot_target_c": (75.0, 100.0),
    "hotspot_limit_c": (85.0, 105.0),
    "power_limit_cap_pct": (0.0, 20.0),
    "max_clock_offset_pct": (3.0, 10.0),
    "max_fan_pct": (50.0, 100.0),
    "min_fan_pct": (20.0, 60.0),
    "fan_stop_c": (35.0, 65.0),
}

# Curve temperatures as fractions of the span from the fan-stop temperature
# up to edge_limit_c, so the curve stretches with each card's own limits.
# Denser near the top: that is where the fan has to climb fastest.
TEMP_CURVE_FRACTIONS = (0.0, 0.12, 0.28, 0.45, 0.62, 0.78, 0.88, 0.94, 1.0)

# Fan speed fractions of the min_fan_pct..max_fan_pct band, one per
# temperature above. The first entry is the fan-stop zone: 0 where the
# hardware can stop the fan, otherwise its own minimum speed.
FAN_CURVE_FRACTIONS = {
    "quiet": (0.0, 0.03, 0.09, 0.16, 0.25, 0.40, 0.60, 0.81, 1.0),
    "balanced": (0.0, 0.05, 0.14, 0.25, 0.38, 0.50, 0.69, 0.84, 1.0),
    "aggressive": (0.0, 0.15, 0.30, 0.48, 0.65, 0.80, 0.90, 0.95, 1.0),
}

# Presets with a fan-stop zone, and how far above the configured stop
# temperature each one keeps the fan off. "aggressive" never stops the fan:
# it is the thermal guard's curve, so it starts at min_fan_pct instead.
FAN_STOP_OFFSET = {"quiet": 5.0, "balanced": 0.0}

MIN_CUSTOM_POWER_PCT = -15.0
MAX_UNDERVOLT_MV = -100.0


def interp_curve(points, temp):
    """Interpolate a fan curve at a temperature.

    Used by both provider backends (live and simulation) so the fan model
    in the dashboard, the simulator, and the ADLX fan writer stay in sync.
    """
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


def validate_safety(raw, base=None):
    """Return a clean safety dict, or raise ValueError with a clear message."""
    if not isinstance(raw, dict):
        raise ValueError("Safety settings must be a JSON object.")
    result = copy.deepcopy(base if base is not None else DEFAULT_SAFETY)

    for key, (lo, hi) in SAFETY_RANGES.items():
        if key not in raw:
            continue
        value = raw[key]
        if isinstance(value, bool):
            raise ValueError(f"{key} must be a number.")
        try:
            number = float(value)
        except (TypeError, ValueError):
            raise ValueError(f"{key} must be a number.") from None
        if not math.isfinite(number):
            raise ValueError(f"{key} must be a finite number.")
        if number < lo or number > hi:
            raise ValueError(f"{key} must be between {lo:g} and {hi:g}.")
        result[key] = round(number, 1)

    # A per-card envelope only carries the keys it overrides, so fill the rest
    # from the defaults before the cross-field checks read them.
    for key in SAFETY_RANGES:
        if key not in result:
            result[key] = DEFAULT_SAFETY[key]

    if "thermal_guard" in raw:
        flag = raw["thermal_guard"]
        if isinstance(flag, bool):
            result["thermal_guard"] = flag
        elif isinstance(flag, int) and flag in (0, 1):
            result["thermal_guard"] = bool(flag)
        else:
            raise ValueError("thermal_guard must be true or false.")

    if result["edge_target_c"] > result["edge_limit_c"] - 3:
        raise ValueError("Edge target must be at least 3 C below the edge hard limit.")
    if result["hotspot_target_c"] > result["hotspot_limit_c"] - 5:
        raise ValueError("Hotspot target must be at least 5 C below the hotspot hard limit.")
    if result["min_fan_pct"] > result["max_fan_pct"] - 20:
        raise ValueError("Minimum fan speed must be at least 20% below the maximum fan speed.")
    if result["fan_stop_c"] > result["edge_target_c"] - 10:
        raise ValueError("Fan stop temperature must be at least 10 C below the edge target.")
    return result


def fan_curve(preset, safety, speed_range=None):
    """Build a safe fan curve (edge temperature C -> fan %) for a preset.

    The curve starts at the fan-stop temperature: below it the fan is off, or
    at the hardware minimum when the card cannot stop its own fan. Above it
    the speed climbs to max_fan_pct at edge_limit_c, gently at first so the
    card stays quiet through the middle of its range and loud only when it is
    actually hot. speed_range is the card's own fan speed range when the
    backend knows it.
    """
    if preset in (None, "stock", "auto", "custom"):
        return None
    if preset not in FAN_CURVE_FRACTIONS:
        raise ValueError(f"Unknown fan preset: {preset}")
    low_fan = float(safety["min_fan_pct"])
    high_fan = float(safety["max_fan_pct"])
    hardware_min = max(0.0, float((speed_range or {}).get("min", 0.0)))
    stop_temp = float(safety.get("fan_stop_c", DEFAULT_SAFETY["fan_stop_c"]))
    offset = FAN_STOP_OFFSET.get(preset)
    if offset is not None:
        stop_temp += offset
    high_temp = float(safety["edge_limit_c"])
    low_temp = min(stop_temp, high_temp - 10.0)
    span = max(10.0, high_temp - low_temp)
    temps = []
    for fraction in TEMP_CURVE_FRACTIONS:
        temps.append(int(round(low_temp + span * fraction)))
    speeds = []
    for fraction in FAN_CURVE_FRACTIONS[preset]:
        speeds.append(int(round(low_fan + (high_fan - low_fan) * fraction)))
    if offset is not None:
        # Fan-stop zone: 0 when the hardware allows it, else its minimum.
        speeds[0] = int(round(hardware_min))
    speeds[-1] = int(round(high_fan))
    return [[t, s] for t, s in zip(temps, speeds)]


def sanitize_fan_curve(curve, safety, temp_range=None, speed_range=None):
    """Clamp a fan curve to safe limits and hardware ranges.

    Returns a monotonic list of [temperature, speed] pairs. Invalid input
    falls back to the aggressive safe curve.
    """
    fallback = fan_curve("aggressive", safety)
    if not isinstance(curve, (list, tuple)) or len(curve) < 2:
        return fallback
    t_lo = float((temp_range or {}).get("min", 30))
    t_hi = float((temp_range or {}).get("max", 100))
    stop_temp = float(safety.get("fan_stop_c", DEFAULT_SAFETY["fan_stop_c"]))
    hardware_min = max(0.0, float((speed_range or {}).get("min", 0)))
    s_lo = max(float(safety["min_fan_pct"]), hardware_min)
    s_hi = min(float(safety["max_fan_pct"]), float((speed_range or {}).get("max", 100)))
    if s_hi < s_lo:
        s_hi = s_lo
    points = []
    for pair in curve:
        if not isinstance(pair, (list, tuple)) or len(pair) != 2:
            continue
        try:
            temp = float(pair[0])
            speed = float(pair[1])
        except (TypeError, ValueError):
            continue
        if not (math.isfinite(temp) and math.isfinite(speed)):
            continue
        temp = min(max(temp, t_lo), t_hi)
        # Below the fan-stop temperature a point may sit under min_fan_pct,
        # down to the hardware's own minimum: that is the fan-stop zone.
        floor = hardware_min if temp <= stop_temp else s_lo
        speed = min(max(speed, floor), s_hi)
        points.append([int(round(temp)), int(round(speed))])
    if len(points) < 2:
        return fallback
    points.sort(key=lambda point: point[0])
    clean = []
    for temp, speed in points:
        if clean:
            temp = max(temp, clean[-1][0] + 1)
            speed = max(speed, clean[-1][1])
        if temp > t_hi:
            # Replace the last point instead of pushing past the hardware limit.
            clean[-1] = [int(round(t_hi)), int(round(max(speed, clean[-1][1])))]
            continue
        clean.append([temp, speed])
    if len(clean) < 2:
        return fallback
    return clean[:9]


def _range(ranges, name, default_min, default_max, default_step=1):
    data = (ranges or {}).get(name) or {}
    lo = data.get("min", default_min)
    hi = data.get("max", default_max)
    step = data.get("step", default_step)
    step = step if isinstance(step, (int, float)) and step > 0 else default_step
    if hi < lo:
        lo, hi = hi, lo
    return {"min": float(lo), "max": float(hi), "step": float(step)}


def max_clock_offset_mhz(safety, stock, ranges):
    clock = _range(ranges, "clock", 2300, 2950, 25)
    stock_clock = float(stock["clock_mhz"])
    cap = stock_clock * float(safety["max_clock_offset_pct"]) / 100.0
    room = max(0.0, clock["max"] - stock_clock)
    return max(0.0, min(cap, room))


def clock_step_mhz(stock, ranges):
    clock = _range(ranges, "clock", 2300, 2950, 25)
    hardware_step = max(1, int(round(clock["step"])))
    target = float(stock["clock_mhz"]) * 0.02
    multiples = max(1, int(round(target / hardware_step)))
    return max(hardware_step, multiples * hardware_step)


def resolve_settings(profile, safety, stock, ranges):
    """Clamp a profile to safety limits and hardware ranges.

    Returns a dict with the actual values a provider may apply:
      max_clock_mhz, clock_offset_mhz, voltage_mv, voltage_offset_mv,
      power_limit_pct, fan_curve.
    """
    clock_range = _range(ranges, "clock", 2300, 2950, 25)
    volt_range = _range(ranges, "voltage", 900, 1200, 5)
    power_range = _range(ranges, "power", -20, 20, 1)

    stock_clock = float(stock["clock_mhz"])
    stock_voltage = float(stock["voltage_mv"])

    max_offset = max_clock_offset_mhz(safety, stock, ranges)
    raw_offset = profile.get("clock_offset_mhz", 0) or 0
    try:
        raw_offset = float(raw_offset)
    except (TypeError, ValueError):
        raw_offset = 0.0
    if not math.isfinite(raw_offset):
        raw_offset = 0.0
    offset = min(max(raw_offset, 0.0), max_offset)
    step = clock_range["step"]
    offset = math.floor(offset / step + 1e-9) * step
    clock_target = min(clock_range["max"], stock_clock + offset)
    clock_target = max(clock_range["min"], clock_target)
    actual_offset = max(0.0, clock_target - stock_clock)

    raw_power = profile.get("power_limit_pct", 0)
    if raw_power == "cap" or raw_power is None:
        power = float(safety["power_limit_cap_pct"])
    else:
        try:
            power = float(raw_power)
        except (TypeError, ValueError):
            power = 0.0
    if not math.isfinite(power):
        power = 0.0
    power_cap = min(power_range["max"], float(safety["power_limit_cap_pct"]))
    power = min(max(power, power_range["min"]), power_cap)
    power = round(power)

    raw_volt_offset = profile.get("voltage_offset_mv", 0) or 0
    try:
        raw_volt_offset = float(raw_volt_offset)
    except (TypeError, ValueError):
        raw_volt_offset = 0.0
    if not math.isfinite(raw_volt_offset):
        raw_volt_offset = 0.0
    raw_volt_offset = min(max(raw_volt_offset, MAX_UNDERVOLT_MV), 0.0)
    volt_target = stock_voltage + raw_volt_offset
    volt_target = min(max(volt_target, volt_range["min"]), stock_voltage, volt_range["max"])
    if volt_range["step"] > 0:
        volt_target = round(volt_target / volt_range["step"]) * volt_range["step"]
    volt_target = min(volt_target, stock_voltage)
    actual_volt_offset = round(volt_target - stock_voltage)

    curve = profile.get("fan_curve")
    if curve:
        resolved_curve = sanitize_fan_curve(curve, safety)
    else:
        preset = profile.get("fan_preset") or "stock"
        if preset == "custom":
            preset = "balanced"
        resolved_curve = fan_curve(preset, safety)

    return {
        "max_clock_mhz": int(round(clock_target)),
        "clock_offset_mhz": int(round(actual_offset)),
        "voltage_mv": int(round(volt_target)),
        "voltage_offset_mv": int(actual_volt_offset),
        "power_limit_pct": int(round(power)),
        "fan_curve": resolved_curve,
    }


def copy_public_resolved(resolved):
    out = {}
    for key, value in resolved.items():
        out[key] = [list(p) for p in value] if key == "fan_curve" and value else value
    return out


def safety_status(sample, safety):
    """Describe the current thermal state against the safety envelope."""
    edge = sample.get("edge_c") if sample else None
    hotspot = sample.get("hotspot_c") if sample else None
    edge_target = float(safety["edge_target_c"])
    edge_limit = float(safety["edge_limit_c"])
    hs_target = float(safety["hotspot_target_c"])
    hs_limit = float(safety["hotspot_limit_c"])

    danger = (edge is not None and edge >= edge_limit) or (
        hotspot is not None and hotspot >= hs_limit
    )
    watch = (edge is not None and edge >= edge_target) or (
        hotspot is not None and hotspot >= hs_target
    )
    if danger:
        level = "danger"
        message = "Hard thermal limit reached. The guard is protecting the card."
    elif watch:
        level = "watch"
        message = "At your temperature target. Still inside the safe envelope."
    else:
        level = "ok"
        message = "Temperatures are inside your safe envelope."

    edge_headroom = round(edge_limit - edge, 1) if edge is not None else None
    hotspot_headroom = round(hs_limit - hotspot, 1) if hotspot is not None else None
    return {
        "level": level,
        "message": message,
        "edge_headroom_c": edge_headroom,
        "hotspot_headroom_c": hotspot_headroom,
        "edge_margin_to_target_c": round(edge_target - edge, 1) if edge is not None else None,
        "hotspot_margin_to_target_c": round(hs_target - hotspot, 1)
        if hotspot is not None
        else None,
    }


def estimated_power_cap_w(safety, board_power_w=None):
    """Estimate the power cap in watts for a safety envelope.

    Uses the actual board power when provided (the live backend reads the
    real value from ADLX), otherwise falls back to the reference card. This
    keeps the cap correct for any AMD GPU, not just the RX 6650 XT.
    """
    power = CARD["board_power_w"] if board_power_w is None else float(board_power_w)
    return round(power * (1.0 + float(safety["power_limit_cap_pct"]) / 100.0))
