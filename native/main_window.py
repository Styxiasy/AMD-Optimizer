"""Main window for the native PulseTune UI.

A sidebar with the navigation items (Dashboard, Tune, Benchmark, Games,
Profiles, Safety) switches between stacked views. A status poller refreshes
the active view from the in-process ``Manager`` on a timer.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QLabel,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from engine import VERSION as APP_VERSION

from .views.dashboard import DashboardView
from .views.tune import TuneView
from .views.benchmark import BenchmarkView
from .views.games import GamesView
from .views.profiles import ProfilesView
from .views.safety import SafetyView


NAV_ITEMS = [
    ("dashboard", "Dashboard", "Overview, sensors, and history"),
    ("tune", "Tune", "Safe auto-tune and live progress"),
    ("bench", "Benchmark", "DX12-class GPU stress test"),
    ("games", "Games", "Manage games and launch presets"),
    ("profiles", "Profiles", "Saved and active tuning profiles"),
    ("safety", "Safety", "Thermal and power envelopes"),
]


class MainWindow(QMainWindow):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.setWindowTitle("PulseTune")
        self.resize(1240, 820)
        self._bench_fullscreen = False
        self._build()
        self._start_poller()
        # Esc leaves a fullscreen benchmark from anywhere in the window.
        self._esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        self._esc.activated.connect(self._exit_fullscreen_benchmark)

    # ------------------------------------------------------------------ UI
    def _build(self):
        central = QWidget()
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        root.addWidget(self._build_sidebar())

        # Right column: header + stacked views.
        right = QWidget()
        self._right = right
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(28, 24, 28, 20)
        right_layout.setSpacing(18)

        header = QWidget()
        self._header = header
        header_layout = QVBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(2)
        self._eyebrow = QLabel("Overview")
        self._eyebrow.setObjectName("eyebrow")
        self._title = QLabel("Dashboard")
        self._title.setStyleSheet("font-size: 22px; font-weight: 700;")
        header_layout.addWidget(self._eyebrow)
        header_layout.addWidget(self._title)
        right_layout.addWidget(header)

        self.stack = QStackedWidget()
        self.views = {
            "dashboard": DashboardView(self.manager),
            "tune": TuneView(self.manager),
            "bench": BenchmarkView(self.manager),
            "games": GamesView(self.manager),
            "profiles": ProfilesView(self.manager),
            "safety": SafetyView(self.manager),
        }
        for key, view in self.views.items():
            self.stack.addWidget(view)
        right_layout.addWidget(self.stack, 1)
        root.addWidget(right, 1)

    def _build_sidebar(self) -> QWidget:
        sidebar = QWidget()
        self._sidebar = sidebar
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(230)
        layout = QVBoxLayout(sidebar)
        layout.setContentsMargins(20, 22, 16, 16)
        layout.setSpacing(6)

        brand = QLabel("PulseTune")
        brand.setStyleSheet("font-size: 18px; font-weight: 700; color: #ff5a1f;")
        layout.addWidget(brand)
        sub = QLabel("AMD Radeon launcher & tuner")
        sub.setObjectName("dim")
        sub.setStyleSheet("font-size: 11px;")
        layout.addWidget(sub)
        layout.addSpacing(18)

        self._nav_buttons: dict[str, QPushButton] = {}
        for key, label, _ in NAV_ITEMS:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setObjectName("ghost")
            btn.setMinimumHeight(40)
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda _checked, k=key: self._goto(k))
            if key == "dashboard":
                btn.setChecked(True)
            self._nav_buttons[key] = btn
            layout.addWidget(btn)

        layout.addStretch(1)

        mode = QLabel()
        mode.setObjectName("dim")
        mode.setWordWrap(True)
        mode.setStyleSheet("font-size: 11px; padding-top: 12px; border-top: 1px solid rgba(148,170,200,0.13);")
        self._mode_label = mode
        layout.addWidget(mode)
        ver = QLabel("v" + APP_VERSION)
        ver.setObjectName("dim")
        ver.setStyleSheet("font-size: 11px;")
        layout.addWidget(ver)
        return sidebar

    # ------------------------------------------------------------- fullscreen
    def set_benchmark_fullscreen(self, on: bool):
        """Give the benchmark the whole screen, or give the window back.

        Hiding the sidebar and header is what makes the GL view render at the
        screen's resolution instead of the size of a card inside the window.
        """
        on = bool(on)
        if on == self._bench_fullscreen:
            return
        self._bench_fullscreen = on
        self._sidebar.setVisible(not on)
        self._header.setVisible(not on)
        view = self.views.get("bench")
        if hasattr(view, "apply_fullscreen_layout"):
            view.apply_fullscreen_layout(on)
        if on:
            self.showFullScreen()
        else:
            self.showNormal()

    def _exit_fullscreen_benchmark(self):
        if self._bench_fullscreen:
            self.set_benchmark_fullscreen(False)

    # ---------------------------------------------------------------- nav
    def _goto(self, key: str):
        for k, btn in self._nav_buttons.items():
            btn.setChecked(k == key)
        self.stack.setCurrentWidget(self.views[key])
        item = next(i for i in NAV_ITEMS if i[0] == key)
        self._eyebrow.setText(item[1])
        self._title.setText(item[1])
        view = self.views[key]
        if hasattr(view, "on_show"):
            view.on_show()

    # --------------------------------------------------------------- poller
    def _start_poller(self):
        self._poll = QTimer(self)
        self._poll.setInterval(1000)
        self._poll.timeout.connect(self._refresh)
        self._poll.start()
        self._refresh()

    def _refresh(self):
        try:
            status = self.manager.status()
        except Exception:
            return
        self._mode_label.setText(
            "Backend: " + status.get("mode_label", "—")
            + ("\n" + status["fallback_reason"] if status.get("fallback_reason") else "")
        )
        current = self.stack.currentWidget()
        if hasattr(current, "refresh"):
            current.refresh(status)

    def closeEvent(self, event):
        for view in self.views.values():
            if hasattr(view, "shutdown"):
                view.shutdown()
        event.accept()
