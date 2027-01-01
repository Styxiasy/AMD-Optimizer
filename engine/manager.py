"""Application state, background monitor, thermal guard, and API actions."""
from __future__ import annotations

import copy
import math
import os
import shlex
import subprocess
import threading
import time
import uuid
from pathlib import Path

from . import VERSION
from .game_presets import DEFAULT_GAME_PRESET_ID, find_game_preset, game_presets
from .guard import ThermalGuard, emergency_profile
from .profiles import (
    builtin_profiles,
    find_profile,
    make_auto_profile,
    make_custom_profile,
    public_profile,
)
from .adlx_live import SENSOR_HINT
from .providers import ProviderError, create_provider, simulation_smoke_report
from .safety import (
    DEFAULT_SAFETY,
    estimated_power_cap_w,
    resolve_settings,
    safety_status,
    validate_safety,
)
from .cards import resolve_card
from .steam import scan_steam
from .store import StateStore
from .tuner import run_auto_tune

HISTORY_LIMIT = 240
SAMPLE_INTERVAL = 0.5
BENCHMARK_HISTORY_LIMIT = 12
AUTO_PROFILE_KEEP = 3
# Grace window past a benchmark's planned duration before its session is
# auto-cancelled because the browser client disappeared. Overridable for
# tests.
BENCHMARK_GRACE_S = 30.0


class ConflictError(RuntimeError):
    pass


class NotFoundError(RuntimeError):
    pass


class GameLaunchError(RuntimeError):
    pass


class Manager:
    def __init__(
        self,
        mode="auto",
        data_dir=None,
        sim_thermal_scale=1.0,
        start_monitor=True,
        provider=None,
        sim_gpu_name=None,
    ):
        self.lock = threading.RLock()
        if data_dir is None:
            data_dir = Path(__file__).resolve().parent.parent / "data"
        self.store = StateStore(data_dir)
        loaded = self.store.load()

        try:
            self.safety = validate_safety(loaded.get("safety") or DEFAULT_SAFETY)
        except Exception:
            self.safety = copy.deepcopy(DEFAULT_SAFETY)

        self.saved_profiles = [
            profile
            for profile in (loaded.get("profiles") or [])
            if isinstance(profile, dict) and profile.get("id")
        ]
        self.games = [
            game
            for game in (loaded.get("games") or [])
            if isinstance(game, dict) and game.get("id")
        ]
        self.benchmarks = [
            item for item in (loaded.get("benchmarks") or []) if isinstance(item, dict)
        ][-BENCHMARK_HISTORY_LIMIT:]
        self.auto_result = loaded.get("auto_result")

        if provider is not None:
            self.provider, self.fallback_reason = provider, None
        else:
            # Let the simulation backend model a specific card when one is
            # requested (--sim-gpu / PULSETUNE_SIM_GPU), so demos and tests
            # reflect any AMD GPU instead of only the RX 6650 XT reference.
            self.provider, self.fallback_reason = create_provider(
                mode, sim_thermal_scale, gpu_name=sim_gpu_name
            )
        self.mode = self.provider.mode
        self.info = self.provider.info()

        # Resolve the detected GPU to a safe envelope. The card registry
        # supplies per-card defaults for known Radeon GPUs and a conservative
        # generic envelope for anything else, so PulseTune can tune any AMD
        # card. The user's saved safety settings still win if present.
        self.card = resolve_card(
            self.info.get("name"),
            self.info.get("vram_total_mb"),
            self.info.get("board_power_w"),
        )
        card_base = self.card.get("safety") or copy.deepcopy(DEFAULT_SAFETY)
        saved_safety = loaded.get("safety")
        if isinstance(saved_safety, dict) and "fan_stop_c" not in saved_safety:
            # An envelope saved before 1.4.3 has no fan-stop zone and still
            # carries the old 35% floor. Move it onto the new fan defaults
            # instead of silently keeping the loud values it was written with.
            saved_safety = dict(saved_safety)
            try:
                if float(saved_safety.get("min_fan_pct", 0) or 0) == 35.0:
                    saved_safety["min_fan_pct"] = DEFAULT_SAFETY["min_fan_pct"]
            except (TypeError, ValueError):
                pass
            saved_safety["fan_stop_c"] = DEFAULT_SAFETY["fan_stop_c"]
        try:
            self.safety = validate_safety(saved_safety or card_base, base=card_base)
        except Exception:
            self.safety = copy.deepcopy(card_base)

        self.history = []
        self.current_reading = None
        self.events = []
        self.active_profile_id = "stock"
        self.guard = ThermalGuard()
        self.guard_override = False
        self.guard_original_profile_id = None
        self.guard_events = []
        self.last_applied = None
        self.smoke_result = None
        self.sensor_errors = 0
        self.sensor_error = None
        self.sensor_ready = False
        self.sensor_lockout = False
        self.tuning_blocked_reason = None
        self.startup_reset_error = None

        self.active_game = None
        self._game_procs = {}
        self.active_benchmark = None
        self._fps_feeds = {}
        self.benchmark_grace_s = BENCHMARK_GRACE_S

        self.tuner_stop = None
        self.tuner_thread = None
        self.tuner_state = {
            "active": False,
            "phase": "idle",
            "progress": 0.0,
            "message": "Ready to tune.",
            "current": None,
            "trials": [],
            "result": self.auto_result,
            "feed_id": None,
            "started_at": None,
            "elapsed_s": None,
            "step_seconds": None,
        }

        self._monitor_stop = threading.Event()
        self._monitor_thread = None
        self._closed = False

        # Start from factory settings so the tool always knows the real baseline.
        try:
            reset_result = self.provider.reset()
            self.last_applied = self._applied_record("stock", "Safe Stock", reset_result)
        except Exception as exc:
            self.startup_reset_error = str(exc)
            self.tuning_blocked_reason = (
                f"Factory reset at startup failed: {exc} Tuning is blocked until a factory reset works. "
                "Press Reset to stock, or reset tuning in AMD Software: Adrenalin."
            )
            self._log(
                f"Factory reset at startup failed: {exc} Tuning is blocked until a factory reset works.",
                "danger",
            )
        self._log(
            "PulseTune started in "
            + ("simulation mode." if self.mode == "simulation" else "live ADLX mode."),
            "info",
        )
        if self.fallback_reason:
            self._log(f"Simulation fallback: {self.fallback_reason}", "warn")

        with self.lock:
            self._tick_locked()
        if start_monitor:
            self.start_monitor()

    # ------------------------------------------------------------------ utils
    def _log(self, message, level="info"):
        entry = {"ts": time.time(), "level": level, "message": str(message)}
        self.events.append(entry)
        if len(self.events) > 40:
            self.events = self.events[-40:]
        if level == "danger":
            self.guard_events.append(entry)
            if len(self.guard_events) > 20:
                self.guard_events = self.guard_events[-20:]

    def _applied_record(self, profile_id, profile_name, result, guard_override=False):
        return {
            "profile_id": profile_id,
            "profile_name": profile_name,
            "applied": copy.deepcopy(result.get("applied") or {}),
            "warnings": list(result.get("warnings") or []),
            "at": time.time(),
            "guard_override": bool(guard_override),
        }

    def _persist_locked(self):
        state = {
            "version": 1,
            "safety": copy.deepcopy(self.safety),
            "profiles": copy.deepcopy(self.saved_profiles),
            "games": copy.deepcopy(self.games),
            "benchmarks": copy.deepcopy(self.benchmarks[-BENCHMARK_HISTORY_LIMIT:]),
            "auto_result": copy.deepcopy(self.auto_result),
        }
        try:
            self.store.save(state)
        except Exception as exc:
            self._log(f"Could not save state: {exc}", "warn")

    def _all_profiles_locked(self):
        return builtin_profiles() + self.saved_profiles

    def _public_profiles_locked(self):
        stock = self.info["stock"]
        ranges = self.info["ranges"]
        return [
            public_profile(profile, self.safety, stock, ranges, self.active_profile_id)
            for profile in self._all_profiles_locked()
        ]

    def _find_profile_locked(self, profile_id):
        return find_profile(self._all_profiles_locked(), profile_id)

    def _tuning_block_reason_locked(self):
        return getattr(self.provider, "tuning_blocked_reason", None) or self.tuning_blocked_reason

    def _require_tuning_ready_locked(self, action):
        reason = self._tuning_block_reason_locked()
        if reason:
            raise ProviderError(
                f"Cannot {action}: tuning is blocked. {reason}",
                stage="preflight",
                hint="Run the read-only smoke test from the Safety page, then reset to stock or restart Windows.",
            )
        if self.mode == "live" and (self.sensor_error or not self.sensor_ready or self.current_reading is None):
            detail = self.sensor_error or "No valid sensor reading is available yet."
            raise ProviderError(
                f"Cannot {action}: live GPU sensors are not ready. {detail} "
                "The thermal guard cannot protect the card without sensor readings, so no tuning was applied.",
                stage="preflight",
                call="GPUTemperature",
                hint=SENSOR_HINT,
            )

    def _apply_profile_locked(self, profile, profile_id=None, note=None, log=True):
        if self.tuner_state.get("active"):
            raise ConflictError("Auto-tune is running. Wait for it to finish or cancel it.")
        pid = profile_id or profile.get("id") or "stock"
        if pid != "stock":
            self._require_tuning_ready_locked("apply this profile")
        result = self.provider.apply(profile, self.safety)
        self.active_profile_id = pid
        self.last_applied = self._applied_record(pid, profile.get("name", pid), result)
        if not getattr(self.provider, "tuning_blocked_reason", None):
            self.tuning_blocked_reason = None
            self.sensor_lockout = False
        self.guard.reset()
        self.guard_override = False
        self.guard_original_profile_id = None
        if log:
            message = note or f"Applied profile: {profile.get('name', pid)}."
            warnings = result.get("warnings") or []
            if warnings:
                message += " " + " ".join(warnings)
            self._log(message, "info")
        return self.last_applied

    # -------------------------------------------------------------- monitoring
    def start_monitor(self):
        if self._monitor_thread and self._monitor_thread.is_alive():
            return
        self._monitor_stop.clear()
        self._monitor_thread = threading.Thread(
            target=self._monitor_loop, name="pulsetune-monitor", daemon=True
        )
        self._monitor_thread.start()

    def stop(self):
        self._closed = True
        self._monitor_stop.set()
        if self.tuner_stop is not None:
            self.tuner_stop.set()
        thread = self._monitor_thread
        if thread and thread.is_alive():
            thread.join(timeout=2.0)
        tuner_thread = self.tuner_thread
        if tuner_thread and tuner_thread.is_alive():
            # Wait for the tuner's rollback (factory reset) to finish so the
            # card is never left on a test profile after the app stops.
            tuner_thread.join(timeout=10.0)
        with self.lock:
            try:
                self.provider.close()
            except Exception:
                pass

    def _monitor_loop(self):
        while not self._monitor_stop.is_set() and not self._closed:
            started = time.monotonic()
            try:
                with self.lock:
                    self._tick_locked()
            except Exception as exc:
                with self.lock:
                    self._log(f"Monitor error: {exc}", "warn")
            elapsed = time.monotonic() - started
            self._monitor_stop.wait(max(0.05, SAMPLE_INTERVAL - elapsed))

    def _tick_locked(self):
        now = time.time()
        sample = self._read_sensor_locked()
        self._expire_benchmark_locked(now)
        self._check_game_exit_locked()
        if sample is None:
            return

        tuner_active = bool(self.tuner_state.get("active"))
        if tuner_active:
            return
        if not self.safety.get("thermal_guard", True):
            self.guard.reset()
            return
        decision = self.guard.evaluate(sample, self.safety)
        if decision.action == "degrade":
            self._guard_degrade_locked(sample)
        elif decision.action == "fallback":
            self._guard_fallback_locked(sample)
        elif decision.recovered:
            self._guard_recover_locked()

    def _read_sensor_locked(self):
        try:
            sample = self._sample_unlocked()
        except Exception as exc:
            self.sensor_errors += 1
            self.sensor_error = str(exc)
            self.current_reading = None
            self.sensor_ready = False
            if self.mode == "live" and self.sensor_errors >= 3 and not self.sensor_lockout:
                self._log(
                    f"Sensor read failed {self.sensor_errors} times in a row: {exc}",
                    "danger",
                )
                self._sensor_lockout_locked()
            elif self.sensor_errors == 1 or self.sensor_errors == 3:
                self._log(
                    f"Sensor read failed ({self.sensor_errors} in a row): {exc}",
                    "warn",
                )
            return None
        self.sensor_errors = 0
        self.sensor_error = None
        self.sensor_ready = True
        if self.sensor_lockout:
            self.sensor_lockout = False
            self._log("Sensor readings recovered.", "info")
        self.current_reading = sample
        self.history.append(sample)
        if len(self.history) > HISTORY_LIMIT:
            self.history = self.history[-HISTORY_LIMIT:]
        return sample

    def _sensor_lockout_locked(self):
        self.sensor_lockout = True
        self._log(
            "Sensor readings failed 3 times in a row. Restoring factory settings and blocking tuning.",
            "danger",
        )
        try:
            result = self.provider.reset()
            self.active_profile_id = "stock"
            self.last_applied = self._applied_record("stock", "Safe Stock", result)
        except Exception as exc:
            self.tuning_blocked_reason = (
                f"Sensor readings failed {self.sensor_errors} times in a row and the factory reset also failed: {exc} "
                "Reset tuning in AMD Software: Adrenalin and restart Windows."
            )
            self._log(
                f"Factory reset after sensor failure also failed: {exc} Reset tuning in AMD Software: Adrenalin and restart Windows.",
                "danger",
            )

    def _check_game_exit_locked(self):
        if not self.active_game:
            return
        game_id = self.active_game.get("id")
        proc = self._game_procs.get(game_id)
        if proc is None or proc.poll() is None:
            return
        name = self.active_game.get("name", "Game")
        previous_profile_id = self.active_game.get("previous_profile_id")
        self._game_procs.pop(game_id, None)
        self.active_game = None
        self._log(f"{name} exited.", "info")
        # Complete the launch transaction: when the launched game exits,
        # restore the profile that was active before the launch. A guard
        # override keeps control until temperatures recover.
        if (
            previous_profile_id
            and previous_profile_id != self.active_profile_id
            and not self.guard_override
            and not self._tuning_block_reason_locked()
        ):
            try:
                profile = self._find_profile_locked(previous_profile_id)
                if profile is not None:
                    self._apply_profile_locked(
                        profile,
                        previous_profile_id,
                        note=f"{name} exited. Restored the previous profile.",
                        log=False,
                    )
                    return
            except Exception as exc:
                self._log(
                    f"Could not restore the previous profile after {name} exited: {exc}. "
                    "The game profile stays active until you reset to stock.",
                    "warn",
                )

    def _expire_benchmark_locked(self, now=None):
        """Cancel a benchmark whose browser client disappeared.

        The benchmark is driven by the page that started it. If that page is
        closed or crashes, nothing would ever call finish, and the session
        would block every future benchmark start. Give the client a grace
        window past the planned duration, then cancel the session.
        """
        bm = self.active_benchmark
        if bm is None:
            return
        now = time.time() if now is None else now
        grace_s = float(getattr(self, "benchmark_grace_s", BENCHMARK_GRACE_S))
        if now - bm["started_at"] <= float(bm["duration_s"]) + grace_s:
            return
        bid = bm["id"]
        self.active_benchmark = None
        self._fps_feeds.pop(bid, None)
        self._log(
            f"Benchmark session {bid} was still running after its browser left; "
            "it was cancelled automatically so a new benchmark can start.",
            "warn",
        )

    def _guard_degrade_locked(self, sample):
        emergency = emergency_profile()
        try:
            result = self.provider.apply(emergency, self.safety)
            if not self.guard_override:
                self.guard_original_profile_id = self.active_profile_id
            self.guard_override = True
            self.last_applied = self._applied_record(
                self.active_profile_id,
                "Thermal guard · Emergency cooling",
                result,
                guard_override=True,
            )
            edge = sample.get("edge_c")
            hotspot = sample.get("hotspot_c")
            self._log(
                f"Thermal guard active: edge {edge} C, hotspot {hotspot} C. "
                "Power was reduced to -10% and the fan curve was raised.",
                "danger",
            )
        except Exception as exc:
            self._log(
                f"Guard could not apply emergency tuning ({exc}). Resetting to factory settings.",
                "danger",
            )
            self._guard_fallback_locked(sample)

    def _guard_fallback_locked(self, sample):
        reset_ok = True
        try:
            result = self.provider.reset()
            self.active_profile_id = "stock"
            self.last_applied = self._applied_record("stock", "Safe Stock", result)
        except Exception as exc:
            reset_ok = False
            self.tuning_blocked_reason = (
                f"Factory reset during guard fallback failed: {exc} "
                "Reset tuning in AMD Software: Adrenalin and restart Windows."
            )
            self._log(
                f"Factory reset during guard fallback failed: {exc} Factory settings may NOT be active. "
                "Reset tuning in AMD Software: Adrenalin and restart Windows.",
                "danger",
            )
        self.guard_override = False
        self.guard_original_profile_id = None
        if reset_ok:
            self._log(
                "Hard thermal limit stayed active. Factory settings are now locked in.",
                "danger",
            )

    def _guard_recover_locked(self):
        if not self.guard_override:
            self._log("Temperatures recovered; factory settings remain in place.", "info")
            return
        profile_id = self.guard_original_profile_id
        self.guard_override = False
        self.guard_original_profile_id = None
        profile = self._find_profile_locked(profile_id) if profile_id else None
        if profile is None:
            self.active_profile_id = "stock"
            self._log("Temperatures recovered. Factory settings remain in place.", "info")
            return
        try:
            result = self.provider.apply(profile, self.safety)
            self.active_profile_id = profile_id
            self.last_applied = self._applied_record(profile_id, profile.get("name"), result)
            self._log(
                f"Temperatures recovered. Restored profile: {profile.get('name')}.",
                "info",
            )
        except Exception as exc:
            try:
                result = self.provider.reset()
                self.active_profile_id = "stock"
                self.last_applied = self._applied_record("stock", "Safe Stock", result)
            except Exception:
                pass
            self._log(f"Could not restore the profile after cooling down: {exc}", "warn")

    def _workload_locked(self):
        if self.tuner_state.get("active"):
            return {"kind": "benchmark", "load": 1.0, "label": "Auto-tune GPU load"}
        if self.active_benchmark is not None:
            return {"kind": "benchmark", "load": 1.0, "label": "Built-in benchmark"}
        if self.active_game is not None:
            return {
                "kind": "game",
                "load": 0.92,
                "label": f"Game: {self.active_game.get('name', 'Running game')}",
            }
        return {"kind": "idle", "load": 0.0, "label": "Idle"}

    def _recent_feed_locked(self, now=None):
        now = time.time() if now is None else now
        candidates = []
        if self.tuner_state.get("active") and self.tuner_state.get("feed_id"):
            candidates.append(self.tuner_state["feed_id"])
        if self.active_benchmark is not None:
            candidates.append(self.active_benchmark["id"])
        for feed_id in candidates:
            feed = self._fps_feeds.get(feed_id)
            if feed is not None and now - feed["ts"] <= 3.0:
                return feed["fps"]
        return None

    def _sample_unlocked(self):
        workload = self._workload_locked()
        sample = dict(self.provider.sample(workload))
        if self.mode == "live":
            feed_fps = None
            if workload["kind"] == "benchmark":
                feed_fps = self._recent_feed_locked()
            if feed_fps is not None:
                sample["fps"] = round(float(feed_fps), 1)
                sample["fps_source"] = "benchmark"
            elif sample.get("fps") is not None:
                sample["fps_source"] = "adlx"
            else:
                sample["fps"] = None
                sample["fps_source"] = "none"
        else:
            sample["fps_source"] = "simulation" if sample.get("fps") is not None else "none"
        sample["workload"] = workload["kind"]
        sample["load"] = workload["load"]
        sample["loaded"] = workload["load"] > 0.2
        return sample

    # ------------------------------------------------------------------ status
    def status(self):
        with self.lock:
            reading = copy.deepcopy(self.current_reading)
            workload = self._workload_locked()
            tuner_public = copy.deepcopy(self.tuner_state)
            if tuner_public.get("active"):
                started = tuner_public.get("started_at")
                tuner_public["elapsed_s"] = (
                    round(time.time() - started, 1) if started else None
                )
            else:
                tuner_public["feed_id"] = None
                tuner_public["running"] = False
            tuner_public["running"] = bool(tuner_public.get("active"))
            guard_state = self.guard.state
            guard_state_public = (
                "disabled"
                if not self.safety.get("thermal_guard", True)
                else ("paused" if tuner_public.get("active") else guard_state)
            )
            benchmark_public = None
            if self.active_benchmark is not None:
                bm = self.active_benchmark
                feed = self._fps_feeds.get(bm["id"])
                benchmark_public = {
                    "active": True,
                    "session_id": bm["id"],
                    "started_at": bm["started_at"],
                    "duration_s": bm["duration_s"],
                    "elapsed_s": round(time.time() - bm["started_at"], 1),
                    "live_fps": feed["fps"] if feed else None,
                }
            active_profile = self._find_profile_locked(self.active_profile_id)
            active_public = (
                public_profile(
                    active_profile,
                    self.safety,
                    self.info["stock"],
                    self.info["ranges"],
                    self.active_profile_id,
                )
                if active_profile
                else None
            )
            games_public = []
            for game in self.games:
                games_public.append(self._public_game(game))
            return {
                "mode": self.mode,
                "mode_label": "Live ADLX" if self.mode == "live" else "Simulation",
                "fallback_reason": self.fallback_reason,
                "smoke": copy.deepcopy(self.smoke_result),
                "sensor": {
                    "ok": bool(self.sensor_ready and not self.sensor_error),
                    "consecutive_errors": self.sensor_errors,
                    "error": self.sensor_error,
                    "lockout": bool(self.sensor_lockout),
                    "blocked": bool(self.sensor_lockout or self._tuning_block_reason_locked()),
                    "hint": SENSOR_HINT if (self.sensor_error or self.sensor_lockout) else None,
                },
                "tuning_blocked_reason": self._tuning_block_reason_locked(),
                "gpu": copy.deepcopy(self.info),
                "card": copy.deepcopy(self.card),
                "reading": reading,
                "safety": copy.deepcopy(self.safety),
                "status": safety_status(reading or {}, self.safety),
                "guard": {
                    "enabled": bool(self.safety.get("thermal_guard", True)),
                    "state": guard_state_public,
                    "override": bool(self.guard_override),
                },
                "active_profile_id": self.active_profile_id,
                "active_profile": active_public,
                "applied": copy.deepcopy(self.last_applied),
                "profiles": self._public_profiles_locked(),
                # History entries are freshly built sample dicts that are never
                # mutated after append, so a shallow slice is safe and avoids
                # deep-copying up to 180 readings on every poll.
                "history": self.history[-180:],
                "workload": {
                    **workload,
                    "fps_source": (reading or {}).get("fps_source", "none"),
                },
                "active_game": copy.deepcopy(self.active_game),
                "benchmark": benchmark_public,
                "benchmarks": copy.deepcopy(self.benchmarks),
                "tuner": tuner_public,
                "auto_result": copy.deepcopy(self.auto_result),
                "games": games_public,
                "game_presets": game_presets(self.card.get("vram_gb")),
                "events": copy.deepcopy(self.events[-30:]),
                "guard_events": copy.deepcopy(self.guard_events[-20:]),
                "power_cap_w": estimated_power_cap_w(
                    self.safety, self.card.get("board_power_w")
                ),
                "version": VERSION,
                "server_time": time.time(),
                "defaults": {
                    "step_seconds": 12,
                    "step_options": [8, 12, 20],
                    "benchmark_durations": [15, 30, 60],
                },
            }

    # --------------------------------------------------------------- smoke test
    def run_smoke_test(self):
        """Run the read-only hardware check and store the report."""
        with self.lock:
            if self.tuner_state.get("active"):
                raise ConflictError("Auto-tune is running. Wait for it to finish before running the smoke test.")
            if self.mode != "live":
                report = simulation_smoke_report(self.info)
            else:
                runner = getattr(self.provider, "run_smoke_test", None)
                if not callable(runner):
                    raise ProviderError(
                        "The active backend does not support the read-only smoke test.",
                        stage="smoke",
                        hint="Restart PulseTune in live ADLX mode on Windows, or run: py app.py --smoke-test",
                    )
                report = runner()
            self.smoke_result = report
            status = report.get("status")
            level = "success" if status == "pass" else ("warn" if status in ("warn", "simulation") else "danger")
            self._log(f"Read-only smoke test: {status}. No tuning settings were changed by the test.", level)
            return copy.deepcopy(report)

    # ---------------------------------------------------------------- profiles
    def apply_profile(self, profile_id):
        if not isinstance(profile_id, str) or not profile_id.strip():
            raise ValueError("A profile id is required.")
        with self.lock:
            if self.tuner_state.get("active"):
                raise ConflictError("Auto-tune is running. Wait for it to finish or cancel it.")
            profile = self._find_profile_locked(profile_id)
            if profile is None:
                raise NotFoundError(f"Profile not found: {profile_id}")
            return self._apply_profile_locked(profile, profile_id)

    def reset_stock(self):
        with self.lock:
            if self.tuner_state.get("active"):
                raise ConflictError("Auto-tune is running. Wait for it to finish or cancel it.")
            result = self.provider.reset()
            self.active_profile_id = "stock"
            self.last_applied = self._applied_record("stock", "Safe Stock", result)
            self.guard.reset()
            self.guard_override = False
            self.guard_original_profile_id = None
            if not getattr(self.provider, "tuning_blocked_reason", None):
                self.tuning_blocked_reason = None
                self.sensor_lockout = False
            self._log("Factory settings restored.", "info")
            return self.last_applied

    def create_profile(self, data):
        with self.lock:
            profile = make_custom_profile(
                data, self.safety, self.info["stock"], self.info["ranges"]
            )
            self.saved_profiles.append(profile)
            self._persist_locked()
            self._log(f"Saved custom profile: {profile['name']}.", "info")
            return public_profile(
                profile,
                self.safety,
                self.info["stock"],
                self.info["ranges"],
                self.active_profile_id,
            )

    def delete_profile(self, profile_id):
        with self.lock:
            profile = find_profile(self.saved_profiles, profile_id)
            if profile is None:
                raise NotFoundError("Only saved custom or auto profiles can be deleted.")
            if self.active_profile_id == profile_id:
                try:
                    self._apply_profile_locked(
                        self._find_profile_locked("stock") or {},
                        "stock",
                        note="Active profile deleted. Factory settings restored.",
                        log=False,
                    )
                except Exception:
                    pass
            self.saved_profiles = [p for p in self.saved_profiles if p.get("id") != profile_id]
            self._persist_locked()
            self._log(f"Deleted profile: {profile.get('name', profile_id)}.", "info")
            return {"deleted": profile_id}

    # ------------------------------------------------------------------ safety
    def update_safety(self, raw):
        with self.lock:
            if self.tuner_state.get("active"):
                raise ConflictError("Auto-tune is running. Cancel it before changing safety limits.")
            self.safety = validate_safety(raw, base=self.safety)
            profile = self._find_profile_locked(self.active_profile_id)
            if profile is None:
                profile = self._find_profile_locked("stock")
                self.active_profile_id = "stock"
            try:
                if profile is not None:
                    self._apply_profile_locked(profile, self.active_profile_id, log=False)
            except Exception as exc:
                self._log(f"Could not reapply profile after safety change: {exc}", "warn")
                try:
                    self.provider.reset()
                    self.active_profile_id = "stock"
                    self.guard.reset()
                except Exception:
                    pass
            self._persist_locked()
            self._log("Safety envelope updated and active profile clamped.", "info")
            return copy.deepcopy(self.safety)

    # ------------------------------------------------------------------- games
    def _public_game(self, game):
        item = copy.deepcopy(game)
        item["exists"] = os.path.isfile(str(item.get("path", "")))
        item["active"] = bool(
            self.active_game and self.active_game.get("id") == item.get("id")
        )
        preset_id = str(item.get("graphics_preset") or DEFAULT_GAME_PRESET_ID)
        preset = find_game_preset(preset_id)
        if preset is None:
            preset_id = DEFAULT_GAME_PRESET_ID
            preset = find_game_preset(preset_id)
        item["graphics_preset"] = preset_id
        item["graphics"] = preset
        item["notes"] = str(item.get("notes") or "")
        return item

    def _validate_game_fields_locked(self, data, existing=None):
        base = copy.deepcopy(existing) if existing else {
            "name": "",
            "path": "",
            "args": "",
            "profile_id": "power-safe",
            "graphics_preset": DEFAULT_GAME_PRESET_ID,
            "notes": "",
            "steam_appid": None,
        }
        base.setdefault("graphics_preset", DEFAULT_GAME_PRESET_ID)
        base.setdefault("notes", "")
        if "name" in data:
            base["name"] = str(data.get("name") or "").strip()
        if "path" in data:
            base["path"] = str(data.get("path") or "").strip()
        if "args" in data:
            base["args"] = str(data.get("args") or "").strip()
        if "profile_id" in data:
            base["profile_id"] = str(data.get("profile_id") or "stock").strip()
        if "graphics_preset" in data:
            base["graphics_preset"] = str(
                data.get("graphics_preset") or DEFAULT_GAME_PRESET_ID
            ).strip()
        if "notes" in data:
            base["notes"] = str(data.get("notes") or "").strip()

        if not base["name"]:
            path = base.get("path") or ""
            base["name"] = Path(path.replace("\\", "/")).stem if path else ""
        if not base["name"]:
            raise ValueError("A game name is required.")
        if len(base["name"]) > 60:
            raise ValueError("Game name must be 60 characters or less.")
        if not base["path"]:
            raise ValueError("The path to the game executable is required.")
        if len(base["path"]) > 500:
            raise ValueError("Game path is too long.")
        if len(base["args"]) > 300:
            raise ValueError("Launch arguments must be 300 characters or less.")
        if self._find_profile_locked(base["profile_id"]) is None:
            raise ValueError("Choose a profile that exists.")
        if find_game_preset(base["graphics_preset"]) is None:
            raise ValueError("Choose an in-game graphics preset that exists.")
        if len(base["notes"]) > 500:
            raise ValueError("Game notes must be 500 characters or less.")
        return base

    def add_game(self, data):
        if not isinstance(data, dict):
            raise ValueError("Game data must be a JSON object.")
        with self.lock:
            game = self._validate_game_fields_locked(data)
            game["id"] = "game-" + uuid.uuid4().hex[:8]
            game["created_at"] = time.time()
            game["last_played"] = None
            game["steam_appid"] = data.get("steam_appid")
            self.games.append(game)
            self._persist_locked()
            self._log(f"Added game: {game['name']}.", "info")
            return self._public_game(game)

    def update_game(self, game_id, data):
        if not isinstance(data, dict):
            raise ValueError("Game data must be a JSON object.")
        with self.lock:
            game = next((g for g in self.games if g.get("id") == game_id), None)
            if game is None:
                raise NotFoundError("Game not found.")
            updated = self._validate_game_fields_locked(data, existing=game)
            keep = {"id", "created_at", "last_played", "steam_appid"}
            for key in keep:
                updated[key] = game.get(key)
            index = self.games.index(game)
            self.games[index] = updated
            self._persist_locked()
            if self.active_game and self.active_game.get("id") == game_id:
                self.active_game["name"] = updated["name"]
            return self._public_game(updated)

    def delete_game(self, game_id):
        with self.lock:
            game = next((g for g in self.games if g.get("id") == game_id), None)
            if game is None:
                raise NotFoundError("Game not found.")
            if self.active_game and self.active_game.get("id") == game_id:
                raise ConflictError("Close the running game before removing it.")
            self.games = [g for g in self.games if g.get("id") != game_id]
            self._persist_locked()
            self._log(f"Removed game: {game.get('name', game_id)}.", "info")
            return {"deleted": game_id}

    def scan_steam_games(self):
        with self.lock:
            found = scan_steam()
            existing = {str(g.get("path", "")).lower() for g in self.games}
            added = []
            skipped = 0
            for item in found:
                key = item["path"].lower()
                if key in existing:
                    skipped += 1
                    continue
                game = {
                    "id": "game-" + uuid.uuid4().hex[:8],
                    "name": item["name"][:60],
                    "path": item["path"],
                    "args": "",
                    "profile_id": "power-safe",
                    "graphics_preset": DEFAULT_GAME_PRESET_ID,
                    "notes": "",
                    "steam_appid": item.get("steam_appid"),
                    "created_at": time.time(),
                    "last_played": None,
                }
                self.games.append(game)
                existing.add(key)
                added.append(game)
            if added:
                self._persist_locked()
            message = (
                f"Steam scan found {len(found)} game(s); added {len(added)}."
                if found
                else "No installed Steam games with a clear executable were found."
            )
            self._log(message, "info")
            return {
                "found": len(found),
                "added": len(added),
                "skipped": skipped,
                "message": message,
            }

    def launch_game(self, game_id):
        with self.lock:
            game = next((g for g in self.games if g.get("id") == game_id), None)
            if game is None:
                raise NotFoundError("Game not found.")
            if self.tuner_state.get("active"):
                raise ConflictError("Auto-tune is running. Wait for it to finish before launching a game.")
            if self.active_game is not None:
                raise ConflictError(
                    f"{self.active_game.get('name', 'A game')} is already running from PulseTune."
                )
            path = str(game.get("path", ""))
            if not os.path.isfile(path):
                raise ValueError(f"Game file not found: {path}")

            previous_id = self.active_profile_id
            previous_profile = self._find_profile_locked(previous_id)
            target_profile = self._find_profile_locked(game.get("profile_id", "stock")) or self._find_profile_locked("stock")
            target_id = target_profile.get("id") if target_profile else "stock"

            # Apply the profile first. If the launch fails, restore the old tuning.
            if target_profile is not None:
                self._apply_profile_locked(
                    target_profile,
                    target_id,
                    note=f"Applied {target_profile.get('name')} for {game.get('name')}.",
                    log=False,
                )

            args_text = str(game.get("args") or "").strip()
            if os.name == "nt":
                args = [token.strip('"') for token in shlex.split(args_text, posix=False)] if args_text else []
            else:
                args = shlex.split(args_text) if args_text else []
            try:
                proc = subprocess.Popen([path] + args, cwd=str(Path(path).resolve().parent))
            except Exception as exc:
                # Restore the previous tuning; never leave a game profile half-applied.
                try:
                    if previous_profile is not None:
                        result = self.provider.apply(previous_profile, self.safety)
                        self.active_profile_id = previous_id
                        self.last_applied = self._applied_record(previous_id, previous_profile.get("name"), result)
                    else:
                        result = self.provider.reset()
                        self.active_profile_id = "stock"
                        self.last_applied = self._applied_record("stock", "Safe Stock", result)
                except Exception:
                    pass
                raise GameLaunchError(f"Could not launch {game.get('name')}: {exc}") from exc

            self.active_game = {
                "id": game_id,
                "name": game.get("name"),
                "pid": proc.pid,
                "started_at": time.time(),
                "profile_id": target_id,
                "previous_profile_id": previous_id,
                "profile_name": target_profile.get("name") if target_profile else "Safe Stock",
                "graphics_preset": game.get("graphics_preset") or DEFAULT_GAME_PRESET_ID,
                "graphics_preset_name": (find_game_preset(game.get("graphics_preset")) or find_game_preset(DEFAULT_GAME_PRESET_ID))["name"],
            }
            self._game_procs[game_id] = proc
            game["last_played"] = time.time()
            self._persist_locked()
            self._log(
                f"Launched {game.get('name')} with profile {self.active_game['profile_name']}.",
                "success",
            )
            return copy.deepcopy(self.active_game)

    # --------------------------------------------------------------- benchmarks
    def start_benchmark(self, data):
        if not isinstance(data, dict):
            raise ValueError("Benchmark data must be a JSON object.")
        try:
            duration = float(data.get("duration_s", 30))
        except (TypeError, ValueError):
            raise ValueError("Benchmark duration must be a number.") from None
        if not math.isfinite(duration) or duration < 3 or duration > 300:
            raise ValueError("Benchmark duration must be between 3 and 300 seconds.")
        with self.lock:
            if self.tuner_state.get("active"):
                raise ConflictError("Auto-tune is running. Its GPU load is already active.")
            if self.active_benchmark is not None:
                raise ConflictError("A benchmark is already running.")
            session_id = uuid.uuid4().hex
            self.active_benchmark = {
                "id": session_id,
                "started_at": time.time(),
                "duration_s": duration,
            }
            self._fps_feeds.pop(session_id, None)
            return copy.deepcopy({
                "session_id": session_id,
                "started_at": self.active_benchmark["started_at"],
                "duration_s": duration,
                "mode": self.mode,
            })

    def record_feed(self, session_id, fps):
        if not isinstance(session_id, str) or not session_id:
            raise ValueError("A feed session id is required.")
        try:
            value = float(fps)
        except (TypeError, ValueError):
            raise ValueError("FPS feed value must be a number.") from None
        if not math.isfinite(value) or value < 0 or value > 5000:
            raise ValueError("FPS feed value is out of range.")
        with self.lock:
            allowed = False
            if self.active_benchmark is not None and self.active_benchmark["id"] == session_id:
                allowed = True
            if (
                self.tuner_state.get("active")
                and self.tuner_state.get("feed_id") == session_id
            ):
                allowed = True
            if not allowed:
                raise ValueError("This benchmark feed is not active.")
            self._fps_feeds[session_id] = {"fps": round(value, 2), "ts": time.time()}
            return {"ok": True}

    def cancel_benchmark(self, session_id=None):
        with self.lock:
            if self.active_benchmark is None:
                return {"cancelled": False}
            if session_id and self.active_benchmark["id"] != session_id:
                raise ValueError("Benchmark session does not match.")
            bid = self.active_benchmark["id"]
            self.active_benchmark = None
            self._fps_feeds.pop(bid, None)
            return {"cancelled": True}

    @staticmethod
    def _benchmark_extras(data):
        """Validated optional load facts a client sends with a finished run."""
        extras = {}
        for key, limit in (("renderer", 120), ("resolution", 32), ("quality", 24)):
            value = data.get(key)
            if isinstance(value, str) and value.strip():
                extras[key] = value.strip()[:limit]
        for key, ceiling in (("samples_per_pixel", 64), ("frames", 10000000)):
            value = data.get(key)
            if isinstance(value, bool):
                continue
            if isinstance(value, (int, float)) and math.isfinite(value) and 0 <= value <= ceiling:
                extras[key] = int(value)
        return extras

    def finish_benchmark(self, data):
        if not isinstance(data, dict):
            raise ValueError("Benchmark data must be a JSON object.")
        session_id = data.get("session_id")
        with self.lock:
            if self.active_benchmark is None:
                raise ConflictError("No benchmark is running.")
            if self.active_benchmark["id"] != session_id:
                raise ConflictError("This benchmark session is no longer active.")
            bm = self.active_benchmark
            started_at = bm["started_at"]
            duration_planned = bm["duration_s"]
            finished_at = time.time()
            actual_duration = round(max(0.1, finished_at - started_at), 1)

            raw_samples = data.get("samples")
            if not isinstance(raw_samples, list):
                raw_samples = []
            fps_samples = []
            for value in raw_samples:
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                if math.isfinite(number) and number > 0:
                    fps_samples.append(number)

            history_window = [h for h in self.history if h.get("ts", 0) >= started_at - 0.25]
            warmup = min(3.0, actual_duration * 0.15) if actual_duration > 4 else 0.0
            sensor_window = [h for h in history_window if h.get("ts", 0) >= started_at + warmup]
            if not sensor_window:
                sensor_window = history_window

            fps_source = "benchmark"
            if self.mode != "live" or len(fps_samples) < 3:
                # Simulation owns its own model. Live mode falls back to ADLX if the
                # browser stopped sending samples.
                fallback_fps = [
                    float(h["fps"])
                    for h in sensor_window
                    if h.get("fps") is not None and h.get("loaded")
                ]
                if self.mode != "live":
                    fps_samples = fallback_fps
                    fps_source = "simulation"
                elif len(fps_samples) < 3:
                    fps_samples = fallback_fps
                    fps_source = "adlx"

            avg_fps = sum(fps_samples) / len(fps_samples) if fps_samples else None
            sorted_fps = sorted(fps_samples)
            low_count = max(1, int(math.ceil(len(sorted_fps) * 0.01))) if sorted_fps else 0
            low_1_fps = sum(sorted_fps[:low_count]) / low_count if low_count else None
            max_fps = max(fps_samples) if fps_samples else None

            def collect(key, source=None):
                rows = sensor_window if source is None else source
                return [h.get(key) for h in rows if h.get(key) is not None]

            all_window = history_window or sensor_window
            edges = collect("edge_c")
            hotspots = collect("hotspot_c")
            power = collect("power_w")
            clocks = collect("clock_mhz")
            fans = collect("fan_pct")
            all_edges = [h.get("edge_c") for h in all_window if h.get("edge_c") is not None]
            all_hotspots = [h.get("hotspot_c") for h in all_window if h.get("hotspot_c") is not None]

            summary = {
                "id": "bm-" + uuid.uuid4().hex[:8],
                "created_at": finished_at,
                "mode": self.mode,
                "source": "built-in GPU benchmark",
                "profile_id": self.active_profile_id,
                "profile_name": (
                    self.last_applied.get("profile_name")
                    if self.last_applied
                    else "Safe Stock"
                ),
                "avg_fps": round(avg_fps, 1) if avg_fps is not None else None,
                "low_1_fps": round(low_1_fps, 1) if low_1_fps is not None else None,
                "max_fps": round(max_fps, 1) if max_fps is not None else None,
                "fps_samples": len(fps_samples),
                "fps_source": fps_source,
                "duration_s": actual_duration,
                "duration_planned_s": duration_planned,
                "avg_edge_c": round(sum(edges) / len(edges), 1) if edges else None,
                "peak_edge_c": round(max(all_edges), 1) if all_edges else None,
                "avg_hotspot_c": round(sum(hotspots) / len(hotspots), 1) if hotspots else None,
                "peak_hotspot_c": round(max(all_hotspots), 1) if all_hotspots else None,
                "avg_power_w": round(sum(power) / len(power), 1) if power else None,
                "avg_clock_mhz": round(sum(clocks) / len(clocks), 0) if clocks else None,
                "avg_fan_pct": round(sum(fans) / len(fans), 1) if fans else None,
            }
            # Optional facts about the load itself, reported by the native GL
            # widget (renderer, drawing-buffer size, per-pixel work, frames
            # actually rendered). They make the FPS number checkable instead
            # of a bare figure.
            summary.update(self._benchmark_extras(data))
            self.active_benchmark = None
            self._fps_feeds.pop(session_id, None)
            self.benchmarks.append(summary)
            self.benchmarks = self.benchmarks[-BENCHMARK_HISTORY_LIMIT:]
            self._persist_locked()
            if summary["avg_fps"] is not None:
                self._log(
                    f"Benchmark complete: {summary['avg_fps']:.1f} avg FPS, "
                    f"1% low {summary['low_1_fps']} FPS.",
                    "success",
                )
            return copy.deepcopy(summary)

    # --------------------------------------------------------------- auto-tune
    def start_auto_tune(self, data=None):
        data = data or {}
        if not isinstance(data, dict):
            raise ValueError("Auto-tune data must be a JSON object.")
        raw_step = data.get("step_seconds", 12)
        try:
            step_seconds = float(raw_step)
        except (TypeError, ValueError):
            raise ValueError("Step duration must be a number.") from None
        min_step = 0.05 if self.mode == "simulation" else 4.0
        if not math.isfinite(step_seconds) or step_seconds < min_step or step_seconds > 60:
            raise ValueError(
                f"Step duration must be between {min_step:g} and 60 seconds."
            )
        use_builtin_load = bool(data.get("use_builtin_load", True))
        with self.lock:
            if self.tuner_state.get("active"):
                raise ConflictError("Auto-tune is already running.")
            if self.active_benchmark is not None:
                raise ConflictError("A benchmark is running. Finish it before auto-tune.")
            if self.active_game is not None and use_builtin_load:
                raise ConflictError(
                    "Close the running game before auto-tune, or turn off the built-in GPU load "
                    "to tune while the game is running."
                )
            self._require_tuning_ready_locked("start auto-tune")
            caps = self.info.get("capabilities") or {}
            if not caps.get("auto_tune", True):
                issues = self.info.get("capability_issues") or {}
                detail = issues.get("clock") or issues.get("power") or "Core clock or power limit control is not available."
                raise ProviderError(
                    f"Auto-tune needs core clock and power limit control. {detail} "
                    "No settings were changed. Run the read-only smoke test for the full report.",
                    stage="preflight",
                    hint="Update AMD Software: Adrenalin so the driver exposes tuning controls, then run the smoke test.",
                )
            previous_id = self.active_profile_id
            previous_profile = self._find_profile_locked(previous_id)
            feed_id = uuid.uuid4().hex if use_builtin_load else None
            if feed_id:
                self._fps_feeds.pop(feed_id, None)
            self.guard.reset()
            self.guard_override = False
            self.guard_original_profile_id = None
            self.tuner_stop = threading.Event()
            self.tuner_state = {
                "active": True,
                "phase": "starting",
                "progress": 0.0,
                "message": "Preparing the tuning run...",
                "current": copy.deepcopy(self.current_reading),
                "trials": [],
                "result": None,
                "feed_id": feed_id,
                "started_at": time.time(),
                "elapsed_s": 0.0,
                "step_seconds": step_seconds,
                "previous_profile_id": previous_id,
                "previous_profile_name": previous_profile.get("name") if previous_profile else None,
                "use_builtin_load": use_builtin_load,
            }
            self._log(
                f"Auto-tune started with a {step_seconds:g}s test window."
                + (" Built-in GPU load will be used." if use_builtin_load else " Using the running application's FPS."),
                "info",
            )
            thread = threading.Thread(
                target=self._tune_worker,
                args=(step_seconds, copy.deepcopy(previous_profile), previous_id),
                name="pulsetune-autotune",
                daemon=True,
            )
            self.tuner_thread = thread
            response = copy.deepcopy(self.tuner_state)
        thread.start()
        return response

    def cancel_auto_tune(self):
        with self.lock:
            if not self.tuner_state.get("active"):
                return copy.deepcopy(self.tuner_state)
            if self.tuner_stop is not None:
                self.tuner_stop.set()
            self.tuner_state["message"] = "Cancelling and restoring the previous profile..."
            return copy.deepcopy(self.tuner_state)

    def _tune_worker(self, step_seconds, previous_profile, previous_id):
        safety_snapshot = copy.deepcopy(self.safety)
        stock = copy.deepcopy(self.info["stock"])
        ranges = copy.deepcopy(self.info["ranges"])
        stop_event = self.tuner_stop
        rollback_state = {"ok": False}
        rollback_label = previous_profile.get("name") if previous_profile else "factory settings"
        if self.mode == "live":
            stability_seconds = max(4.0, min(step_seconds * 0.75, 8.0))
        else:
            stability_seconds = max(0.06, min(step_seconds * 0.75, 8.0))

        def apply_fn(profile):
            with self.lock:
                return self.provider.apply(profile, safety_snapshot)

        def reset_fn():
            with self.lock:
                return self.provider.reset()

        def rollback_fn():
            with self.lock:
                if previous_profile is not None:
                    restored = self.provider.apply(previous_profile, self.safety)
                    self.active_profile_id = previous_id
                    self.last_applied = self._applied_record(
                        previous_id, previous_profile.get("name"), restored
                    )
                    rollback_state["ok"] = True
                    return restored
                reset_result = self.provider.reset()
                self.active_profile_id = "stock"
                self.last_applied = self._applied_record("stock", "Safe Stock", reset_result)
                rollback_state["ok"] = True
                return reset_result

        def sample_fn():
            with self.lock:
                return self._sample_unlocked()

        def progress_with_trials(update):
            with self.lock:
                if self.tuner_stop is not stop_event:
                    return
                self.tuner_state["phase"] = update.get("phase")
                self.tuner_state["progress"] = round(float(update.get("progress", 0.0)), 3)
                self.tuner_state["message"] = update.get("message", "")
                self.tuner_state["elapsed_s"] = update.get("elapsed_s")
                if update.get("current") is not None:
                    self.tuner_state["current"] = copy.deepcopy(update["current"])
                self.tuner_state["trials"] = copy.deepcopy(update.get("trials") or [])

        try:
            result = run_auto_tune(
                apply_fn=apply_fn,
                reset_fn=reset_fn,
                sample_fn=sample_fn,
                stock=stock,
                ranges=ranges,
                safety=safety_snapshot,
                step_seconds=step_seconds,
                progress_cb=progress_with_trials,
                stop_event=stop_event,
                rollback_fn=rollback_fn,
                rollback_label=rollback_label,
                stability_seconds=stability_seconds,
            )
        except Exception as exc:  # tuner already catches most errors
            reset_ok = True
            reset_detail = "Factory settings were restored."
            with self.lock:
                try:
                    self.provider.reset()
                except Exception as reset_exc:
                    reset_ok = False
                    reset_detail = (
                        f"Factory reset FAILED: {reset_exc}. "
                        "Reset tuning in AMD Software: Adrenalin and restart Windows."
                    )
                    self.tuning_blocked_reason = (
                        f"Auto-tune stopped unexpectedly and the factory reset also failed: {reset_exc} "
                        "Reset tuning in AMD Software: Adrenalin and restart Windows."
                    )
            result = {
                "status": "failed",
                "message": f"Auto-tune stopped unexpectedly: {exc}. {reset_detail}",
                "profile": None,
                "baseline": None,
                "best": None,
                "trials": [],
                "fps_gain_pct": None,
                "peak_hotspot_c": None,
                "peak_edge_c": None,
                "fps_available": False,
                "duration_s": None,
                "stability": None,
                "reset_ok": reset_ok,
            }

        with self.lock:
            if self.tuner_stop is not stop_event:
                return
            now = time.time()
            status = result.get("status")
            if status == "completed" and result.get("profile"):
                auto_profile = make_auto_profile(result["profile"])
                stability_info = result.get("stability") or {}
                auto_profile["stats"] = {
                    "peak_hotspot_c": result.get("peak_hotspot_c"),
                    "peak_edge_c": result.get("peak_edge_c"),
                    "avg_fps": (result.get("best") or {}).get("avg_fps"),
                    "fps_gain_pct": result.get("fps_gain_pct"),
                    "stability_peak_hotspot_c": stability_info.get("peak_hotspot_c"),
                    "stability_avg_fps": stability_info.get("avg_fps"),
                }
                self.saved_profiles.append(auto_profile)
                # Keep only the newest few auto profiles.
                autos = sorted(
                    [p for p in self.saved_profiles if p.get("kind") == "auto"],
                    key=lambda p: p.get("created_at", 0),
                    reverse=True,
                )
                keep_ids = {p["id"] for p in autos[:AUTO_PROFILE_KEEP]}
                self.saved_profiles = [
                    p
                    for p in self.saved_profiles
                    if p.get("kind") != "auto" or p.get("id") in keep_ids
                ]
                self.active_profile_id = auto_profile["id"]
                resolved = resolve_settings(
                    result["profile"], self.safety, self.info["stock"], self.info["ranges"]
                )
                self.last_applied = self._applied_record(
                    auto_profile["id"], auto_profile["name"], {"applied": resolved, "warnings": []}
                )
                self.guard.reset()
                self.guard_override = False
                self.guard_original_profile_id = None
                result["profile_id"] = auto_profile["id"]
                result["profile_name"] = auto_profile["name"]
                self.auto_result = copy.deepcopy(result)
                self._log(result["message"], "success")
            else:
                if status == "rolled_back":
                    # The stability check failed. The tuner already restored the
                    # previous safe profile, or factory settings if that failed.
                    reset_ok = bool(result.get("reset_ok"))
                    if not rollback_state["ok"] and reset_ok:
                        self.active_profile_id = "stock"
                        self.last_applied = self._applied_record(
                            "stock",
                            "Safe Stock",
                            {
                                "applied": resolve_settings(
                                    {"id": "stock"}, self.safety, self.info["stock"], self.info["ranges"]
                                ),
                                "warnings": [],
                            },
                        )
                    if not reset_ok:
                        self.tuning_blocked_reason = (
                            "The auto-tune stability rollback failed, so tuning is blocked. "
                            + result.get("message", "")
                        )
                    if rollback_state["ok"] or reset_ok:
                        self.auto_result = copy.deepcopy(result)
                # Otherwise the tuner already reset the GPU. Restore the previous
                # profile only on a clean cancel. A safety failure stays on stock.
                elif status == "cancelled" and previous_profile is not None:
                    restored_ok = False
                    try:
                        restored = self.provider.apply(previous_profile, self.safety)
                        self.active_profile_id = previous_id
                        self.last_applied = self._applied_record(
                            previous_id, previous_profile.get("name"), restored
                        )
                        restored_ok = True
                    except Exception as exc:
                        try:
                            reset_result = self.provider.reset()
                            self.active_profile_id = "stock"
                            self.last_applied = self._applied_record(
                                "stock", "Safe Stock", reset_result
                            )
                            result["message"] = (
                                "Auto-tune cancelled. The previous profile could not be restored "
                                f"({exc}); factory settings were restored."
                            )
                        except Exception as reset_exc:
                            self.tuning_blocked_reason = (
                                f"Auto-tune was cancelled and both restore and factory reset failed: {reset_exc} "
                                "Reset tuning in AMD Software: Adrenalin and restart Windows."
                            )
                            result["message"] = (
                                "Auto-tune cancelled. Previous profile restore FAILED "
                                f"({exc}) and factory reset FAILED ({reset_exc}). "
                                "Reset tuning in AMD Software: Adrenalin and restart Windows."
                            )
                            result["reset_ok"] = False
                    if restored_ok:
                        result["message"] = "Auto-tune cancelled. Previous profile restored."
                else:
                    try:
                        reset_result = self.provider.reset()
                        self.active_profile_id = "stock"
                        self.last_applied = self._applied_record(
                            "stock", "Safe Stock", reset_result
                        )
                    except Exception as reset_exc:
                        self.tuning_blocked_reason = (
                            f"Auto-tune ended and the factory reset failed: {reset_exc} "
                            "Reset tuning in AMD Software: Adrenalin and restart Windows."
                        )
                        if result.get("reset_ok", True):
                            base_message = result.get("message", "Auto-tune ended.")
                            result["message"] = (
                                f"{base_message} Factory reset FAILED: {reset_exc}. "
                                "Reset tuning in AMD Software: Adrenalin and restart Windows."
                            )
                        result["reset_ok"] = False
                self.guard.reset()
                self.guard_override = False
                self.guard_original_profile_id = None
                if status == "rolled_back":
                    log_level = "danger" if not result.get("reset_ok") else "warn"
                elif status == "failed":
                    log_level = "danger"
                else:
                    log_level = "info"
                self._log(result.get("message", "Auto-tune ended."), log_level)

            self.tuner_state["active"] = False
            self.tuner_state["phase"] = status or "done"
            self.tuner_state["progress"] = 1.0
            self.tuner_state["message"] = result.get("message", "")
            self.tuner_state["result"] = copy.deepcopy(result)
            self.tuner_state["trials"] = copy.deepcopy(result.get("trials") or [])
            self.tuner_state["elapsed_s"] = result.get("duration_s")
            self.tuner_state["finished_at"] = now
            if self.tuner_stop is stop_event:
                self.tuner_state["feed_id"] = None
            self.tuner_thread = None
            self._persist_locked()
