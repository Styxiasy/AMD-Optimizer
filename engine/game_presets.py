"""RX 6650 XT starting presets for in-game graphics menus.

These presets do not change game files. They are starting points that the
launcher shows next to each game, so the user can set resolution, FSR, quality,
ray tracing, and frame limits in the game menu before or during a session.
"""
from __future__ import annotations

import copy

DEFAULT_GAME_PRESET_ID = "1080p-high-refresh"

GAME_PRESETS = [
    {
        "id": "1080p-high-refresh",
        "name": "1080p High Refresh",
        "resolution": "1920 × 1080",
        "fsr": "FSR Quality (native AA for light games)",
        "quality": "High",
        "ray_tracing": "Off",
        "frame_cap": "Refresh rate minus 2–3 FPS (e.g. 141 for 144 Hz)",
        "vram": "Keep under 7 GB",
        "summary": (
            "Best default for 1080p 120–165 Hz screens. Start at High with FSR Quality. "
            "Drop shadows or effects if FPS is not steady."
        ),
        "tips": [
            "Turn on FreeSync and cap FPS 2–3 below the refresh rate for smooth frame times.",
            "In light esports games, try native resolution without FSR if FPS is already high.",
            "Keep textures at High. The RX 6650 XT has 8 GB of VRAM, so texture quality is a good use of it.",
        ],
    },
    {
        "id": "1440p-balanced",
        "name": "1440p Balanced",
        "resolution": "2560 × 1440",
        "fsr": "FSR Quality (FSR Balanced for heavy games)",
        "quality": "High textures, Medium shadows",
        "ray_tracing": "Off",
        "frame_cap": "60–75 FPS",
        "vram": "Keep under 7.2 GB",
        "summary": (
            "For 1440p 60–100 Hz screens. Use FSR Quality first. Switch to FSR Balanced "
            "only if a heavy scene drops below your target."
        ),
        "tips": [
            "Lower shadows, fog, and reflections before you lower textures.",
            "Set a 60 or 75 FPS cap for steady frame times on a 60–75 Hz screen.",
            "Close browser tabs and other apps if VRAM use passes about 7.2 GB.",
        ],
    },
    {
        "id": "1080p-ray-tracing",
        "name": "1080p Ray Tracing Lite",
        "resolution": "1920 × 1080",
        "fsr": "FSR Quality",
        "quality": "High base, Medium ray-traced effects",
        "ray_tracing": "Low or Medium only",
        "frame_cap": "60 FPS",
        "vram": "Keep under 7 GB",
        "summary": (
            "Ray tracing is limited on the RX 6650 XT. Keep it at Low or Medium at 1080p "
            "and use FSR Quality to hold about 60 FPS."
        ),
        "tips": [
            "Ray-traced reflections cost more than ray-traced shadows on this card. Lower reflections first.",
            "Do not mix ray tracing with FSR Performance at 1080p unless you need the frames.",
            "If FPS drops below 50, turn ray tracing off and keep the High preset.",
        ],
    },
    {
        "id": "competitive-fps",
        "name": "Competitive Low Latency",
        "resolution": "1920 × 1080 (native)",
        "fsr": "FSR Quality, or Off for native",
        "quality": "Low–Medium (textures High)",
        "ray_tracing": "Off",
        "frame_cap": "Refresh rate minus 2–3 FPS",
        "vram": "Not a limit at these settings",
        "summary": (
            "For fast multiplayer games. Cut shadows, effects, and post-processing first. "
            "Keep textures High with FSR Quality or native resolution."
        ),
        "tips": [
            "Turn off motion blur, depth of field, and high-cost shadows.",
            "Cap FPS just below the refresh rate and enable FreeSync.",
            "Keep ambient occlusion at Medium so enemy shadows stay visible.",
        ],
    },
]


def game_presets():
    """Return a deep copy of the RX 6650 XT in-game starting presets."""
    return copy.deepcopy(GAME_PRESETS)


def find_game_preset(preset_id):
    """Return one preset by id, or None when the id is unknown."""
    for preset in GAME_PRESETS:
        if preset.get("id") == preset_id:
            return copy.deepcopy(preset)
    return None
