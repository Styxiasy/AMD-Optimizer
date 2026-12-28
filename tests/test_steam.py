import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.steam import scan_steam  # noqa: E402


class SteamScannerTests(unittest.TestCase):
    def test_scans_manifest_and_picks_main_executable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "Steam"
            steamapps = root / "steamapps"
            common = steamapps / "common" / "Space Test"
            (common / "bin").mkdir(parents=True)
            (steamapps / "libraryfolders.vdf").write_text(
                '"libraryfolders"\n{\n  "0"\n  {\n    "path"  "' + str(root).replace("\\", "\\\\") + '"\n  }\n}\n',
                encoding="utf-8",
            )
            (steamapps / "appmanifest_123.acf").write_text(
                '"AppState"\n{\n  "appid"  "123"\n  "name"  "Space Test"\n  "installdir"  "Space Test"\n}\n',
                encoding="utf-8",
            )
            (common / "unins000.exe").write_bytes(b"MZ" + b"\0" * 400_000)
            (common / "bin" / "GameLauncher.exe").write_bytes(b"MZ" + b"\0" * 50_000)
            main_exe = common / "bin" / "SpaceTest.exe"
            main_exe.write_bytes(b"MZ" + b"\0" * 300_000)

            env = {
                "STEAM_PATH": str(root),
                "HOME": tmp,
                "PROGRAMFILES": "",
                "PROGRAMFILES(X86)": "",
            }
            with mock.patch.dict(os.environ, env, clear=False):
                games = scan_steam()
            self.assertEqual(len(games), 1)
            self.assertEqual(games[0]["name"], "Space Test")
            self.assertEqual(games[0]["steam_appid"], "123")
            self.assertEqual(Path(games[0]["path"]).resolve(), main_exe.resolve())

    def test_no_steam_returns_empty(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = {"STEAM_PATH": str(Path(tmp) / "missing"), "HOME": tmp, "PROGRAMFILES": "", "PROGRAMFILES(X86)": ""}
            with mock.patch.dict(os.environ, env, clear=False):
                self.assertEqual(scan_steam(), [])


if __name__ == "__main__":
    unittest.main()
