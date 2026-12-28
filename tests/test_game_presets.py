import copy
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.game_presets import (  # noqa: E402
    DEFAULT_GAME_PRESET_ID,
    GAME_PRESETS,
    find_game_preset,
    game_presets,
)
from engine.manager import Manager  # noqa: E402

REQUIRED_TEXT = ("id", "name", "resolution", "fsr", "quality", "ray_tracing", "frame_cap", "vram", "summary")
REQUIRED_GUIDES = ("resolution", "fsr", "quality", "ray_tracing", "frame_cap")


class GamePresetTests(unittest.TestCase):
    def test_presets_cover_resolution_fsr_quality_and_ray_tracing(self):
        self.assertGreaterEqual(len(GAME_PRESETS), 4)
        ids = [preset["id"] for preset in GAME_PRESETS]
        self.assertEqual(len(ids), len(set(ids)))
        for preset in GAME_PRESETS:
            for key in REQUIRED_TEXT:
                self.assertIsInstance(preset.get(key), str, f"{preset.get('id')}.{key}")
                self.assertTrue(preset[key].strip(), f"{preset.get('id')}.{key} is empty")
            self.assertIsInstance(preset.get("tips"), list)
            self.assertGreaterEqual(len(preset["tips"]), 1)

        text = " ".join(
            preset[key] for preset in GAME_PRESETS for key in REQUIRED_TEXT
        ).lower()
        self.assertIn("1920 × 1080", text)
        self.assertIn("2560 × 1440", text)
        self.assertIn("fsr quality", text)
        self.assertIn("ray tracing", text)
        self.assertTrue(any(p["ray_tracing"] == "Off" for p in GAME_PRESETS))

    def test_default_preset_exists_and_copy_is_independent(self):
        default = find_game_preset(DEFAULT_GAME_PRESET_ID)
        self.assertIsNotNone(default)
        self.assertEqual(default["name"], "1080p High Refresh")
        self.assertIsNone(find_game_preset("not-a-preset"))
        first = game_presets()
        first[0]["name"] = "Changed"
        self.assertNotEqual(game_presets()[0]["name"], "Changed")

    def test_public_game_migrates_old_saved_game_without_preset_or_notes(self):
        tmp = tempfile.mkdtemp(prefix="pulsetune-preset-test-")
        manager = Manager(mode="sim", data_dir=tmp, sim_thermal_scale=0.004, start_monitor=False)
        try:
            old_game = {
                "id": "game-old",
                "name": "Old Game",
                "path": "/old/game.exe",
                "args": "",
                "profile_id": "stock",
                "steam_appid": "42",
            }
            public = copy.deepcopy(manager._public_game(old_game))
            self.assertEqual(public["graphics_preset"], DEFAULT_GAME_PRESET_ID)
            self.assertEqual(public["graphics"]["name"], "1080p High Refresh")
            self.assertEqual(public["notes"], "")
            self.assertEqual(public["steam_appid"], "42")
        finally:
            manager.stop()
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
