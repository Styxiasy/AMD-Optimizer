import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import VERSION as APP_VERSION  # noqa: E402
from engine.manager import Manager  # noqa: E402
from engine.server import make_server  # noqa: E402


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pulsetune-test-")
        self.manager = Manager(
            mode="sim",
            data_dir=self.tmp,
            sim_thermal_scale=0.004,
            start_monitor=True,
        )
        self.server = make_server("127.0.0.1", 0, self.manager, ROOT / "web")
        self.port = self.server.server_address[1]
        self.base = f"http://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.manager.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    # ------------------------------------------------------------- helpers
    def request(self, path, method="GET", body=None, raw=False):
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {}
        if method != "GET":
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                payload = resp.read()
                status = resp.status
                ctype = resp.headers.get("Content-Type", "")
        except urllib.error.HTTPError as exc:
            payload = exc.read()
            status = exc.code
            ctype = exc.headers.get("Content-Type", "")
        if raw:
            return status, ctype, payload
        parsed = json.loads(payload.decode("utf-8")) if payload else None
        return status, parsed

    def status(self):
        code, data = self.request("/api/status")
        self.assertEqual(code, 200)
        # /api/status answers with the same {ok, data} envelope as the rest
        # of the API; unwrap it for the assertions below.
        if isinstance(data, dict) and data.get("ok") and "data" in data:
            data = data["data"]
        return data

    def wait_until(self, predicate, timeout=15.0, interval=0.08):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            last = self.status()
            if predicate(last):
                return last
            time.sleep(interval)
        self.fail(f"Condition not reached in {timeout}s; last tuner={last.get('tuner', {}).get('phase') if last else None}")

    # -------------------------------------------------------------- tests
    def test_status_and_static_files(self):
        data = self.status()
        self.assertEqual(data["mode"], "simulation")
        self.assertEqual(data["mode_label"], "Simulation")
        self.assertIn("RX 6650 XT", data["gpu"]["name"])
        self.assertEqual(data["active_profile_id"], "stock")
        self.assertEqual([p["id"] for p in data["profiles"]], ["stock", "balanced", "quiet", "power-safe"])
        self.assertEqual(data["reading"]["fps"], None)
        self.assertTrue(data["guard"]["enabled"])
        self.assertIsNone(data["smoke"])
        self.assertTrue(data["sensor"]["ok"])
        self.assertIsNone(data["tuning_blocked_reason"])
        self.assertGreaterEqual(len(data["game_presets"]), 4)
        self.assertTrue(any(p["id"] == "1080p-high-refresh" for p in data["game_presets"]))

        code, ctype, body = self.request("/", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("text/html", ctype)
        self.assertIn(b"PulseTune", body)
        code, ctype, body = self.request("/app.js", raw=True)
        self.assertEqual(code, 200)
        self.assertIn("javascript", ctype)
        code, ctype, body = self.request("/../app.py", raw=True)
        self.assertIn(code, (403, 404))

    def test_profile_lifecycle(self):
        code, created = self.request(
            "/api/profiles",
            "POST",
            {
                "name": "Test Tune",
                "clock_offset_mhz": 50,
                "power_limit_pct": 5,
                "voltage_offset_mv": -20,
                "fan_preset": "aggressive",
            },
        )
        self.assertEqual(code, 200, created)
        profile = created["data"]
        self.assertEqual(profile["resolved"]["clock_offset_mhz"], 50)
        self.assertEqual(profile["resolved"]["power_limit_pct"], 5)

        code, result = self.request("/api/profiles/apply", "POST", {"id": profile["id"]})
        self.assertEqual(code, 200, result)
        data = self.status()
        self.assertEqual(data["active_profile_id"], profile["id"])
        self.assertEqual(data["applied"]["applied"]["max_clock_mhz"], 2685)
        self.assertEqual(data["applied"]["applied"]["power_limit_pct"], 5)
        self.assertEqual(data["applied"]["applied"]["voltage_offset_mv"], -20)

        code, result = self.request("/api/profiles/reset", "POST", {})
        self.assertEqual(code, 200)
        data = self.status()
        self.assertEqual(data["active_profile_id"], "stock")
        self.assertEqual(data["applied"]["applied"]["max_clock_mhz"], 2635)

        # Invalid profile input is rejected.
        code, result = self.request("/api/profiles", "POST", {"name": "Bad", "clock_offset_mhz": 999})
        self.assertEqual(code, 400)
        self.assertFalse(result["ok"])

        code, deleted = self.request(f"/api/profiles/{profile['id']}", "DELETE")
        self.assertEqual(code, 200)
        self.assertEqual(deleted["data"]["deleted"], profile["id"])

    def test_safety_update_clamps_active_profile(self):
        code, _ = self.request("/api/profiles/apply", "POST", {"id": "power-safe"})
        self.assertEqual(code, 200)
        self.assertEqual(self.status()["applied"]["applied"]["power_limit_pct"], 10)

        code, result = self.request("/api/safety", "POST", {"power_limit_cap_pct": 3, "max_clock_offset_pct": 8})
        self.assertEqual(code, 200, result)
        data = self.status()
        self.assertEqual(data["safety"]["power_limit_cap_pct"], 3)
        self.assertEqual(data["applied"]["applied"]["power_limit_pct"], 3)
        self.assertEqual(data["power_cap_w"], round(180 * 1.03))

        code, result = self.request("/api/safety", "POST", {"hotspot_target_c": 100, "hotspot_limit_c": 100})
        self.assertEqual(code, 400)
        code, result = self.request("/api/safety", "POST", {"power_limit_cap_pct": 80})
        self.assertEqual(code, 400)

    def test_game_add_update_launch_and_delete(self):
        python = sys.executable
        code, created = self.request(
            "/api/games",
            "POST",
            {"name": "Test Runner", "path": python, "args": "-V", "profile_id": "power-safe"},
        )
        self.assertEqual(code, 200, created)
        game = created["data"]
        self.assertTrue(game["exists"])

        code, updated = self.request(f"/api/games/{game['id']}", "PATCH", {"profile_id": "balanced"})
        self.assertEqual(code, 200, updated)
        self.assertEqual(updated["data"]["profile_id"], "balanced")

        code, launched = self.request(f"/api/games/{game['id']}/launch", "POST", {})
        self.assertEqual(code, 200, launched)
        self.assertEqual(launched["data"]["name"], "Test Runner")
        data = self.status()
        self.assertEqual(data["active_game"]["id"], game["id"])
        self.assertEqual(data["active_profile_id"], "balanced")
        self.assertEqual(data["active_profile"]["resolved"]["power_limit_pct"], 0)

        # The quick child process exits; the monitor clears active_game.
        data = self.wait_until(lambda d: d["active_game"] is None, timeout=5.0)
        self.assertIsNotNone(data["profiles"])

        code, missing = self.request("/api/games", "POST", {"name": "Missing", "path": "/definitely/not/here.exe"})
        self.assertEqual(code, 200)
        missing_id = missing["data"]["id"]
        code, result = self.request(f"/api/games/{missing_id}/launch", "POST", {})
        self.assertEqual(code, 400)
        self.assertIn("not found", result["error"].lower())

        code, _ = self.request(f"/api/games/{missing_id}", "DELETE")
        self.assertEqual(code, 200)
        code, _ = self.request(f"/api/games/{game['id']}", "DELETE")
        self.assertEqual(code, 200)
        self.assertEqual(self.status()["games"], [])

    def test_game_graphics_preset_and_notes(self):
        python = sys.executable
        code, created = self.request(
            "/api/games",
            "POST",
            {
                "name": "Preset Test",
                "path": python,
                "profile_id": "power-safe",
                "graphics_preset": "1440p-balanced",
                "notes": "  Set FSR Quality. Cap at 60 FPS.  ",
            },
        )
        self.assertEqual(code, 200, created)
        game = created["data"]
        self.assertEqual(game["graphics_preset"], "1440p-balanced")
        self.assertEqual(game["graphics"]["name"], "1440p Balanced")
        self.assertIn("FSR Quality", game["graphics"]["fsr"])
        self.assertEqual(game["graphics"]["resolution"], "2560 × 1440")
        self.assertEqual(game["notes"], "Set FSR Quality. Cap at 60 FPS.")

        data = self.status()
        listed = next(g for g in data["games"] if g["id"] == game["id"])
        self.assertEqual(listed["graphics"]["name"], "1440p Balanced")
        self.assertEqual(listed["notes"], "Set FSR Quality. Cap at 60 FPS.")

        # Editing notes or the preset keeps the other field and the tuning profile.
        code, updated = self.request(
            f"/api/games/{game['id']}",
            "PATCH",
            {"notes": "Turn off motion blur.", "graphics_preset": "1080p-ray-tracing"},
        )
        self.assertEqual(code, 200, updated)
        self.assertEqual(updated["data"]["graphics_preset"], "1080p-ray-tracing")
        self.assertEqual(updated["data"]["graphics"]["name"], "1080p Ray Tracing Lite")
        self.assertEqual(updated["data"]["notes"], "Turn off motion blur.")
        self.assertEqual(updated["data"]["profile_id"], "power-safe")

        code, updated = self.request(f"/api/games/{game['id']}", "PATCH", {"profile_id": "balanced"})
        self.assertEqual(code, 200, updated)
        self.assertEqual(updated["data"]["graphics_preset"], "1080p-ray-tracing")
        self.assertEqual(updated["data"]["notes"], "Turn off motion blur.")
        self.assertEqual(updated["data"]["profile_id"], "balanced")

        # A game without preset or notes gets the default 1080p preset.
        code, defaulted = self.request(
            "/api/games", "POST", {"name": "Default Preset", "path": python}
        )
        self.assertEqual(code, 200, defaulted)
        self.assertEqual(defaulted["data"]["graphics_preset"], "1080p-high-refresh")
        self.assertEqual(defaulted["data"]["graphics"]["name"], "1080p High Refresh")
        self.assertEqual(defaulted["data"]["notes"], "")

        # Unknown presets and over-long notes are rejected without changing the game.
        code, bad = self.request(
            f"/api/games/{game['id']}", "PATCH", {"graphics_preset": "ultra-8k"}
        )
        self.assertEqual(code, 400)
        self.assertIn("preset", bad["error"].lower())
        code, bad = self.request(
            f"/api/games/{game['id']}", "PATCH", {"notes": "x" * 501}
        )
        self.assertEqual(code, 400)
        self.assertIn("500", bad["error"])
        listed = next(g for g in self.status()["games"] if g["id"] == game["id"])
        self.assertEqual(listed["graphics_preset"], "1080p-ray-tracing")
        self.assertEqual(listed["notes"], "Turn off motion blur.")

        # Preset and notes are saved with the game.
        saved = json.loads((Path(self.tmp) / "state.json").read_text(encoding="utf-8"))
        stored = next(g for g in saved["games"] if g["id"] == game["id"])
        self.assertEqual(stored["graphics_preset"], "1080p-ray-tracing")
        self.assertEqual(stored["notes"], "Turn off motion blur.")

    def test_benchmark_feed_finish_and_history(self):
        code, started = self.request("/api/benchmark/start", "POST", {"duration_s": 3})
        self.assertEqual(code, 200, started)
        session = started["data"]["session_id"]
        self.assertEqual(self.status()["benchmark"]["active"], True)

        for fps in (100.0, 102.0, 101.0, 99.0):
            code, _ = self.request("/api/benchmark/feed", "POST", {"session_id": session, "fps": fps})
            self.assertEqual(code, 200)
            time.sleep(0.2)

        code, finished = self.request(
            "/api/benchmark/finish",
            "POST",
            {"session_id": session, "samples": [108.0, 109.0, 108.5, 110.0], "duration_s": 3.0},
        )
        self.assertEqual(code, 200, finished)
        summary = finished["data"]
        self.assertIsNotNone(summary["avg_fps"])
        self.assertGreater(summary["avg_fps"], 50)
        self.assertIsNotNone(summary["avg_hotspot_c"])
        self.assertGreater(summary["avg_hotspot_c"], 40)
        self.assertEqual(summary["mode"], "simulation")
        self.assertEqual(summary["fps_source"], "simulation")
        self.assertEqual(summary["profile_name"], "Safe Stock")

        data = self.status()
        self.assertIsNone(data["benchmark"])
        self.assertEqual(len(data["benchmarks"]), 1)
        self.assertEqual(data["benchmarks"][0]["id"], summary["id"])

        # A second finish with the stale session is a conflict, not a crash.
        code, result = self.request("/api/benchmark/finish", "POST", {"session_id": session})
        self.assertEqual(code, 409)

    def test_smoke_test_endpoint_returns_read_only_report(self):
        code, payload = self.request("/api/smoke-test", "POST", {})
        self.assertEqual(code, 200, payload)
        report = payload["data"]
        self.assertEqual(report["mode"], "simulation")
        self.assertTrue(report["read_only"])
        self.assertEqual(report["status"], "warn")
        ids = [check["id"] for check in report["checks"]]
        self.assertIn("simulation", ids)
        self.assertIn("read-only", ids)
        data = self.status()
        self.assertEqual(data["smoke"]["id"], report["id"])
        self.assertEqual(data["active_profile_id"], "stock")
        saved = json.loads((Path(self.tmp) / "state.json").read_text(encoding="utf-8")) if (Path(self.tmp) / "state.json").exists() else {}
        self.assertNotIn("smoke", saved)

    def test_auto_tune_end_to_end_and_apply(self):
        # The tuner searches with the balanced fan curve, which is quieter than
        # the old aggressive one and therefore runs hotter in the simulation
        # model. Give the search a hotspot target the model can actually hold
        # (still 5 C under the hard limit) so this test exercises the search
        # itself rather than the cooling margin.
        code, _ = self.request("/api/safety", "POST", {"hotspot_target_c": 95})
        self.assertEqual(code, 200)
        code, started = self.request(
            "/api/tune/start", "POST", {"step_seconds": 0.08, "use_builtin_load": True}
        )
        self.assertEqual(code, 200, started)
        tuner = started["data"]
        self.assertTrue(tuner["active"])
        self.assertIsNotNone(tuner["feed_id"])
        feed_id = tuner["feed_id"]

        for fps in (104.0, 105.0):
            code, _ = self.request("/api/benchmark/feed", "POST", {"session_id": feed_id, "fps": fps})
            self.assertEqual(code, 200)

        # A second start while running must conflict.
        code, _ = self.request("/api/tune/start", "POST", {"step_seconds": 0.08, "use_builtin_load": True})
        self.assertEqual(code, 409)
        # Safety edits and profile applies are locked during tuning.
        code, _ = self.request("/api/safety", "POST", {"power_limit_cap_pct": 5})
        self.assertEqual(code, 409)
        code, _ = self.request("/api/profiles/apply", "POST", {"id": "stock"})
        self.assertEqual(code, 409)

        data = self.wait_until(lambda d: not d["tuner"]["active"], timeout=15.0)
        result = data["tuner"]["result"]
        self.assertEqual(result["status"], "completed", result.get("message"))
        self.assertTrue(data["tuner"]["trials"])
        self.assertEqual(result["best"]["clock_offset_mhz"], 200)
        self.assertEqual(result["best"]["power_limit_pct"], 10)
        self.assertLessEqual(result["peak_hotspot_c"], data["safety"]["hotspot_target_c"])
        self.assertGreater(result["fps_gain_pct"], 4.0)
        self.assertIn("Stability check passed", result["message"])
        self.assertIsNotNone(result["stability"]["avg_fps"])
        self.assertFalse(result["stability"]["fps_dropped"])
        self.assertFalse(result["stability"]["temp_approach"])

        profile_id = result["profile_id"]
        self.assertTrue(profile_id.startswith("auto-"))
        self.assertEqual(data["active_profile_id"], profile_id)
        self.assertIn(profile_id, [p["id"] for p in data["profiles"]])
        self.assertIsNotNone(data["auto_result"])
        self.assertEqual(data["guard"]["state"], "ok")
        self.assertTrue(any("Best safe profile" in e["message"] for e in data["events"]))

        # Selecting the best profile again is allowed after tuning ends.
        code, _ = self.request("/api/profiles/apply", "POST", {"id": profile_id})
        self.assertEqual(code, 200)
        self.assertEqual(self.status()["active_profile_id"], profile_id)

        # State is persisted in the data directory.
        saved = json.loads((Path(self.tmp) / "state.json").read_text(encoding="utf-8"))
        self.assertTrue(any(p["id"] == profile_id for p in saved["profiles"]))
        self.assertIsNotNone(saved["auto_result"])


    def test_status_and_health_use_api_envelope_and_matching_version(self):
        code, health = self.request("/api/health")
        self.assertEqual(code, 200, health)
        self.assertTrue(health["ok"])
        self.assertIn("data", health)
        self.assertEqual(health["data"]["version"], APP_VERSION)
        code, status = self.request("/api/status")
        self.assertEqual(code, 200)
        self.assertTrue(status["ok"])
        self.assertIn("data", status)
        self.assertEqual(status["data"]["mode"], "simulation")

    def test_benchmark_session_expires_when_client_leaves(self):
        # Shorten the grace window so the monitor can expire a stale session
        # in a test: the browser that started the benchmark is gone, so
        # nothing would ever call finish.
        self.manager.benchmark_grace_s = 0.15
        code, started = self.request("/api/benchmark/start", "POST", {"duration_s": 3})
        self.assertEqual(code, 200, started)
        self.assertIsNotNone(self.status()["benchmark"])
        data = self.wait_until(lambda d: d["benchmark"] is None, timeout=10.0)
        self.assertIsNone(data["benchmark"])
        # A fresh benchmark can start now that the stale session is gone.
        code, started2 = self.request("/api/benchmark/start", "POST", {"duration_s": 3})
        self.assertEqual(code, 200, started2)
        code, _ = self.request(
            "/api/benchmark/cancel", "POST", {"session_id": started2["data"]["session_id"]}
        )
        self.assertEqual(code, 200)

    def test_game_exit_restores_the_previous_profile(self):
        python = sys.executable
        code, created = self.request(
            "/api/games",
            "POST",
            {"name": "Exit Test", "path": python, "args": "-V", "profile_id": "balanced"},
        )
        self.assertEqual(code, 200, created)
        game = created["data"]
        # The profile active before the launch is stock at this point.
        self.assertEqual(self.status()["active_profile_id"], "stock")
        code, _ = self.request(f"/api/games/{game['id']}/launch", "POST", {})
        self.assertEqual(code, 200)
        self.wait_until(lambda d: d["active_profile_id"] == "balanced", timeout=5.0)
        # When the game exits, the launch transaction completes and the
        # previous profile is restored.
        data = self.wait_until(lambda d: d["active_game"] is None, timeout=5.0)
        self.assertEqual(data["active_profile_id"], "stock")

    def test_delete_requires_json_content_type(self):
        python = sys.executable
        code, created = self.request(
            "/api/games", "POST", {"name": "Delete Ctype", "path": python}
        )
        self.assertEqual(code, 200, created)
        game_id = created["data"]["id"]
        # DELETE without the JSON content type is rejected, so a random
        # cross-site form cannot trigger it.
        req = urllib.request.Request(f"{self.base}/api/games/{game_id}", method="DELETE")
        try:
            urllib.request.urlopen(req, timeout=10)
            self.fail("DELETE without Content-Type should be rejected")
        except urllib.error.HTTPError as exc:
            self.assertEqual(exc.code, 400)
        # With the correct content type the delete still works.
        code, result = self.request(f"/api/games/{game_id}", "DELETE")
        self.assertEqual(code, 200, result)


if __name__ == "__main__":
    unittest.main()
