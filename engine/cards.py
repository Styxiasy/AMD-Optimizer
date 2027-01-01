"""AMD GPU card registry and safe-envelope resolution.

PulseTune can tune any AMD Radeon GPU. This module maps a detected GPU to a
safe tuning envelope. Known AMD Radeon cards get a per-card envelope tuned
to their thermal and power class; unknown cards fall back to a conservative
generic envelope so any AMD GPU can be tuned safely.

The live ADLX backend still reads the *real* stock clock, voltage, board
power, and tuning ranges from the driver. The registry supplies safe
*defaults* (temperature targets, power-limit cap, clock-offset cap, fan
curve) that are appropriate to the card's class. Providers always clamp
against the actual driver-reported ranges, so the envelope can never exceed
what the hardware and driver allow.
"""
from __future__ import annotations

import copy
import re

# A conservative envelope used when a GPU is not in the registry. It stays
# well below AMD's absolute hotspot limit (~110 C) and is deliberately
# cautious on power and clock headroom so an unknown card is never pushed
# near its limits.
GENERIC_SAFETY = {
    "edge_target_c": 76.0,
    "edge_limit_c": 84.0,
    "hotspot_target_c": 88.0,
    "hotspot_limit_c": 98.0,
    "power_limit_cap_pct": 8.0,
    "max_clock_offset_pct": 6.0,
    "max_fan_pct": 100.0,
    "min_fan_pct": 40.0,
    "thermal_guard": True,
}

# AMD Radeon discrete GPUs grouped by family. Each entry carries the
# matching keywords (lowercased), the architecture, the typical VRAM, the
# reference board power, and a safe envelope appropriate to the card's
# thermal/power class. Matching is case-insensitive substring based.
#
# Temperature envelopes are tuned to stay below AMD's absolute hotspot
# limit (~110 C) with margin. Power/clock caps are percentages of stock so
# they scale correctly across cards of different power classes.
CARD_PROFILES = [
    # ---------------- RDNA 2: RX 6000 series ----------------
    {
        "name": "RX 6900 XT",
        "match": ("rx 6900 xt", "6900 xt"),
        "architecture": "RDNA 2",
        "vram_gb": 16,
        "board_power_w": 300,
        "safety": {
            "edge_target_c": 80.0,
            "edge_limit_c": 88.0,
            "hotspot_target_c": 92.0,
            "hotspot_limit_c": 102.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 7.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 6800 XT",
        "match": ("rx 6800 xt", "6800 xt"),
        "architecture": "RDNA 2",
        "vram_gb": 16,
        "board_power_w": 250,
        "safety": {
            "edge_target_c": 79.0,
            "edge_limit_c": 87.0,
            "hotspot_target_c": 91.0,
            "hotspot_limit_c": 101.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 7.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 6800",
        "match": ("rx 6800", "6800"),
        "architecture": "RDNA 2",
        "vram_gb": 16,
        "board_power_w": 250,
        "safety": {
            "edge_target_c": 79.0,
            "edge_limit_c": 87.0,
            "hotspot_target_c": 91.0,
            "hotspot_limit_c": 101.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 7.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 6750 XT",
        "match": ("rx 6750 xt", "6750 xt"),
        "architecture": "RDNA 2",
        "vram_gb": 12,
        "board_power_w": 230,
        "safety": {
            "edge_target_c": 79.0,
            "edge_limit_c": 87.0,
            "hotspot_target_c": 91.0,
            "hotspot_limit_c": 101.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 7.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 6700 XT",
        "match": ("rx 6700 xt", "6700 xt"),
        "architecture": "RDNA 2",
        "vram_gb": 12,
        "board_power_w": 230,
        "safety": {
            "edge_target_c": 79.0,
            "edge_limit_c": 87.0,
            "hotspot_target_c": 91.0,
            "hotspot_limit_c": 101.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 7.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 6650 XT",
        "match": ("rx 6650 xt", "6650 xt"),
        "architecture": "RDNA 2",
        "vram_gb": 8,
        "board_power_w": 180,
        "safety": {
            "edge_target_c": 78.0,
            "edge_limit_c": 85.0,
            "hotspot_target_c": 90.0,
            "hotspot_limit_c": 100.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 8.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 6600 XT",
        "match": ("rx 6600 xt", "6600 xt"),
        "architecture": "RDNA 2",
        "vram_gb": 8,
        "board_power_w": 160,
        "safety": {
            "edge_target_c": 78.0,
            "edge_limit_c": 85.0,
            "hotspot_target_c": 90.0,
            "hotspot_limit_c": 100.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 8.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 6600",
        "match": ("rx 6600", "6600"),
        "architecture": "RDNA 2",
        "vram_gb": 8,
        "board_power_w": 160,
        "safety": {
            "edge_target_c": 78.0,
            "edge_limit_c": 85.0,
            "hotspot_target_c": 90.0,
            "hotspot_limit_c": 100.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 8.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    # ---------------- RDNA 3: RX 7000 series ----------------
    {
        "name": "RX 7900 XTX",
        "match": ("rx 7900 xtx", "7900 xtx"),
        "architecture": "RDNA 3",
        "vram_gb": 24,
        "board_power_w": 355,
        "safety": {
            "edge_target_c": 82.0,
            "edge_limit_c": 90.0,
            "hotspot_target_c": 94.0,
            "hotspot_limit_c": 104.0,
            "power_limit_cap_pct": 8.0,
            "max_clock_offset_pct": 6.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 7900 XT",
        "match": ("rx 7900 xt", "7900 xt"),
        "architecture": "RDNA 3",
        "vram_gb": 20,
        "board_power_w": 315,
        "safety": {
            "edge_target_c": 81.0,
            "edge_limit_c": 89.0,
            "hotspot_target_c": 93.0,
            "hotspot_limit_c": 103.0,
            "power_limit_cap_pct": 8.0,
            "max_clock_offset_pct": 6.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 7800 XT",
        "match": ("rx 7800 xt", "7800 xt"),
        "architecture": "RDNA 3",
        "vram_gb": 16,
        "board_power_w": 263,
        "safety": {
            "edge_target_c": 80.0,
            "edge_limit_c": 88.0,
            "hotspot_target_c": 92.0,
            "hotspot_limit_c": 102.0,
            "power_limit_cap_pct": 9.0,
            "max_clock_offset_pct": 7.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 7700 XT",
        "match": ("rx 7700 xt", "7700 xt"),
        "architecture": "RDNA 3",
        "vram_gb": 12,
        "board_power_w": 245,
        "safety": {
            "edge_target_c": 79.0,
            "edge_limit_c": 87.0,
            "hotspot_target_c": 91.0,
            "hotspot_limit_c": 101.0,
            "power_limit_cap_pct": 9.0,
            "max_clock_offset_pct": 7.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 7600",
        "match": ("rx 7600", "7600"),
        "architecture": "RDNA 3",
        "vram_gb": 8,
        "board_power_w": 165,
        "safety": {
            "edge_target_c": 78.0,
            "edge_limit_c": 85.0,
            "hotspot_target_c": 90.0,
            "hotspot_limit_c": 100.0,
            "power_limit_cap_pct": 10.0,
            "max_clock_offset_pct": 8.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    # ---------------- RDNA 4: RX 9000 series ----------------
    {
        "name": "RX 9070 XT",
        "match": ("rx 9070 xt", "9070 xt"),
        "architecture": "RDNA 4",
        "vram_gb": 16,
        "board_power_w": 300,
        "safety": {
            "edge_target_c": 82.0,
            "edge_limit_c": 90.0,
            "hotspot_target_c": 94.0,
            "hotspot_limit_c": 104.0,
            "power_limit_cap_pct": 8.0,
            "max_clock_offset_pct": 6.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 9070",
        "match": ("rx 9070", "9070"),
        "architecture": "RDNA 4",
        "vram_gb": 16,
        "board_power_w": 260,
        "safety": {
            "edge_target_c": 81.0,
            "edge_limit_c": 89.0,
            "hotspot_target_c": 93.0,
            "hotspot_limit_c": 103.0,
            "power_limit_cap_pct": 8.0,
            "max_clock_offset_pct": 6.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
    {
        "name": "RX 9060 XT",
        "match": ("rx 9060 xt", "9060 xt"),
        "architecture": "RDNA 4",
        "vram_gb": 8,
        "board_power_w": 190,
        "safety": {
            "edge_target_c": 79.0,
            "edge_limit_c": 87.0,
            "hotspot_target_c": 91.0,
            "hotspot_limit_c": 101.0,
            "power_limit_cap_pct": 9.0,
            "max_clock_offset_pct": 7.0,
            "max_fan_pct": 100.0,
            "min_fan_pct": 20.0,
        },
    },
]


def _clean_name(name):
    """Normalize a GPU name for matching."""
    return re.sub(r"[^a-z0-9]+", " ", str(name or "").lower()).strip()


def find_card_profile(name):
    """Return the card profile dict whose match keywords appear in the name.

    Matching is order-insensitive and substring based. Longer/more specific
    keywords are tried first so "RX 6900 XT" does not match "RX 6900".
    """
    clean = _clean_name(name)
    if not clean:
        return None
    for profile in CARD_PROFILES:
        for keyword in profile["match"]:
            if _clean_name(keyword) in clean:
                return copy.deepcopy(profile)
    return None


def resolve_card(name, vram_mb=None, board_power_w=None):
    """Resolve a detected GPU to a normalized card descriptor.

    Returns a dict with: name, architecture, vram_gb, board_power_w,
    safety (the safe envelope), matched (True when the card is in the
    registry, False for the conservative generic fallback), and profile
    (the matched profile name or "generic").

    The real driver-reported values (vram, board power) take precedence
    over the registry defaults when they are provided, so the envelope and
    display reflect the actual card.
    """
    profile = find_card_profile(name)
    if profile is None:
        profile = {
            "name": name or "AMD Radeon GPU",
            "architecture": "Unknown",
            "vram_gb": None,
            "board_power_w": None,
            "safety": copy.deepcopy(GENERIC_SAFETY),
        }
        matched = False
        profile_name = "generic"
    else:
        matched = True
        profile_name = profile["name"]

    vram_gb = profile.get("vram_gb")
    if vram_mb:
        try:
            vram_gb = int(round(float(vram_mb) / 1024.0))
        except (TypeError, ValueError):
            pass
    if vram_gb is None:
        vram_gb = 8

    power_w = profile.get("board_power_w")
    if board_power_w:
        try:
            power_w = float(board_power_w)
        except (TypeError, ValueError):
            pass
    if power_w is None:
        power_w = profile.get("board_power_w") or 180.0

    safety = copy.deepcopy(profile.get("safety") or GENERIC_SAFETY)
    safety["thermal_guard"] = True

    return {
        "name": name or profile.get("name") or "AMD Radeon GPU",
        "architecture": profile.get("architecture") or "Unknown",
        "vram_gb": int(vram_gb),
        "vram_total_mb": int(vram_mb) if vram_mb else int(vram_gb * 1024),
        "board_power_w": float(power_w),
        "safety": safety,
        "matched": matched,
        "profile": profile_name,
    }


def generic_safety():
    """Return a deep copy of the conservative envelope for unknown cards."""
    return copy.deepcopy(GENERIC_SAFETY)


def card_safety_for_name(name):
    """Convenience: the safe envelope for a GPU name (generic fallback)."""
    card = resolve_card(name)
    return card["safety"]
