"""Shared OpenGL plumbing for the native GPU load.

One small object owns the shader program, the vertex array and the uniform
locations, and draws a frame into whatever framebuffer is bound. The benchmark
widget draws into Qt's widget framebuffer; the auto-tune load draws into an
offscreen framebuffer. Both use this class, so the scene, the work scaling and
the renderer report cannot drift apart.

Three portability facts this is built around, all of them reasons the previous
raw-GL version could never have drawn a frame:

* PySide6 does not expose ``glShaderSource`` or ``glGenVertexArrays`` at all,
  so shader compilation and the vertex array go through Qt's own
  ``QOpenGLShaderProgram`` and ``QOpenGLVertexArrayObject``;
* PySide6 does not expose the ``GL_*`` constants, so the few still needed for
  viewport, clear and draw come from ``gl_enums``;
* the version-functions object is obtained through
  ``QOpenGLVersionFunctionsFactory`` (the documented route) with a fallback to
  constructing the class directly, because PySide6's signatures differ
  between releases.
"""
from __future__ import annotations

from PySide6.QtOpenGL import (
    QOpenGLFunctions_3_3_Core,
    QOpenGLShader,
    QOpenGLShaderProgram,
    QOpenGLVertexArrayObject,
)

from .gl_enums import GL_COLOR_BUFFER_BIT, GL_RENDERER, GL_SHADING_LANGUAGE_VERSION, GL_TRIANGLES, GL_VENDOR, GL_VERSION
from .gl_shader import FRAGMENT_SOURCE, MAX_SAMPLES, VERTEX_SOURCE


def core_functions(context=None):
    """Return an initialized ``QOpenGLFunctions_3_3_Core`` for ``context``.

    Raises RuntimeError when no OpenGL 3.3 core functions can be obtained, so
    the caller can say so plainly instead of drawing nothing.
    """
    funcs = None
    try:
        from PySide6.QtOpenGL import QOpenGLVersionFunctionsFactory

        funcs = QOpenGLVersionFunctionsFactory.get(_version_profile(), context)
    except Exception:
        funcs = None
    if funcs is None:
        try:
            funcs = QOpenGLFunctions_3_3_Core()
        except Exception as exc:  # pragma: no cover - depends on the Qt build
            raise RuntimeError(f"OpenGL 3.3 core functions are not available: {exc}") from exc
    try:
        ready = funcs.initializeOpenGLFunctions()
    except Exception as exc:  # pragma: no cover - depends on the Qt build
        raise RuntimeError(f"OpenGL 3.3 core functions are not available: {exc}") from exc
    if not ready:
        raise RuntimeError(
            "OpenGL 3.3 core is not available in this context. The graphics driver "
            "does not expose a 3.3 core profile."
        )
    return funcs


def _version_profile():
    """Build a 3.3 core ``QOpenGLVersionProfile`` across PySide6 versions."""
    from PySide6.QtGui import QSurfaceFormat

    try:
        from PySide6.QtOpenGL import QOpenGLVersionProfile
    except ImportError:  # pragma: no cover - some builds exposed it in QtGui
        from PySide6.QtGui import QOpenGLVersionProfile

    profile = QOpenGLVersionProfile()
    profile.setVersion(3, 3)
    profile.setProfile(QSurfaceFormat.CoreProfile)
    return profile


def gl_string(funcs, name: int) -> str:
    """Read a GL string, tolerating the bytes/str split across PySide6 versions."""
    try:
        value = funcs.glGetString(name)
    except Exception:
        return ""
    return as_text(value)


def as_text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace").strip()
    if isinstance(value, (bytearray, memoryview)):
        return bytes(value).decode("utf-8", "replace").strip()
    return str(value).strip()


class StressRenderer:
    """Compiles the stress scene and draws frames into the current framebuffer."""

    def __init__(self, funcs):
        self._f = funcs
        self._program: QOpenGLShaderProgram | None = None
        self._vao: QOpenGLVertexArrayObject | None = None
        self._u_res = -1
        self._u_time = -1
        self._u_samples = -1
        self.renderer = ""
        self.vendor = ""
        self.gl_version = ""
        self.glsl_version = ""
        self._compile()

    # ------------------------------------------------------------- set-up
    def _compile(self):
        f = self._f
        self.renderer = gl_string(f, GL_RENDERER)
        self.vendor = gl_string(f, GL_VENDOR)
        self.gl_version = gl_string(f, GL_VERSION)
        self.glsl_version = gl_string(f, GL_SHADING_LANGUAGE_VERSION)

        program = QOpenGLShaderProgram()
        if not program.addShaderFromSourceCode(QOpenGLShader.Vertex, VERTEX_SOURCE):
            raise RuntimeError("The vertex shader did not compile: " + (program.log() or "no log"))
        if not program.addShaderFromSourceCode(QOpenGLShader.Fragment, FRAGMENT_SOURCE):
            raise RuntimeError("The stress shader did not compile: " + (program.log() or "no log"))
        if not program.link():
            raise RuntimeError("The stress shader did not link: " + (program.log() or "no log"))
        self._program = program

        # A core profile needs a bound vertex array even though the full-screen
        # triangle comes from gl_VertexID, with no attributes and no buffers.
        vao = QOpenGLVertexArrayObject()
        if not vao.create():
            raise RuntimeError("Could not create a vertex array object for the stress shader.")
        self._vao = vao

        self._u_res = program.uniformLocation("u_res")
        self._u_time = program.uniformLocation("u_time")
        self._u_samples = program.uniformLocation("u_samples")
        if self._u_samples < 0:
            raise RuntimeError("The stress shader is missing its u_samples uniform.")

    # -------------------------------------------------------------- drawing
    def begin_frame(self, width: int, height: int):
        """Set the viewport for the drawing buffer and clear it."""
        f = self._f
        width = max(1, int(width))
        height = max(1, int(height))
        f.glViewport(0, 0, width, height)
        f.glClearColor(0.027, 0.04, 0.06, 1.0)
        f.glClear(GL_COLOR_BUFFER_BIT)

    def draw(self, width: int, height: int, time_s: float, samples: int):
        """Render one frame at ``width`` x ``height`` with ``samples`` per pixel."""
        f = self._f
        program = self._program
        if program is None or self._vao is None:
            return
        count = max(1, min(MAX_SAMPLES, int(samples)))
        program.bind()
        if self._u_res >= 0:
            f.glUniform2f(self._u_res, float(max(1, int(width))), float(max(1, int(height))))
        if self._u_time >= 0:
            f.glUniform1f(self._u_time, float(time_s))
        if self._u_samples >= 0:
            f.glUniform1i(self._u_samples, count)
        self._vao.bind()
        f.glDrawArrays(GL_TRIANGLES, 0, 3)
        self._vao.release()
        program.release()

    def finish(self):
        """Block until the frame's GPU work is done (accurate frame counting)."""
        try:
            self._f.glFinish()
        except Exception:
            pass

    def release(self):
        try:
            if self._vao is not None:
                self._vao.destroy()
        except Exception:
            pass
        self._vao = None
        self._program = None

    # --------------------------------------------------------------- facts
    def describe(self) -> str:
        renderer = self.renderer or "unknown renderer"
        vendor = f" ({self.vendor})" if self.vendor else ""
        return f"{renderer}{vendor}"
