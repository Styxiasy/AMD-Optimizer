"""Renderer classification and frame accounting for the native GPU load.

Deliberately Qt-free: the on-screen benchmark widget, the offscreen auto-tune
load, and the test suite all use these helpers, and the tests have to run on
machines without Qt or a GPU.

Two jobs:

* decide whether an OpenGL renderer is real hardware or a software
  rasterizer (in which case a "stress test" would load the CPU, not the card,
  and the numbers must not be reported as a GPU measurement);
* account for frames during a run: pick how much work each pixel gets, wait
  for the pipeline to settle, then measure achieved FPS over fixed windows.
"""
from __future__ import annotations

import math

# Frame time a stress run aims for at the current resolution. Rendering
# back-to-back frames that each take this long keeps the GPU pinned without
# making a single frame so long that the UI stops responding.
TARGET_FRAME_MS = 10.0

# Per-pixel samples the shader supports (must match gl_shader.MAX_SAMPLES).
MAX_SAMPLES = 16

# Load levels the benchmark offers. Each one is the frame time the run
# calibrates towards: a longer frame is more work per second on the card, so
# the user picks how heavy the stress test is instead of getting one fixed
# number. Calibration still adjusts the per-pixel sample count to land on the
# chosen frame time, so every level works at any resolution.
QUALITY_LEVELS = (
    ("Low", 5.0),
    ("Medium", 10.0),
    ("High", 16.0),
    ("Ultra", 24.0),
    ("Extreme", 40.0),
)
DEFAULT_QUALITY_INDEX = 1


def quality_index(index) -> int:
    """Clamp a requested quality level to the table."""
    try:
        value = int(index)
    except (TypeError, ValueError):
        return DEFAULT_QUALITY_INDEX
    return max(0, min(len(QUALITY_LEVELS) - 1, value))


def quality_name(index) -> str:
    """Display name of a quality level."""
    return QUALITY_LEVELS[quality_index(index)][0]


def quality_target_ms(index) -> float:
    """Target frame time in milliseconds for a quality level."""
    return float(QUALITY_LEVELS[quality_index(index)][1])

# Strings that identify a software OpenGL implementation. Checked
# case-insensitively against GL_RENDERER and GL_VENDOR.
SOFTWARE_MARKERS = (
    "llvmpipe",
    "softpipe",
    "swrast",
    "software rasterizer",
    "software renderer",
    "opengl32sw",
    "gdi generic",
    "microsoft basic render driver",
    "swiftshader",
    "mesa offscreen",
    "apple software renderer",
)


def is_software_renderer(renderer: str | None, vendor: str | None = None) -> bool:
    """True when the OpenGL renderer string describes a software rasterizer."""
    haystack = f"{renderer or ''} {vendor or ''}".lower()
    return any(marker in haystack for marker in SOFTWARE_MARKERS)


def software_renderer_message(renderer: str | None, vendor: str | None = None) -> str:
    """Plain explanation for a software renderer, with what to do about it."""
    name = (renderer or "unknown").strip() or "unknown"
    vendor_text = f" ({vendor.strip()})" if vendor and vendor.strip() else ""
    return (
        f"OpenGL is running on {name}{vendor_text}, which is a software renderer. "
        "Every frame would be drawn by the CPU, so the card would stay idle and any "
        "FPS number would be fake. PulseTune will not run a GPU stress test on it. "
        "Install or repair the AMD driver's OpenGL component (AMD Software: Adrenalin), "
        "make sure no remote-desktop or virtual-machine session is forcing a software "
        "renderer, then reopen PulseTune."
    )


def calibrate_samples(
    samples: int,
    frame_ms: float | None,
    target_ms: float = TARGET_FRAME_MS,
    max_samples: int = MAX_SAMPLES,
) -> int:
    """Next per-pixel sample count for a frame that took ``frame_ms``.

    Cost is linear in the sample count, so project the count that would land
    on ``target_ms`` and snap it to a power of two. Called once per frame
    while the run calibrates, so a wrong first guess corrects itself.
    """
    current = max(1, min(int(max_samples), int(samples)))
    if frame_ms is None or not math.isfinite(frame_ms) or frame_ms <= 0.0:
        return current
    projected = int(round(float(target_ms) / float(frame_ms) * current))
    projected = max(1, min(int(max_samples), projected))
    lower = 1
    while lower * 2 <= projected:
        lower *= 2
    upper = min(int(max_samples), lower * 2)
    if upper > lower and (projected - lower) > (upper - projected):
        return upper
    return lower


class StressRun:
    """Frame accounting for one stress run: calibrate work, then measure FPS.

    Phases:

    ``calibrate``  render frames, adjust per-pixel samples until a frame takes
                   roughly ``target_ms``. Nothing is counted yet.
    ``warmup``     keep rendering at the locked sample count while clocks
                   ramp and the pipeline settles.
    ``count``      count frames and emit an FPS sample every ``window_s``.
    ``done``       the run finished (fixed duration reached).

    ``frame_ms`` is the wall time the caller measured for the draw plus its
    GPU synchronisation, so idle time between frames never pollutes it.
    """

    PHASE_IDLE = "idle"
    PHASE_CALIBRATE = "calibrate"
    PHASE_WARMUP = "warmup"
    PHASE_COUNT = "count"
    PHASE_DONE = "done"

    def __init__(
        self,
        duration_s: float = 0.0,
        target_ms: float = TARGET_FRAME_MS,
        max_samples: int = MAX_SAMPLES,
        warmup_s: float = 0.7,
        window_s: float = 0.5,
        calibration_frames: int = 6,
    ):
        self.duration_s = max(0.0, float(duration_s or 0.0))
        self.target_ms = float(target_ms)
        self.max_samples = int(max_samples)
        self.warmup_s = float(warmup_s)
        self.window_s = float(window_s)
        self.calibration_frames = max(1, int(calibration_frames))

        self.phase = self.PHASE_IDLE
        self.samples_per_pixel = 1
        self.frames = 0            # frames counted in the measured window
        self.frames_total = 0      # frames rendered since start (all phases)
        self.samples: list[float] = []
        self.done = False

        self._started_at = 0.0
        self._last_frame_at = 0.0
        self._calibration_count = 0
        self._warmup_end = 0.0
        self._count_start = 0.0
        self._window_start = 0.0
        self._window_frames = 0

    # ------------------------------------------------------------ lifecycle
    def start(self, now: float) -> int:
        """Begin the run; returns the per-pixel sample count for frame one."""
        self.phase = self.PHASE_CALIBRATE
        self.samples_per_pixel = 1
        self.frames = 0
        self.frames_total = 0
        self.samples = []
        self.done = False
        self._started_at = float(now)
        self._last_frame_at = float(now)
        self._calibration_count = 0
        self._warmup_end = 0.0
        self._count_start = 0.0
        self._window_start = 0.0
        self._window_frames = 0
        return self.samples_per_pixel

    def begin_frame(self, now: float) -> int:
        """Per-pixel sample count the caller should render this frame with."""
        return self.samples_per_pixel

    def end_frame(self, now: float, frame_ms: float | None) -> list[float]:
        """Record a rendered frame; return any FPS samples it completed."""
        now = float(now)
        self.frames_total += 1
        self._last_frame_at = now

        if self.phase == self.PHASE_CALIBRATE:
            self._calibration_count += 1
            if frame_ms is not None:
                nxt = calibrate_samples(
                    self.samples_per_pixel, frame_ms, self.target_ms, self.max_samples
                )
                if nxt != self.samples_per_pixel:
                    self.samples_per_pixel = nxt
                    # Re-measure with the new work before locking it in.
                    self._calibration_count = 0
            if self._calibration_count >= self.calibration_frames:
                self.phase = self.PHASE_WARMUP
                self._warmup_end = now + self.warmup_s
            return []

        if self.phase == self.PHASE_WARMUP:
            if now >= self._warmup_end:
                self.phase = self.PHASE_COUNT
                self._count_start = now
                self._window_start = now
                self._window_frames = 0
                self.frames = 0
            return []

        if self.phase != self.PHASE_COUNT:
            return []

        self.frames += 1
        self._window_frames += 1
        out: list[float] = []

        window = now - self._window_start
        if window >= self.window_s:
            fps = self._window_frames / window if window > 0 else 0.0
            if math.isfinite(fps) and fps > 0:
                value = round(fps, 1)
                self.samples.append(value)
                out.append(value)
            self._window_start = now
            self._window_frames = 0

        if self.duration_s and (now - self._count_start) >= self.duration_s:
            # Take the tail of the last partial window so a short run is not
            # reported with the previous window's FPS.
            tail = now - self._window_start
            if tail >= 0.2 and self._window_frames > 0:
                fps = self._window_frames / tail
                if math.isfinite(fps) and fps > 0:
                    value = round(fps, 1)
                    self.samples.append(value)
                    out.append(value)
            self.phase = self.PHASE_DONE
            self.done = True
        return out

    # --------------------------------------------------------------- views
    @property
    def elapsed(self) -> float:
        """Seconds measured inside the counted window."""
        if not self._count_start:
            return 0.0
        if self.phase not in (self.PHASE_COUNT, self.PHASE_DONE):
            return 0.0
        return max(0.0, self._last_frame_at - self._count_start)

    @property
    def running(self) -> bool:
        return self.phase in (self.PHASE_CALIBRATE, self.PHASE_WARMUP, self.PHASE_COUNT)

    def summary(self) -> dict:
        """Facts a result view can show next to the FPS number."""
        avg = sum(self.samples) / len(self.samples) if self.samples else None
        return {
            "frames": self.frames,
            "frames_total": self.frames_total,
            "samples_per_pixel": self.samples_per_pixel,
            "fps_samples": len(self.samples),
            "avg_fps": round(avg, 1) if avg is not None else None,
        }
