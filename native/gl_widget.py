"""OpenGL benchmark widget for the native UI.

Renders the desktop port of the WebGL2 fractal scene inside the Qt window and
measures achieved FPS. Three things this widget is careful about, because the
whole point of the benchmark is a number you can trust:

* it reports which OpenGL renderer it is actually on (``GL_RENDERER`` /
  ``GL_VENDOR``) and refuses to run a stress test on a software rasterizer,
  where the "FPS" would describe the CPU;
* it draws at the full size of its view in device pixels, and scales the work
  per pixel until a frame takes a measurable amount of time, so a fast card is
  pinned instead of finishing a small box in a millisecond;
* it blocks on ``glFinish`` per frame, so the frame counter counts frames the
  GPU finished, not frames that were merely submitted.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QSize, Qt, QTimer, Signal
try:  # Qt 6 keeps QOpenGLWidget in its own module
    from PySide6.QtOpenGLWidgets import QOpenGLWidget
except ImportError:  # pragma: no cover - older/other PySide6 layouts
    from PySide6.QtOpenGL import QOpenGLWidget  # type: ignore[no-redef]
from PySide6.QtWidgets import QSizePolicy

from .gl_quality import (
    TARGET_FRAME_MS,
    StressRun,
    is_software_renderer,
    software_renderer_message,
)
from .gl_renderer import StressRenderer, core_functions

# Wall-clock budget of GPU work inside one paint event. Rendering more than one
# frame per paint keeps the card busy across the gap between paints (Qt still
# has to composite and run the event loop), while the budget keeps the window
# responsive enough to cancel.
PAINT_BUDGET_S = 0.012

# Idle preview cadence. Cheap (one sample per pixel) so it does not load the
# card when no benchmark is running.
IDLE_INTERVAL_MS = 100


class BenchmarkGLWidget(QOpenGLWidget):
    """Renders the stress scene and measures achieved FPS.

    Signals
    -------
    fps_sample(float, float)
        Measured FPS and the seconds measured so far, once per 0.5 s window.
    finished(list)
        The FPS samples of a completed run.
    renderer_ready(str, str, str, str)
        Renderer, vendor, GL version, GLSL version of the live context.
    renderer_failed(str)
        Plain reason the widget cannot run a real stress test (software
        renderer, no 3.3 core context, shader failure). No FPS is reported
        when this fires.
    """

    fps_sample = Signal(float, float)
    finished = Signal(list)
    renderer_ready = Signal(str, str, str, str)
    renderer_failed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(QSize(320, 180))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)

        self._renderer: StressRenderer | None = None
        self._failure = ""
        self._software = False
        self._run: StressRun | None = None
        self._last_summary: dict = {}
        self._clock_start = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._on_tick)

    # ---------------------------------------------------------------- state
    @property
    def renderer_name(self) -> str:
        return self._renderer.renderer if self._renderer else ""

    @property
    def vendor_name(self) -> str:
        return self._renderer.vendor if self._renderer else ""

    @property
    def failure(self) -> str:
        return self._failure

    @property
    def is_software(self) -> bool:
        return self._software

    @property
    def running(self) -> bool:
        return bool(self._run and self._run.running)

    @property
    def phase(self) -> str:
        return self._run.phase if self._run else StressRun.PHASE_IDLE

    def describe_renderer(self) -> str:
        """One line for the UI: renderer, vendor, GL version, vsync state."""
        if self._renderer is None:
            return self._failure or "OpenGL is starting…"
        parts = [self._renderer.renderer or "unknown renderer"]
        if self._renderer.vendor:
            parts.append(self._renderer.vendor)
        if self._renderer.gl_version:
            parts.append("GL " + self._renderer.gl_version)
        parts.append(self._vsync_text())
        return " · ".join(parts)

    def _vsync_text(self) -> str:
        try:
            interval = self.context().format().swapInterval()
        except Exception:
            interval = None
        if interval is None:
            return "vsync unknown"
        return "vsync off" if interval == 0 else f"vsync ON (interval {interval})"

    def render_size(self) -> tuple[int, int]:
        """Drawing-buffer size in device pixels."""
        ratio = self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 1.0
        ratio = ratio or 1.0
        return (
            max(1, int(round(self.width() * ratio))),
            max(1, int(round(self.height() * ratio))),
        )

    def run_facts(self) -> dict:
        """Resolution, work per pixel and frame count of the current (or last) run."""
        width, height = self.render_size()
        run = self._run
        facts = dict(self._last_summary) if self._last_summary else {}
        facts.update(
            {
                "resolution": f"{width}x{height}",
                "samples_per_pixel": run.samples_per_pixel if run else facts.get("samples_per_pixel", 1),
                "frames": run.frames if run else facts.get("frames", 0),
                "frames_total": run.frames_total if run else facts.get("frames_total", 0),
                "renderer": self._renderer.renderer if self._renderer else "",
            }
        )
        return facts

    # ------------------------------------------------------------------ GL
    def initializeGL(self):
        self._renderer = None
        self._failure = ""
        self._software = False
        try:
            funcs = core_functions(self.context())
            renderer = StressRenderer(funcs)
        except Exception as exc:
            self._fail(str(exc))
            return

        self._renderer = renderer
        if is_software_renderer(renderer.renderer, renderer.vendor):
            self._software = True
            self._fail(software_renderer_message(renderer.renderer, renderer.vendor))
            return

        self.renderer_ready.emit(
            renderer.renderer, renderer.vendor, renderer.gl_version, renderer.glsl_version
        )
        self._timer.start(IDLE_INTERVAL_MS)

    def _fail(self, message: str):
        self._failure = message
        self.renderer_failed.emit(message)

    def paintGL(self):
        renderer = self._renderer
        if renderer is None:
            return
        width, height = self.render_size()
        renderer.begin_frame(width, height)

        run = self._run
        if run is None or not run.running:
            # Idle preview: one cheap frame, nothing measured.
            renderer.draw(width, height, time.monotonic() - self._clock_start, 1)
            renderer.finish()
            return

        budget_end = time.monotonic() + PAINT_BUDGET_S
        while True:
            frame_start = time.monotonic()
            samples = run.begin_frame(frame_start)
            renderer.draw(width, height, frame_start - self._clock_start, samples)
            renderer.finish()
            frame_end = time.monotonic()
            for fps in run.end_frame(frame_end, (frame_end - frame_start) * 1000.0):
                self.fps_sample.emit(fps, run.elapsed)
            if run.done:
                self._finish_run()
                return
            if frame_end >= budget_end:
                return

    def resizeGL(self, w, h):
        # draw() sets the viewport from the drawing-buffer size every frame.
        pass

    # ------------------------------------------------------------ lifecycle
    def start(self, duration_s: float, target_ms: float = TARGET_FRAME_MS) -> bool:
        """Begin a benchmark run of ``duration_s`` seconds and report FPS.

        ``target_ms`` is the frame time the run calibrates towards, which is
        how the chosen quality level sets the load.
        """
        self.stop()
        if self._renderer is None or self._software:
            # Nothing to measure: say why instead of reporting a made-up FPS.
            self.renderer_failed.emit(
                self._failure or "The OpenGL renderer is not ready, so no benchmark can run."
            )
            return False
        self._clock_start = time.monotonic()
        self._run = StressRun(duration_s=duration_s, target_ms=target_ms)
        self._run.start(0.0)
        self._timer.start(0)
        self.update()
        return True

    def stop(self):
        self._timer.stop()
        self._run = None
        if self._renderer is not None and not self._software:
            self._timer.start(IDLE_INTERVAL_MS)

    def _on_tick(self):
        self.update()

    def _finish_run(self):
        run = self._run
        self._timer.stop()
        samples = list(run.samples) if run else []
        # Keep the run's facts for the result view before dropping the run.
        self._last_summary = run.summary() if run else {}
        self._run = None
        self.finished.emit(samples)
        if self._renderer is not None and not self._software:
            self._timer.start(IDLE_INTERVAL_MS)

    def cleanupGL(self):
        if self._renderer is not None:
            self._renderer.release()
            self._renderer = None
