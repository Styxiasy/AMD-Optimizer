"""Tests for the native GPU load's Qt-free logic.

The widget and the offscreen auto-tune load cannot be exercised here (they
need a real OpenGL context on the user's machine), but everything that decides
*what* they do - software-renderer detection, work scaling, and the
calibrate/warm-up/count frame accounting - is plain Python and is tested here.
"""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine.manager import Manager  # noqa: E402
from native import gl_quality, gl_shader  # noqa: E402
from native.gl_quality import (  # noqa: E402
    DEFAULT_QUALITY_INDEX,
    MAX_SAMPLES,
    QUALITY_LEVELS,
    StressRun,
    calibrate_samples,
    is_software_renderer,
    quality_name,
    quality_target_ms,
    software_renderer_message,
)


class RendererDetectionTests(unittest.TestCase):
    def test_software_renderers_are_detected(self):
        for renderer in (
            "llvmpipe (LLVM 15.0.7, 256 bits)",
            "softpipe",
            "Mesa OffScreen",
            "GDI Generic",
            "Microsoft Basic Render Driver",
            "ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device (Subzero)))",
            "opengl32sw",
            "Apple Software Renderer",
        ):
            self.assertTrue(is_software_renderer(renderer), renderer)

    def test_real_gpus_are_not_flagged(self):
        for renderer, vendor in (
            ("AMD Radeon RX 6650 XT", "ATI Technologies Inc."),
            ("NVIDIA GeForce RTX 4070/PCIe/SSE2", "NVIDIA Corporation"),
            ("Intel(R) UHD Graphics 630", "Intel"),
            ("AMD Radeon(TM) Graphics", "ATI Technologies Inc."),
        ):
            self.assertFalse(is_software_renderer(renderer, vendor), renderer)

    def test_vendor_string_is_also_checked(self):
        self.assertTrue(is_software_renderer("Generic Renderer", "Mesa swrast"))

    def test_missing_strings_are_not_software(self):
        self.assertFalse(is_software_renderer(None, None))
        self.assertFalse(is_software_renderer("", ""))

    def test_message_names_the_renderer_and_says_what_to_do(self):
        message = software_renderer_message("llvmpipe (LLVM 15.0.7)", "Mesa")
        self.assertIn("llvmpipe", message)
        self.assertIn("software", message.lower())
        self.assertIn("AMD", message)
        # It must not promise a number it cannot produce.
        self.assertIn("will not run", message)


class CalibrationTests(unittest.TestCase):
    def test_fast_frame_raises_the_work(self):
        # 1 ms at one sample: ~10 samples of work would hit the 10 ms target.
        self.assertEqual(calibrate_samples(1, 1.0), 8)

    def test_slow_frame_drops_the_work(self):
        self.assertEqual(calibrate_samples(8, 40.0), 2)

    def test_frame_near_target_keeps_the_work(self):
        self.assertEqual(calibrate_samples(4, 10.0), 4)

    def test_unknown_timing_keeps_the_current_count(self):
        self.assertEqual(calibrate_samples(3, None), 3)
        self.assertEqual(calibrate_samples(3, 0.0), 3)
        self.assertEqual(calibrate_samples(3, float("nan")), 3)

    def test_result_is_clamped_and_a_power_of_two(self):
        for frame_ms in (0.01, 0.5, 2.0, 9.9, 10.0, 60.0, 5000.0):
            value = calibrate_samples(1, frame_ms)
            self.assertGreaterEqual(value, 1)
            self.assertLessEqual(value, MAX_SAMPLES)
            self.assertEqual(value & (value - 1), 0, f"{frame_ms} -> {value}")

    def test_samples_never_exceed_the_shader_limit(self):
        self.assertEqual(calibrate_samples(16, 0.01), 16)
        self.assertEqual(calibrate_samples(99, 1.0), MAX_SAMPLES)


class QualityLevelTests(unittest.TestCase):
    """The benchmark load is a user choice, not one fixed number."""

    def test_levels_run_from_light_to_heavy(self):
        self.assertGreaterEqual(len(QUALITY_LEVELS), 3)
        targets = [target for _name, target in QUALITY_LEVELS]
        self.assertEqual(targets, sorted(targets))
        self.assertEqual(len(set(targets)), len(targets))
        self.assertTrue(all(target > 0 for target in targets))

    def test_default_level_exists(self):
        self.assertTrue(0 <= DEFAULT_QUALITY_INDEX < len(QUALITY_LEVELS))
        self.assertEqual(quality_name(DEFAULT_QUALITY_INDEX), "Medium")

    def test_bad_indexes_are_clamped(self):
        self.assertEqual(quality_target_ms(-5), QUALITY_LEVELS[0][1])
        self.assertEqual(quality_target_ms(999), QUALITY_LEVELS[-1][1])
        self.assertEqual(quality_name(None), "Medium")

    def test_a_heavier_level_means_a_longer_target_frame(self):
        self.assertLess(quality_target_ms(0), quality_target_ms(len(QUALITY_LEVELS) - 1))

    def test_run_calibrates_towards_the_chosen_level(self):
        # A frame costs 1 ms per sample, so a light target and a heavy one
        # settle on different amounts of work.
        light = StressRun(duration_s=1.0, target_ms=quality_target_ms(0))
        self._calibrate(light)
        heavy = StressRun(duration_s=1.0, target_ms=quality_target_ms(len(QUALITY_LEVELS) - 1))
        self._calibrate(heavy)
        self.assertGreater(heavy.samples_per_pixel, light.samples_per_pixel)

    @staticmethod
    def _calibrate(run, ms_per_sample=1.0):
        now = 0.0
        run.start(now)
        for _ in range(8):
            samples = run.begin_frame(now)
            frame_ms = ms_per_sample * samples
            now += frame_ms / 1000.0
            run.end_frame(now, frame_ms)


class ShaderTests(unittest.TestCase):
    def test_shader_is_a_33_core_program_with_the_sample_uniform(self):
        self.assertIn("#version 330 core", gl_shader.FRAGMENT_SOURCE)
        self.assertIn("uniform int u_samples;", gl_shader.FRAGMENT_SOURCE)
        self.assertIn("#version 330 core", gl_shader.VERTEX_SOURCE)
        self.assertIn("gl_VertexID", gl_shader.VERTEX_SOURCE)

    def test_loop_bound_matches_the_python_limit(self):
        marker = "#define MAX_SAMPLES "
        line = next(
            ln for ln in gl_shader.FRAGMENT_SOURCE.splitlines() if ln.startswith(marker)
        )
        self.assertEqual(int(line[len(marker):].strip()), gl_shader.MAX_SAMPLES)
        self.assertEqual(gl_shader.MAX_SAMPLES, MAX_SAMPLES)

    def test_shader_declares_every_uniform_the_renderer_sets(self):
        for uniform in ("u_res", "u_time", "u_samples"):
            self.assertIn(f"uniform ", gl_shader.FRAGMENT_SOURCE)
            self.assertIn(uniform, gl_shader.FRAGMENT_SOURCE)


class StressRunTests(unittest.TestCase):
    def _drive(self, run, frame_ms, seconds, start_at=0.0, cap=100000):
        """Feed frames of ``frame_ms`` for ``seconds`` of simulated time."""
        now = start_at
        run.start(now)
        emitted = []
        step = frame_ms / 1000.0
        for _ in range(cap):
            run.begin_frame(now)
            now += step
            emitted.extend(run.end_frame(now, frame_ms))
            if run.done:
                break
            if now - start_at > seconds + 5.0:
                break
        return now, emitted

    def test_calibration_locks_work_before_counting(self):
        run = StressRun(duration_s=1.0, warmup_s=0.2, window_s=0.25, calibration_frames=3)
        self._drive(run, 40.0, 2.0)
        # A 40 ms frame at one sample is already slow: stay at one sample.
        self.assertEqual(run.samples_per_pixel, 1)
        self.assertGreater(run.frames, 0)

    def test_fast_frames_increase_work_during_calibration(self):
        run = StressRun(duration_s=1.0, warmup_s=0.1, window_s=0.25, calibration_frames=2)
        now = 0.0
        run.start(now)
        for _ in range(2):
            run.begin_frame(now)
            now += 0.001
            run.end_frame(now, 1.0)
        self.assertGreater(run.samples_per_pixel, 1)
        self.assertEqual(run.phase, StressRun.PHASE_CALIBRATE)
        self.assertFalse(run.done)

    def test_nothing_is_counted_during_calibration_and_warmup(self):
        run = StressRun(duration_s=5.0, warmup_s=1.0, window_s=0.25, calibration_frames=3)
        now = 0.0
        run.start(now)
        # Three calibration frames plus a few warm-up frames.
        for _ in range(6):
            run.begin_frame(now)
            now += 0.02
            run.end_frame(now, 20.0)
        self.assertEqual(run.frames, 0)
        self.assertEqual(run.samples, [])

    def test_run_reports_fps_windows_and_finishes(self):
        run = StressRun(duration_s=1.0, warmup_s=0.1, window_s=0.25, calibration_frames=2)
        _, emitted = self._drive(run, 20.0, 2.0)
        self.assertTrue(run.done)
        self.assertEqual(run.phase, StressRun.PHASE_DONE)
        self.assertGreater(len(emitted), 0)
        # 20 ms per frame is 50 FPS; the accounting must say so.
        for fps in emitted:
            self.assertAlmostEqual(fps, 50.0, delta=6.0)
        summary = run.summary()
        self.assertGreater(summary["frames"], 0)
        self.assertEqual(summary["samples_per_pixel"], run.samples_per_pixel)
        self.assertAlmostEqual(summary["avg_fps"], 50.0, delta=6.0)

    def test_indefinite_run_never_finishes_on_its_own(self):
        run = StressRun(duration_s=0.0, warmup_s=0.1, window_s=0.25, calibration_frames=2)
        _, emitted = self._drive(run, 20.0, 3.0)
        self.assertFalse(run.done)
        self.assertTrue(run.running)
        self.assertGreater(len(emitted), 0)

    def test_elapsed_is_measured_inside_the_counted_window(self):
        run = StressRun(duration_s=1.0, warmup_s=0.1, window_s=0.25, calibration_frames=2)
        self._drive(run, 20.0, 2.0)
        self.assertGreaterEqual(run.elapsed, 0.9)
        self.assertLessEqual(run.elapsed, 1.6)


class BenchmarkExtrasTests(unittest.TestCase):
    """The native load's facts reach the saved benchmark summary."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="pulsetune-glq-")
        self.manager = Manager(
            mode="sim", data_dir=self.tmp, sim_thermal_scale=0.004, start_monitor=False
        )

    def tearDown(self):
        import shutil

        self.manager.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_finished_benchmark_keeps_renderer_and_work_facts(self):
        started = self.manager.start_benchmark({"duration_s": 5})
        session = started["session_id"]
        for fps in (60.0, 61.0, 59.5):
            self.manager.record_feed(session, fps)
        summary = self.manager.finish_benchmark(
            {
                "session_id": session,
                "samples": [60.0, 61.0, 59.5],
                "resolution": "1920x1080",
                "samples_per_pixel": 4,
                "frames": 312,
                "renderer": "AMD Radeon RX 6650 XT",
            }
        )
        self.assertEqual(summary["resolution"], "1920x1080")
        self.assertEqual(summary["samples_per_pixel"], 4)
        self.assertEqual(summary["frames"], 312)
        self.assertEqual(summary["renderer"], "AMD Radeon RX 6650 XT")

    def test_bogus_extras_are_dropped_not_stored(self):
        started = self.manager.start_benchmark({"duration_s": 5})
        session = started["session_id"]
        summary = self.manager.finish_benchmark(
            {
                "session_id": session,
                "samples": [60.0, 60.0, 60.0],
                "resolution": "x" * 200,
                "samples_per_pixel": -3,
                "frames": "lots",
                "renderer": 42,
            }
        )
        self.assertNotIn("samples_per_pixel", summary)
        self.assertNotIn("frames", summary)
        self.assertNotIn("renderer", summary)
        self.assertLessEqual(len(summary["resolution"]), 32)


if __name__ == "__main__":
    unittest.main()
