"""Offscreen GPU load for the native auto-tuner.

The auto-tuner needs a real GPU workload plus an FPS number it can trust while
it walks clock and power steps. In the web dashboard that load is a WebGL2
canvas in the browser page. In the native app the same scene now runs here,
inside the process: an OpenGL 3.3 core context on an offscreen surface,
drawing into a framebuffer object, blocking on ``glFinish`` per frame and
reporting achieved FPS.

Why offscreen instead of the on-screen widget: the tuner runs for one to three
minutes, and a widget stops painting as soon as the user switches views. A
lost FPS feed makes the tuner's stability check fail and roll the profile back,
which would look like a tuning bug. An offscreen surface keeps rendering no
matter which view is open.

The load refuses to start on a software renderer (llvmpipe, opengl32sw and
friends): that would load the CPU, not the card, and every FPS number from it
would be a lie.
"""
from __future__ import annotations

import time

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QOffscreenSurface, QOpenGLContext, QSurfaceFormat
from PySide6.QtOpenGL import QOpenGLFramebufferObject, QOpenGLFramebufferObjectFormat

from .gl_quality import StressRun, is_software_renderer, software_renderer_message
from .gl_renderer import StressRenderer, core_functions

# Load resolution. Big enough that the shader is real work, small enough that
# a single frame stays in the tens of milliseconds on a mid-range card while
# the calibration raises the per-pixel work from there.
LOAD_WIDTH = 1280
LOAD_HEIGHT = 720

# Wall-clock budget of GPU work per timer tick, same idea as the widget.
TICK_BUDGET_S = 0.012

_PROBE_CACHE: dict | None = None


def _default_format() -> QSurfaceFormat:
    """The application default format, with vsync off for measurement."""
    fmt = QSurfaceFormat(QSurfaceFormat.defaultFormat())
    fmt.setSwapInterval(0)
    return fmt


def probe_renderer(force: bool = False) -> dict:
    """Report the OpenGL renderer available to an offscreen context.

    Returns ``{"renderer", "vendor", "gl_version", "software", "error"}``.
    Cached: the answer cannot change while the process runs, and creating a
    context per call would be wasteful.
    """
    global _PROBE_CACHE
    if _PROBE_CACHE is not None and not force:
        return dict(_PROBE_CACHE)

    result = {
        "renderer": "",
        "vendor": "",
        "gl_version": "",
        "software": False,
        "error": "",
    }
    context = QOpenGLContext()
    surface = QOffscreenSurface()
    try:
        context.setFormat(_default_format())
        if not context.create():
            raise RuntimeError(
                "No OpenGL context could be created for the GPU load. "
                "The graphics driver's OpenGL component is missing or blocked."
            )
        surface.setFormat(context.format())
        surface.create()
        if not surface.isValid():
            raise RuntimeError("No offscreen OpenGL surface could be created.")
        if not context.makeCurrent(surface):
            raise RuntimeError("The OpenGL context could not be made current.")
        funcs = core_functions(context)
        renderer = StressRenderer(funcs)
        result["renderer"] = renderer.renderer
        result["vendor"] = renderer.vendor
        result["gl_version"] = renderer.gl_version
        result["software"] = is_software_renderer(renderer.renderer, renderer.vendor)
        renderer.release()
    except Exception as exc:
        result["error"] = str(exc)
    finally:
        try:
            context.doneCurrent()
        except Exception:
            pass
        try:
            surface.destroy()
        except Exception:
            pass
    _PROBE_CACHE = dict(result)
    return dict(result)


class GpuLoadEngine(QObject):
    """Indefinite offscreen GPU load that reports achieved FPS.

    Signals
    -------
    sample(float)
        Measured FPS, once per 0.5 s window.
    failed(str)
        Plain reason the load cannot run. Nothing is rendered and no FPS is
        reported after this.
    """

    sample = Signal(float)
    failed = Signal(str)

    def __init__(self, width: int = LOAD_WIDTH, height: int = LOAD_HEIGHT, parent=None):
        super().__init__(parent)
        self.width = int(width)
        self.height = int(height)
        self._context: QOpenGLContext | None = None
        self._surface: QOffscreenSurface | None = None
        self._fbo: QOpenGLFramebufferObject | None = None
        self._renderer: StressRenderer | None = None
        self._run: StressRun | None = None
        self._failure = ""
        self._clock_start = time.monotonic()
        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    # ---------------------------------------------------------------- state
    @property
    def running(self) -> bool:
        return self._run is not None and self._run.running

    @property
    def failure(self) -> str:
        return self._failure

    @property
    def renderer_name(self) -> str:
        return self._renderer.renderer if self._renderer else ""

    def facts(self) -> dict:
        run = self._run
        return {
            "resolution": f"{self.width}x{self.height}",
            "samples_per_pixel": run.samples_per_pixel if run else 1,
            "frames": run.frames if run else 0,
            "frames_total": run.frames_total if run else 0,
            "renderer": self._renderer.renderer if self._renderer else "",
        }

    # ------------------------------------------------------------ lifecycle
    def start(self) -> bool:
        """Start the load. Returns False (and emits ``failed``) if it cannot run."""
        if self.running:
            return True
        probe = probe_renderer()
        if probe.get("error"):
            self._fail(probe["error"])
            return False
        if probe.get("software"):
            self._fail(software_renderer_message(probe.get("renderer"), probe.get("vendor")))
            return False
        try:
            self._ensure_resources()
        except Exception as exc:
            self._fail(str(exc))
            return False

        self._clock_start = time.monotonic()
        self._run = StressRun(duration_s=0.0)
        self._run.start(0.0)
        self._timer.start(0)
        return True

    def stop(self):
        self._timer.stop()
        self._run = None

    def shutdown(self):
        self.stop()
        if self._renderer is not None:
            try:
                self._make_current()
                self._renderer.release()
            except Exception:
                pass
            self._renderer = None
        try:
            if self._context is not None:
                self._context.doneCurrent()
        except Exception:
            pass
        self._fbo = None
        try:
            if self._surface is not None:
                self._surface.destroy()
        except Exception:
            pass
        self._surface = None
        self._context = None

    # -------------------------------------------------------------- internals
    def _fail(self, message: str):
        self._failure = message
        self._timer.stop()
        self._run = None
        self.failed.emit(message)

    def _ensure_resources(self):
        if self._renderer is not None:
            return
        context = QOpenGLContext()
        context.setFormat(_default_format())
        if not context.create():
            raise RuntimeError(
                "No OpenGL context could be created for the GPU load. "
                "The graphics driver's OpenGL component is missing or blocked."
            )
        surface = QOffscreenSurface()
        surface.setFormat(context.format())
        surface.create()
        if not surface.isValid():
            raise RuntimeError("No offscreen OpenGL surface could be created.")
        self._context = context
        self._surface = surface

        if not self._make_current():
            raise RuntimeError("The OpenGL context could not be made current for the GPU load.")
        try:
            funcs = core_functions(context)
            self._renderer = StressRenderer(funcs)
            if is_software_renderer(self._renderer.renderer, self._renderer.vendor):
                raise RuntimeError(
                    software_renderer_message(self._renderer.renderer, self._renderer.vendor)
                )
            fmt = QOpenGLFramebufferObjectFormat()
            fmt.setAttachment(QOpenGLFramebufferObject.NoAttachment)
            fmt.setSamples(0)
            fbo = QOpenGLFramebufferObject(self.width, self.height, fmt)
            if not fbo.isValid():
                raise RuntimeError(
                    "Could not create the offscreen framebuffer for the GPU load."
                )
            self._fbo = fbo
        finally:
            try:
                context.doneCurrent()
            except Exception:
                pass

    def _make_current(self) -> bool:
        if self._context is None or self._surface is None:
            return False
        try:
            return bool(self._context.makeCurrent(self._surface))
        except Exception:
            return False

    def _tick(self):
        run = self._run
        if run is None or not run.running:
            return
        if self._renderer is None or self._fbo is None:
            return
        if not self._make_current():
            self._fail("The OpenGL context for the GPU load could not be made current.")
            return
        try:
            self._fbo.bind()
            budget_end = time.monotonic() + TICK_BUDGET_S
            while True:
                frame_start = time.monotonic()
                samples = run.begin_frame(frame_start)
                self._renderer.begin_frame(self.width, self.height)
                self._renderer.draw(
                    self.width, self.height, frame_start - self._clock_start, samples
                )
                self._renderer.finish()
                frame_end = time.monotonic()
                for fps in run.end_frame(frame_end, (frame_end - frame_start) * 1000.0):
                    self.sample.emit(fps)
                if frame_end >= budget_end:
                    break
            self._fbo.release()
        except Exception as exc:
            self._fail(f"The GPU load stopped: {exc}")
        finally:
            try:
                self._context.doneCurrent()
            except Exception:
                pass
