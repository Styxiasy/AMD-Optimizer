"""Native Qt application entry point for PulseTune.

Launches the standalone desktop window. This is the primary interface: it
talks to the in-process ``engine.Manager`` directly, so no HTTP server or
browser is involved.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

if getattr(sys, "frozen", False):
    ROOT = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
else:
    ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import VERSION  # noqa: E402


def run_native(manager, argv: list[str] | None = None) -> int:
    """Run the Qt desktop window against an already-constructed Manager."""
    from PySide6.QtWidgets import QApplication

    from .main_window import MainWindow

    app = QApplication(sys.argv if argv is None else argv)
    app.setApplicationName("PulseTune")
    app.setApplicationVersion(VERSION)
    app.setQuitOnLastWindowClosed(True)

    window = MainWindow(manager)
    window.show()
    return app.exec()
