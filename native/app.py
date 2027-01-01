"""Native Qt application entry point for PulseTune.

Launches the standalone desktop window. This is the primary interface: it
talks to the in-process ``engine.Manager`` directly, so no HTTP server or
browser is involved.
"""
from __future__ import annotations

import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
else:
    ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import VERSION  # noqa: E402


def configure_surface_format() -> None:
    """Install the OpenGL format every context in the app must use.

    This has to run before ``QApplication`` exists. Without it Qt picks a
    format itself, and on Windows it can quietly land on the software
    rasterizer (``opengl32sw.dll``), where the GPU stays idle and the CPU
    draws every "benchmark" frame. Asking for a 3.3 core context with no
    multisampling and no swap interval also keeps the frame counter honest:
    a vsync-locked present would cap the measured FPS at the monitor rate.
    """
    from PySide6.QtGui import QSurfaceFormat

    fmt = QSurfaceFormat()
    fmt.setRenderableType(QSurfaceFormat.OpenGL)
    fmt.setVersion(3, 3)
    fmt.setProfile(QSurfaceFormat.CoreProfile)
    fmt.setDepthBufferSize(24)
    fmt.setStencilBufferSize(0)
    fmt.setAlphaBufferSize(0)
    fmt.setSamples(0)
    fmt.setSwapBehavior(QSurfaceFormat.DoubleBuffer)
    fmt.setSwapInterval(0)
    QSurfaceFormat.setDefaultFormat(fmt)


def run_native(manager, argv: list[str] | None = None) -> int:
    """Run the Qt desktop window against an already-constructed Manager."""
    configure_surface_format()

    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow
    from .theme import THEME

    app = QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("PulseTune")
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(True)
    # The stylesheet was written but never applied, so the native window came
    # up in the plain Qt palette instead of the app's dark cockpit theme.
    app.setStyleSheet(THEME)

    window = MainWindow(manager)
    window.show()
    return app.exec()
