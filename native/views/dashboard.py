"""Dashboard view: GPU status, live sensors, and history."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)

from ..theme import COLORS


def _card(title: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(20, 18, 20, 18)
    layout.setSpacing(12)
    if title:
        head = QLabel(title)
        head.setObjectName("eyebrow")
        layout.addWidget(head)
    return card, layout


class DashboardView(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        # Hero + side status.
        top = QHBoxLayout()
        top.setSpacing(18)

        hero, hero_layout = _card("GPU")
        self._gpu_name = QLabel("—")
        self._gpu_name.setObjectName("bigValue")
        self._gpu_name.setStyleSheet("font-size: 22px; font-weight: 700;")
        hero_layout.addWidget(self._gpu_name)
        self._mode_pill = QLabel("—")
        self._mode_pill.setObjectName("metricValue")
        hero_layout.addWidget(self._mode_pill)
        self._fallback = QLabel("")
        self._fallback.setObjectName("hint")
        hero_layout.addWidget(self._fallback)
        top.addWidget(hero, 3)

        side, side_layout = _card("Backend")
        self._sensor_label = QLabel("—")
        side_layout.addWidget(self._sensor_label)
        self._guard_label = QLabel("—")
        side_layout.addWidget(self._guard_label)
        self._active_profile_label = QLabel("—")
        side_layout.addWidget(self._active_profile_label)
        self._power_cap_label = QLabel("—")
        side_layout.addWidget(self._power_cap_label)
        top.addWidget(side, 2)
        root.addLayout(top)

        # Live sensor grid.
        sensors, sensors_layout = _card("Live sensors")
        grid = QHBoxLayout()
        grid.setSpacing(14)
        self._metric_labels = {}
        for key, label in [
            ("edge", "Edge °C"),
            ("hotspot", "Hotspot °C"),
            ("clock", "Clock MHz"),
            ("power", "Power W"),
            ("fan", "Fan %"),
            ("fps", "FPS"),
        ]:
            col = QFrame()
            col.setObjectName("cardAlt")
            col_layout = QVBoxLayout(col)
            col_layout.setContentsMargins(16, 12, 16, 12)
            col_layout.setSpacing(4)
            name = QLabel(label)
            name.setObjectName("dim")
            name.setStyleSheet("font-size: 11px;")
            val = QLabel("—")
            val.setObjectName("metricValue")
            col_layout.addWidget(name)
            col_layout.addWidget(val)
            self._metric_labels[key] = val
            grid.addWidget(col)
        sensors_layout.addLayout(grid)
        root.addWidget(sensors)

        # History chart (simple canvas).
        chart, chart_layout = _card("Temperature & clock history")
        self._chart = HistoryChart()
        chart_layout.addWidget(self._chart)
        root.addWidget(chart, 1)

    # -------------------------------------------------------------- refresh
    def refresh(self, status: dict):
        gpu = status.get("gpu") or {}
        self._gpu_name.setText(gpu.get("name", "—"))
        mode = status.get("mode_label", "—")
        self._mode_pill.setText(mode)
        self._mode_pill.setStyleSheet(
            "color: " + (COLORS["green"] if status.get("mode") == "live" else COLORS["amber"])
            + "; font-size: 20px; font-weight: 600;"
        )
        fb = status.get("fallback_reason")
        self._fallback.setText(fb or "")

        sensor = status.get("sensor") or {}
        if sensor.get("ok"):
            self._sensor_label.setText("Sensor: connected")
            self._sensor_label.setStyleSheet("color: " + COLORS["green"] + ";")
        else:
            self._sensor_label.setText("Sensor: " + (sensor.get("hint") or sensor.get("error") or "unavailable"))
            self._sensor_label.setStyleSheet("color: " + COLORS["red"] + ";")

        guard = status.get("guard") or {}
        state = guard.get("state", "—")
        # Guard states: ok (healthy/active), watch/degraded/fallback (warning),
        # paused (tune suspended), disabled (guard off).
        if state == "ok":
            color = COLORS["green"]
        elif state in ("watch", "degraded", "fallback"):
            color = COLORS["amber"]
        elif state == "paused":
            color = COLORS["blue"]
        else:
            color = COLORS["dim"]
        self._guard_label.setText("Guard: " + state)
        self._guard_label.setStyleSheet("color: " + color + ";")

        prof = status.get("active_profile") or {}
        self._active_profile_label.setText("Profile: " + (prof.get("name", "Safe Stock")))

        cap = status.get("power_cap_w")
        self._power_cap_label.setText("Power cap: " + (f"{cap:.0f} W" if cap else "—"))

        reading = status.get("reading") or {}
        for key, val_label in self._metric_labels.items():
            if key == "edge":
                v = reading.get("edge_c")
            elif key == "hotspot":
                v = reading.get("hotspot_c")
            elif key == "clock":
                v = reading.get("clock_mhz")
            elif key == "power":
                v = reading.get("power_w")
            elif key == "fan":
                v = reading.get("fan_pct")
            elif key == "fps":
                v = reading.get("fps")
            else:
                v = None
            if v is None:
                val_label.setText("—")
            elif key in ("edge", "hotspot"):
                val_label.setText(f"{v:.1f}")
                val_label.setStyleSheet("font-size: 20px; font-weight: 600;")
            else:
                val_label.setText(f"{v:.0f}")
                val_label.setStyleSheet("font-size: 20px; font-weight: 600;")

        self._chart.set_history(status.get("history") or [])


class HistoryChart(QWidget):
    """A lightweight painted temperature/clock history chart."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(220)
        self._history: list[dict] = []

    def set_history(self, history: list[dict]):
        # Not named update(): QWidget.update() takes no arguments, and shadowing
        # it with a required one made the first dashboard refresh raise
        # TypeError, which took the whole native window down at startup.
        self._history = history
        QWidget.update(self)

    def paintEvent(self, event):
        from PySide6.QtGui import QPainter, QPen, QColor

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        w = self.width()
        h = self.height()
        painter.fillRect(0, 0, w, h, QColor(COLORS["bg"]))

        history = self._history
        if len(history) < 2:
            painter.setPen(QColor(COLORS["dim"]))
            painter.drawText(20, 30, "Collecting samples…")
            return

        edge_vals = [r.get("edge_c") for r in history if r.get("edge_c") is not None]
        hot_vals = [r.get("hotspot_c") for r in history if r.get("hotspot_c") is not None]
        if not edge_vals and not hot_vals:
            painter.setPen(QColor(COLORS["dim"]))
            painter.drawText(20, 30, "Waiting for sensor readings…")
            return

        all_vals = edge_vals + hot_vals
        vmin = min(all_vals) - 2
        vmax = max(all_vals) + 2
        span = max(1.0, vmax - vmin)

        pad_l, pad_r, pad_t, pad_b = 48, 16, 16, 28
        plot_w = w - pad_l - pad_r
        plot_h = h - pad_t - pad_b

        def to_x(i):
            return pad_l + (i / (len(history) - 1)) * plot_w

        def to_y(v):
            return pad_t + plot_h - ((v - vmin) / span) * plot_h

        # Grid + y labels.
        painter.setPen(QColor(COLORS["line"]))
        for i in range(5):
            gy = pad_t + (i / 4) * plot_h
            painter.drawLine(pad_l, int(gy), w - pad_r, int(gy))
            val = vmax - (i / 4) * span
            painter.setPen(QColor(COLORS["dim"]))
            painter.drawText(4, int(gy) - 4, f"{val:.0f}°")
            painter.setPen(QColor(COLORS["line"]))

        def draw_series(vals, color):
            if len(vals) < 2:
                return
            pen = QPen(QColor(color), 2)
            painter.setPen(pen)
            for i, v in enumerate(vals):
                x = to_x(i)
                y = to_y(v)
                if i == 0:
                    painter.drawPoint(int(x), int(y))
                else:
                    painter.drawLine(int(to_x(i - 1)), int(to_y(vals[i - 1])), int(x), int(y))

        # Draw aligned by index over full history.
        edge_full = [r.get("edge_c") for r in history]
        hot_full = [r.get("hotspot_c") for r in history]
        draw_series(edge_full, COLORS["ember"])
        draw_series(hot_full, COLORS["amber"])

        # Legend.
        painter.setPen(QColor(COLORS["ember"]))
        painter.drawLine(pad_l, 8, pad_l + 16, 8)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(pad_l + 22, 12, "Edge")
        painter.setPen(QColor(COLORS["amber"]))
        painter.drawLine(pad_l + 80, 8, pad_l + 96, 8)
        painter.setPen(QColor(COLORS["text"]))
        painter.drawText(pad_l + 102, 12, "Hotspot")
