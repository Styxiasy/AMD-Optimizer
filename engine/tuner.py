"""Safe auto-tuner.

The search order is deliberate:
  1. Measure a factory baseline.
  2. Apply an active cooling curve and the highest allowed power limit.
     If that reaches the target, try lower power levels.
  3. Raise the core clock in small, even steps until the temperature target
     is reached or performance stops improving.
  4. Apply the best passing profile, then run a short stability check under
     load. If FPS drops or temperatures approach the safety limits, restore
     the previous safe profile. Any hard-limit breach stops the run and
     restores factory settings.

Voltage and memory clocks are never changed by the auto-tuner.
"""
from __future__ import annotations

import copy
import math
import threading
import time

from .safety import (
    clock_step_mhz,
    max_clock_offset_mhz,
    resolve_settings,
    fan_curve,
)

# A stability check fails if average FPS falls this much below the best trial.
STABILITY_FPS_DROP_PCT = 3.0


class TuneCancelled(Exception):
    pass


class TuneFailed(Exception):
    pass


def _mean(values):
    return sum(values) / float(len(values)) if values else None


def _round_or_none(value, digits=1):
    if value is None:
        return None
    return round(float(value), digits)


def _max_or_none(values):
    values = [v for v in values if v is not None]
    return max(values) if values else None


def _min_or_none(values):
    values = [v for v in values if v is not None]
    return min(values) if values else None


def _one_percent_low(values):
    values = sorted(float(v) for v in values if v is not None)
    if not values:
        return None
    count = max(1, int(math.ceil(len(values) * 0.01)))
    return _mean(values[:count])


def _summarize(samples, fps_values, resolved, safety, stock, ranges):
    edges = [s.get("edge_c") for s in samples if s.get("edge_c") is not None]
    hotspots = [s.get("hotspot_c") for s in samples if s.get("hotspot_c") is not None]
    powers = [s.get("power_w") for s in samples if s.get("power_w") is not None]
    clocks = [s.get("clock_mhz") for s in samples if s.get("clock_mhz") is not None]
    fans = [s.get("fan_pct") for s in samples if s.get("fan_pct") is not None]

    avg_fps = _mean(fps_values)
    avg_edge = _mean(edges)
    peak_edge = _max_or_none(edges)
    avg_hotspot = _mean(hotspots)
    peak_hotspot = _max_or_none(hotspots)

    edge_limit = float(safety["edge_limit_c"])
    hotspot_limit = float(safety["hotspot_limit_c"])
    edge_target = float(safety["edge_target_c"])
    hotspot_target = float(safety["hotspot_target_c"])
    hard_hit = (peak_edge is not None and peak_edge >= edge_limit) or (
        peak_hotspot is not None and peak_hotspot >= hotspot_limit
    )
    thermal_hit = (peak_edge is not None and peak_edge >= edge_target) or (
        peak_hotspot is not None and peak_hotspot >= hotspot_target
    )

    return {
        "clock_offset_mhz": resolved["clock_offset_mhz"],
        "max_clock_mhz": resolved["max_clock_mhz"],
        "power_limit_pct": resolved["power_limit_pct"],
        "voltage_mv": resolved["voltage_mv"],
        "avg_fps": _round_or_none(avg_fps, 1),
        "low_1_fps": _round_or_none(_one_percent_low(fps_values), 1),
        "max_fps": _round_or_none(_max_or_none(fps_values), 1),
        "avg_edge_c": _round_or_none(avg_edge, 1),
        "peak_edge_c": _round_or_none(peak_edge, 1),
        "avg_hotspot_c": _round_or_none(avg_hotspot, 1),
        "peak_hotspot_c": _round_or_none(peak_hotspot, 1),
        "avg_power_w": _round_or_none(_mean(powers), 1),
        "avg_clock_mhz": _round_or_none(_mean(clocks), 0),
        "avg_fan_pct": _round_or_none(_mean(fans), 1),
        "sample_count": len(samples),
        "hard_hit": bool(hard_hit),
        "thermal_hit": bool(thermal_hit),
    }


def _profile(offset, power, curve, name="Auto-tune candidate", kind="candidate"):
    return {
        "id": "candidate",
        "name": name,
        "kind": kind,
        "clock_offset_mhz": int(offset),
        "power_limit_pct": int(power),
        "voltage_offset_mv": 0,
        "fan_preset": "custom",
        "fan_curve": copy.deepcopy(curve),
    }


def run_auto_tune(
    *,
    apply_fn,
    reset_fn,
    sample_fn,
    stock,
    ranges,
    safety,
    step_seconds=12.0,
    progress_cb=None,
    stop_event=None,
    rollback_fn=None,
    rollback_label=None,
    stability_seconds=None,
):
    """Run the tuning search and return a serializable result dict.

    rollback_fn (optional) restores the profile that was active before this
    run. The manager passes it so a failed stability check returns to the
    previous safe profile. Without it, reset_fn is used.
    """
    safety = copy.deepcopy(safety)
    stop = stop_event or threading.Event()
    started_at = time.time()
    step_seconds = float(step_seconds)
    if step_seconds <= 0:
        raise ValueError("step_seconds must be positive.")
    if stability_seconds is None:
        stability_seconds = max(0.06, min(step_seconds * 0.75, 8.0))
    stability_seconds = float(stability_seconds)
    if stability_seconds <= 0:
        raise ValueError("stability_seconds must be positive.")
    rollback_label = rollback_label or "factory settings"

    trials = []
    baseline = None
    best = None
    best_profile = None
    fps_mode = False
    current_phase = "starting"

    curve = fan_curve("aggressive", safety)
    stock_clock = float(stock["clock_mhz"])
    clock_range = ranges.get("clock") or {}
    power_range = ranges.get("power") or {}
    step_mhz = clock_step_mhz(stock, ranges)
    max_offset = max_clock_offset_mhz(safety, stock, ranges)
    top_offset = int(math.floor(max_offset / step_mhz + 1e-9) * step_mhz)
    max_steps = int(top_offset // step_mhz) if step_mhz > 0 else 0

    power_cap = min(float(safety["power_limit_cap_pct"]), float(power_range.get("max", 20)))
    power_min = float(power_range.get("min", -20))
    power_candidates = []
    for value in (power_cap, 0.0, -5.0, -10.0, -15.0):
        if value < power_min - 1e-9:
            continue
        rounded = int(round(value))
        if rounded not in power_candidates:
            power_candidates.append(rounded)
    if not power_candidates:
        power_candidates = [0]

    total_estimate = max(2, 1 + len(power_candidates) + max_steps + 1)
    done = 0

    def emit(phase, progress, message, current=None):
        nonlocal current_phase
        current_phase = phase
        if progress_cb is None:
            return
        progress_cb(
            {
                "phase": phase,
                "progress": max(0.0, min(1.0, float(progress))),
                "message": message,
                "current": current,
                "elapsed_s": round(time.time() - started_at, 1),
                "trials": copy.deepcopy(trials),
            }
        )

    def check_stop():
        if stop.is_set():
            raise TuneCancelled()

    def wait(seconds):
        end = time.monotonic() + max(0.0, seconds)
        while True:
            check_stop()
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(0.08, remaining))

    def progress_fraction(done_count):
        return 0.06 + 0.88 * min(1.0, done_count / float(total_estimate))

    def take_sample(label):
        try:
            sample = sample_fn()
        except TuneFailed:
            raise
        except Exception as exc:
            raise TuneFailed(
                f"Could not read GPU sensors during {label}: {exc} "
                "No tuning profile was kept."
            ) from exc
        if sample is None:
            raise TuneFailed(
                f"The GPU provider returned no readings during {label}. "
                "No tuning profile was kept."
            )
        return sample

    def collect_window(seconds, label, poll_limit=0.2, emit_phase="testing", emit_progress=None):
        """Sample for a fixed window. Returns (samples, fps_values, stopped_for_hard_limit)."""
        settle = min(seconds * 0.35, max(0.0, seconds - 0.02))
        measure = max(0.02, seconds - settle)
        wait(settle)
        end = time.monotonic() + measure
        samples = []
        fps_values = []
        last_emit = 0.0
        max_poll = poll_limit if measure > 0.6 else max(0.01, measure / 8.0)
        hard_stopped = False
        while True:
            check_stop()
            now = time.monotonic()
            if now >= end:
                break
            sample = take_sample(label)
            samples.append(sample)
            if sample.get("fps") is not None:
                fps_values.append(float(sample["fps"]))
            peak_edge = sample.get("edge_c")
            peak_hot = sample.get("hotspot_c")
            if (
                peak_edge is not None and peak_edge >= float(safety["edge_limit_c"])
            ) or (
                peak_hot is not None and peak_hot >= float(safety["hotspot_limit_c"])
            ):
                hard_stopped = True
                break
            if now - last_emit >= 0.35:
                if emit_phase == "testing":
                    emit("testing", progress_fraction(max(0, done - 0.5)), label, sample)
                else:
                    emit(emit_phase, emit_progress if emit_progress is not None else 0.96, label, sample)
                last_emit = now
            remaining = end - time.monotonic()
            if remaining <= 0:
                break
            time.sleep(min(max_poll, remaining))
        return samples, fps_values, hard_stopped

    def reset_outcome():
        try:
            reset_fn()
            return True, None
        except Exception as exc:
            return False, str(exc)

    def with_reset_message(base):
        ok, detail = reset_outcome()
        if ok:
            return f"{base} Factory settings were restored.", True
        return (
            f"{base} Factory reset FAILED: {detail} "
            "Reset tuning in AMD Software: Adrenalin and restart Windows.",
            False,
        )

    def restore_previous_outcome():
        """Restore the previous safe profile, or reset when there is none."""
        if rollback_fn is None:
            ok, detail = reset_outcome()
            if ok:
                return True, "factory settings were restored"
            return False, f"factory reset failed: {detail}"
        try:
            rollback_fn()
            return True, f"previous safe profile restored ({rollback_label})"
        except Exception as exc:
            first = str(exc)
            ok, detail = reset_outcome()
            if ok:
                return True, f"factory settings were restored after the previous profile failed ({first})"
            return False, f"previous profile failed ({first}) and factory reset failed ({detail})"

    def result_base(status, message, *, profile=None, best_trial=None, reset_ok=None):
        out = {
            "status": status,
            "message": message,
            "started_at": started_at,
            "finished_at": time.time(),
            "duration_s": round(time.time() - started_at, 1),
            "profile": copy.deepcopy(profile) if profile is not None else None,
            "baseline": copy.deepcopy(baseline),
            "best": copy.deepcopy(best_trial),
            "trials": copy.deepcopy(trials),
            "fps_gain_pct": None,
            "peak_hotspot_c": None,
            "peak_edge_c": None,
            "fps_available": bool(fps_mode),
            "step_seconds": step_seconds,
            "step_mhz": step_mhz,
        }
        if reset_ok is not None:
            out["reset_ok"] = bool(reset_ok)
        return out

    def run_trial(label, kind, profile_data, offset, power):
        nonlocal done
        resolved = resolve_settings(profile_data, safety, stock, ranges)
        done += 1
        emit("testing", progress_fraction(max(0, done - 1)), label, None)
        try:
            apply_fn(profile_data)
        except Exception as exc:
            raise TuneFailed(
                f"Could not apply {label}: {exc} No tuning profile was kept."
            ) from exc

        samples, fps_values, _hard_stopped = collect_window(step_seconds, label)
        edge_readings = [s for s in samples if s.get("edge_c") is not None]
        hot_readings = [s for s in samples if s.get("hotspot_c") is not None]
        if not edge_readings and not hot_readings:
            raise TuneFailed(
                f"No valid temperature reading during {label}. The thermal guard and tuner "
                "need a temperature reading on every trial. No tuning profile was kept."
            )
        summary = _summarize(samples, fps_values, resolved, safety, stock, ranges)
        trial = {
            "index": len(trials),
            "label": label,
            "kind": kind,
            "result": "baseline" if kind == "baseline" else "pass",
            "reason": "",
            **summary,
        }
        trials.append(trial)
        return trial

    try:
        # ---- 1. Factory baseline -------------------------------------------
        emit("baseline", 0.02, "Measuring factory baseline", None)
        baseline_profile = {
            "id": "candidate",
            "name": "Baseline",
            "kind": "baseline",
            "clock_offset_mhz": 0,
            "power_limit_pct": 0,
            "voltage_offset_mv": 0,
            "fan_preset": "stock",
        }
        baseline = run_trial("Baseline · factory settings", "baseline", baseline_profile, 0, 0)
        fps_mode = baseline.get("avg_fps") is not None
        if baseline["hard_hit"]:
            baseline["result"] = "hard_stop"
            baseline["reason"] = "Hard thermal limit reached at factory settings."
            message, reset_ok = with_reset_message(
                "The card reached the hard thermal limit at factory settings. "
                "Clean the cooler, improve airflow, or raise the hard limit "
                "only if you accept the risk."
            )
            return result_base("failed", message, reset_ok=reset_ok)
        best = baseline

        # ---- 2. Cooling curve plus power search ----------------------------
        chosen_power = None
        chosen_trial = None
        for index, power in enumerate(power_candidates):
            label_parts = ["Cooling curve"]
            if power > 0:
                label_parts.append(f"+{power}% power")
            elif power < 0:
                label_parts.append(f"{power}% power")
            else:
                label_parts.append("factory power")
            if index == 0:
                label_parts.append("(max allowed)")
            label = " · ".join(label_parts)
            candidate = _profile(0, power, curve)
            trial = run_trial(label, "power", candidate, 0, power)
            if trial["hard_hit"]:
                trial["result"] = "hard_stop"
                trial["reason"] = "Hard thermal limit reached."
                message, reset_ok = with_reset_message(
                    f"The hard thermal limit was reached while testing the cooling "
                    f"curve at {power:+d}% power."
                )
                return result_base("failed", message, reset_ok=reset_ok)
            if trial["thermal_hit"]:
                trial["result"] = "thermal_stop"
                trial["reason"] = "Temperature target reached."
                continue
            trial["result"] = "pass"
            chosen_power = power
            chosen_trial = trial
            break

        if chosen_trial is None:
            message, reset_ok = with_reset_message(
                "No cooling and power setting stayed under your temperature target. "
                "Clean the cooler, lower the power ceiling, or raise the target."
            )
            return result_base("failed", message, reset_ok=reset_ok)

        best = chosen_trial
        chosen_trial["kind"] = "power"
        best_profile = _profile(0, chosen_power, curve)

        # ---- 3. Core clock search ------------------------------------------
        for step_index in range(1, max_steps + 1):
            offset = step_index * step_mhz
            resolved_clock = int(round(stock_clock + offset))
            label = f"Core clock +{offset} MHz · {resolved_clock} MHz · {chosen_power:+d}% power"
            candidate = _profile(offset, chosen_power, curve)
            trial = run_trial(label, "clock", candidate, offset, chosen_power)
            trial["label"] = label
            if trial["hard_hit"]:
                trial["result"] = "hard_stop"
                trial["reason"] = "Hard thermal limit reached."
                message, reset_ok = with_reset_message(
                    f"The hard thermal limit was reached while testing +{offset} MHz."
                )
                return result_base("failed", message, reset_ok=reset_ok)
            if trial["thermal_hit"]:
                trial["result"] = "thermal_stop"
                trial["reason"] = "Stopped at the temperature target."
                break

            if fps_mode and baseline.get("avg_fps"):
                base_fps = float(baseline["avg_fps"])
                if trial["avg_fps"] is None or trial["avg_fps"] < base_fps * 1.003:
                    trial["result"] = "no_gain"
                    trial["reason"] = "No measurable gain over the factory baseline."
                    break
                if best.get("avg_fps") is None or trial["avg_fps"] >= best["avg_fps"] * 1.003:
                    trial["result"] = "pass"
                    best = trial
                    best_profile = candidate
                else:
                    trial["result"] = "no_gain"
                    trial["reason"] = "Performance did not improve over the previous step."
                    break
            else:
                # No FPS source: use the thermal ceiling as the only limit.
                best = trial
                best_profile = candidate
                trial["result"] = "pass"

        # ---- 4. Apply the best passing profile ------------------------------
        emit("finalizing", 0.94, "Applying the best safe profile", None)
        try:
            apply_fn(best_profile)
        except Exception as exc:
            message, reset_ok = with_reset_message(
                f"Could not apply the best profile: {exc}"
            )
            return result_base("failed", message, reset_ok=reset_ok)

        offset = best["clock_offset_mhz"]
        power = best["power_limit_pct"]
        gain = None
        if baseline.get("avg_fps") and best.get("avg_fps"):
            gain = (best["avg_fps"] / baseline["avg_fps"] - 1.0) * 100.0

        # ---- 5. Stability check under load ----------------------------------
        emit(
            "stability",
            0.96,
            f"Stability check under load ({stability_seconds:g}s)",
            None,
        )
        stability_samples, stability_fps, _hard = collect_window(
            stability_seconds,
            "the stability check",
            emit_phase="stability",
            emit_progress=0.96,
        )
        stability = _summarize(
            stability_samples,
            stability_fps,
            resolve_settings(best_profile, safety, stock, ranges),
            safety,
            stock,
            ranges,
        )
        # "Approach the limits" means within 2 C of the edge hard limit or
        # within 3 C of the hotspot hard limit. Hitting a target is not enough
        # to roll back on its own.
        edge_approach = float(safety["edge_limit_c"]) - 2.0
        hotspot_approach = float(safety["hotspot_limit_c"]) - 3.0
        temp_approach = (
            stability.get("peak_edge_c") is not None
            and stability["peak_edge_c"] >= edge_approach
        ) or (
            stability.get("peak_hotspot_c") is not None
            and stability["peak_hotspot_c"] >= hotspot_approach
        )
        best_avg_fps = best.get("avg_fps")
        stability_avg_fps = stability.get("avg_fps")
        fps_drop_pct = None
        fps_dropped = False
        fps_lost = False
        if best_avg_fps is not None and float(best_avg_fps) > 0:
            if stability_avg_fps is None:
                fps_lost = True
                fps_dropped = True
            else:
                fps_drop_pct = round((1.0 - float(stability_avg_fps) / float(best_avg_fps)) * 100.0, 1)
                fps_dropped = fps_drop_pct >= STABILITY_FPS_DROP_PCT

        reasons = []
        if stability.get("hard_hit"):
            reasons.append(
                "the hard thermal limit was reached "
                f"(peak edge {stability.get('peak_edge_c')} C, peak hotspot {stability.get('peak_hotspot_c')} C)"
            )
        elif temp_approach:
            reasons.append(
                "temperatures approached the safety limits "
                f"(peak edge {stability.get('peak_edge_c')} C, peak hotspot {stability.get('peak_hotspot_c')} C; "
                f"stability ceiling edge {edge_approach:g} C, hotspot {hotspot_approach:g} C)"
            )
        if fps_lost:
            reasons.append("FPS readings were lost during the stability check")
        elif fps_dropped:
            reasons.append(
                f"FPS dropped {fps_drop_pct:g}% during the stability check "
                f"(best trial average {best_avg_fps:g} FPS, check average {stability_avg_fps:g} FPS; "
                f"allowed drop {STABILITY_FPS_DROP_PCT:g}%)"
            )

        stability_public = {
            "avg_fps": stability.get("avg_fps"),
            "peak_edge_c": stability.get("peak_edge_c"),
            "peak_hotspot_c": stability.get("peak_hotspot_c"),
            "avg_edge_c": stability.get("avg_edge_c"),
            "avg_hotspot_c": stability.get("avg_hotspot_c"),
            "sample_count": stability.get("sample_count"),
            "duration_s": stability_seconds,
            "fps_drop_pct": fps_drop_pct,
            "fps_drop_limit_pct": STABILITY_FPS_DROP_PCT,
            "temp_approach": bool(temp_approach),
            "fps_dropped": bool(fps_dropped),
            "fps_available": best_avg_fps is not None,
        }

        if reasons:
            emit(
                "rollback",
                0.99,
                f"Stability check failed. Restoring {rollback_label}.",
                None,
            )
            restored, restore_detail = restore_previous_outcome()
            reason_text = "; ".join(reasons)
            if restored:
                message = (
                    f"Stability check failed: {reason_text}. "
                    f"Rolled back to the previous safe profile ({rollback_label}): {restore_detail}. "
                    "The unstable profile was not saved."
                )
            else:
                message = (
                    f"Stability check failed: {reason_text}. Rollback FAILED: {restore_detail}. "
                    "The unstable profile was not saved. Reset tuning in AMD Software: Adrenalin "
                    "and restart Windows."
                )
            result = result_base(
                "rolled_back",
                message,
                profile=None,
                best_trial=best,
                reset_ok=restored,
            )
            result["stability"] = stability_public
            result["rolled_back_to"] = rollback_label if restored else None
            if restored:
                result["message_detail"] = restore_detail
            return result

        # ---- 6. Success -----------------------------------------------------
        duration = round(time.time() - started_at, 1)
        stability_note = (
            f"Stability check passed over {stability_seconds:g}s under load: "
            f"average {stability_avg_fps:g} FPS, peak hotspot {stability.get('peak_hotspot_c')} C, "
            f"peak edge {stability.get('peak_edge_c')} C."
            if stability_avg_fps is not None
            else (
                f"Stability check passed over {stability_seconds:g}s under load: "
                f"peak hotspot {stability.get('peak_hotspot_c')} C, peak edge {stability.get('peak_edge_c')} C. "
                "No FPS source was available, so only temperature was checked."
            )
        )
        if gain is not None:
            message = (
                f"Best safe profile: +{offset} MHz core, {power:+d}% power. "
                f"{gain:+.1f}% FPS vs factory. Peak hotspot {best['peak_hotspot_c']} C. "
                f"{stability_note}"
            )
        else:
            message = (
                f"Best safe profile: +{offset} MHz core, {power:+d}% power. "
                f"Peak hotspot {best['peak_hotspot_c']} C. {stability_note}"
            )

        profile_out = _profile(offset, power, curve, name="Auto-Tuned · Max Safe", kind="auto")
        profile_out["description"] = (
            f"Auto-tuned for maximum safe performance. Peak hotspot "
            f"{best['peak_hotspot_c']} C, target {safety['hotspot_target_c']:g} C. "
            "Passed a stability check under load."
        )
        profile_out["stats"] = {
            "peak_hotspot_c": best["peak_hotspot_c"],
            "peak_edge_c": best["peak_edge_c"],
            "avg_fps": best["avg_fps"],
            "fps_gain_pct": round(gain, 1) if gain is not None else None,
            "stability_peak_hotspot_c": stability.get("peak_hotspot_c"),
            "stability_avg_fps": stability_avg_fps,
        }
        best_copy = copy.deepcopy(best)
        best_copy["result"] = "best"
        emit("done", 1.0, message, None)
        result = result_base("completed", message, profile=profile_out, best_trial=best_copy)
        result.update(
            {
                "fps_gain_pct": round(gain, 1) if gain is not None else None,
                "peak_hotspot_c": best["peak_hotspot_c"],
                "peak_edge_c": best["peak_edge_c"],
                "stability": stability_public,
            }
        )
        return result

    except TuneCancelled:
        message, reset_ok = with_reset_message("Auto-tune cancelled.")
        return result_base("cancelled", message, reset_ok=reset_ok)
    except TuneFailed as exc:
        message, reset_ok = with_reset_message(str(exc))
        return result_base("failed", message, reset_ok=reset_ok)
    except Exception as exc:  # defensive: never leave the card in a test profile
        message, reset_ok = with_reset_message(f"Auto-tune stopped: {exc}.")
        return result_base("failed", message, reset_ok=reset_ok)
