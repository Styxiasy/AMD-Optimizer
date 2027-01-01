"""Benchmark view: GPU stress test with the OpenGL widget and results."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..gl_quality import (
    DEFAULT_QUALITY_INDEX,
    QUALITY_LEVELS,
    quality_name,
    quality_target_ms,
)
from ..gl_widget import BenchmarkGLWidget
from ..theme import COLORS


class BenchmarkView(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._session_id: str | None = None
        self._elapsed = 0.0
        self._last_fps = 0.0
        self._renderer_ok = False
        self._renderer_text = "OpenGL is starting…"
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        top = QHBoxLayout()
        top.setSpacing(18)

        # Stage: the GL widget fills the card, at its own size.
        stage, stage_layout = _card("GPU stress test")
        self._renderer_label = QLabel("Renderer: OpenGL is starting…")
        self._renderer_label.setObjectName("dim")
        self._renderer_label.setWordWrap(True)
        self._renderer_label.setStyleSheet("font-size: 11px;")
        stage_layout.addWidget(self._renderer_label)

        self.gl = BenchmarkGLWidget()
        stage_layout.addWidget(self.gl, 1)

        self._status_label = QLabel("Idle")
        self._status_label.setObjectName("dim")
        self._status_label.setWordWrap(True)
        self._status_label.setStyleSheet("font-size: 12px;")
        stage_layout.addWidget(self._status_label)

        self._fs_hint = QLabel("Fullscreen benchmark · press Esc to leave")
        self._fs_hint.setObjectName("hint")
        self._fs_hint.setVisible(False)
        stage_layout.addWidget(self._fs_hint)

        # Controls.
        controls = QFrame()
        controls.setObjectName("cardAlt")
        self._controls = controls
        ctrl_layout = QVBoxLayout(controls)
        ctrl_layout.setContentsMargins(18, 14, 18, 14)
        ctrl_layout.setSpacing(12)
        ctrl_layout.addWidget(_label("Session"))
        self._session_label = QLabel("Not started")
        self._session_label.setObjectName("dim")
        ctrl_layout.addWidget(self._session_label)

        ctrl_layout.addWidget(_label("Duration"))
        self._duration_combo = QComboBox()
        self._duration_combo.addItems(["15 s", "30 s", "60 s"])
        ctrl_layout.addWidget(self._duration_combo)

        ctrl_layout.addWidget(_label("Quality (load per frame)"))
        self._quality_combo = QComboBox()
        for name, target_ms in QUALITY_LEVELS:
            self._quality_combo.addItem(f"{name} · {target_ms:g} ms/frame")
        self._quality_combo.setCurrentIndex(DEFAULT_QUALITY_INDEX)
        self._quality_combo.setToolTip(
            "How much work each frame carries. The run calibrates the per-pixel "
            "work until a frame takes about this long, so a higher level keeps "
            "the card busier. Pick a lower level if the window stutters while "
            "it runs."
        )
        ctrl_layout.addWidget(self._quality_combo)

        self._fullscreen_box = QCheckBox("Fullscreen (Esc to exit)")
        self._fullscreen_box.setToolTip(
            "Render the stress test over the whole screen instead of inside the window. "
            "More pixels means more work for the card, and the screen's native "
            "resolution is what a game actually runs at."
        )
        ctrl_layout.addWidget(self._fullscreen_box)

        self._start_btn = QPushButton("Start benchmark")
        self._start_btn.setObjectName("primary")
        self._start_btn.clicked.connect(self._start)
        ctrl_layout.addWidget(self._start_btn)

        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.setObjectName("danger")
        self._cancel_btn.clicked.connect(self._cancel)
        self._cancel_btn.setEnabled(False)
        ctrl_layout.addWidget(self._cancel_btn)

        top.addWidget(stage, 3)
        top.addWidget(controls, 2)
        root.addLayout(top)

        # Live readings: FPS and the card's own sensors in one place, so a run
        # can be read at a glance instead of from several views.
        live, live_layout = _card("Live readings")
        self._live_card = live
        self._fps_label = _value(COLORS["teal"], 26)
        self._edge_label = _value(COLORS["amber"])
        self._hotspot_label = _value(COLORS["ember"])
        self._clock_label = _value(COLORS["teal"])
        self._fan_label = _value(COLORS["text"])
        self._power_label = _value(COLORS["text"])
        self._elapsed_label = _value(COLORS["muted"], 17)
        grid = QGridLayout()
        grid.setHorizontalSpacing(22)
        grid.setVerticalSpacing(10)
        cells = [
            ("FPS", self._fps_label),
            ("Edge °C", self._edge_label),
            ("Hotspot °C", self._hotspot_label),
            ("Core clock", self._clock_label),
            ("Fan", self._fan_label),
            ("Power", self._power_label),
            ("Elapsed", self._elapsed_label),
        ]
        for index, (title, widget) in enumerate(cells):
            row, column = divmod(index, 4)
            cell = QVBoxLayout()
            cell.setSpacing(2)
            cell.addWidget(_label(title))
            cell.addWidget(widget)
            grid.addLayout(cell, row, column)
        live_layout.addLayout(grid)
        root.addWidget(live)

        # Latest result.
        latest, latest_layout = _card("Latest result")
        self._result_card = latest
        self._result_label = QLabel("No benchmark run yet.")
        self._result_label.setObjectName("muted")
        self._result_label.setWordWrap(True)
        latest_layout.addWidget(self._result_label)
        root.addWidget(latest)

        # History.
        hist, hist_layout = _card("History")
        self._history_card = hist
        self._history_label = QLabel("No runs recorded.")
        self._history_label.setObjectName("muted")
        self._history_label.setWordWrap(True)
        hist_layout.addWidget(self._history_label)
        root.addWidget(hist)

        # Wire GL widget signals.
        self.gl.fps_sample.connect(self._on_fps)
        self.gl.finished.connect(self._on_finished)
        self.gl.renderer_ready.connect(self._on_renderer_ready)
        self.gl.renderer_failed.connect(self._on_renderer_failed)

    # ---------------------------------------------------------------- actions
    def _start(self):
        if not self._renderer_ok:
            self._result_label.setText(
                self._renderer_text
                or "The OpenGL renderer is not ready, so no benchmark can run."
            )
            return
        duration = [15, 30, 60][self._duration_combo.currentIndex()]
        try:
            start = self.manager.start_benchmark({"duration_s": duration})
            self._session_id = start["session_id"]
        except Exception as exc:
            self._result_label.setText("Could not start: " + str(exc))
            return
        self._start_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._quality_combo.setEnabled(False)
        self._duration_combo.setEnabled(False)
        self._session_label.setText(self._session_id[:12])
        self._fps_label.setText("—")
        self._elapsed_label.setText("0.0 s")
        if self._fullscreen_box.isChecked():
            self.apply_fullscreen_layout(True)
            win = self.window()
            if hasattr(win, "set_benchmark_fullscreen"):
                win.set_benchmark_fullscreen(True)
        target_ms = quality_target_ms(self._quality_combo.currentIndex())
        if not self.gl.start(float(duration), target_ms):
            # Nothing was rendered, so do not leave a phantom session behind.
            try:
                self.manager.cancel_benchmark(self._session_id)
            except Exception:
                pass
            self._session_id = None
            self._leave_fullscreen()
            self._reset_controls()
            self._result_label.setText(
                self._renderer_text or "The OpenGL renderer could not start the benchmark."
            )
            return
        self._status_label.setText("Calibrating the GPU load…")

    def _cancel(self):
        if self._session_id:
            try:
                self.manager.cancel_benchmark(self._session_id)
            except Exception:
                pass
        self._session_id = None
        self.gl.stop()
        self._leave_fullscreen()
        self._reset_controls()
        self._status_label.setText("Cancelled.")

    def _on_fps(self, fps: float, elapsed: float):
        self._last_fps = fps
        self._fps_label.setText(f"{fps:.1f}")
        self._elapsed = elapsed
        self._elapsed_label.setText(f"{elapsed:.1f} s")
        facts = self.gl.run_facts()
        self._status_label.setText(
            f"{fps:.1f} FPS · {facts['resolution']} · "
            f"{facts['samples_per_pixel']} samples/pixel · {facts['frames']} frames counted"
        )
        if self._session_id:
            try:
                self.manager.record_feed(self._session_id, fps)
            except Exception:
                pass

    def _on_finished(self, samples: list):
        facts = self.gl.run_facts()
        if self._session_id:
            payload = {
                "session_id": self._session_id,
                "samples": samples,
                "resolution": facts.get("resolution"),
                "samples_per_pixel": facts.get("samples_per_pixel"),
                "frames": facts.get("frames"),
                "renderer": facts.get("renderer"),
                "quality": quality_name(self._quality_combo.currentIndex()),
            }
            try:
                result = self.manager.finish_benchmark(payload)
                self._result_label.setText(_format_result(result))
                self._status_label.setText("Benchmark complete.")
            except Exception as exc:
                self._result_label.setText("Finish error: " + str(exc))
        self._session_id = None
        self._leave_fullscreen()
        self._reset_controls()

    def _on_renderer_ready(self, renderer: str, vendor: str, gl_version: str, glsl: str):
        self._renderer_ok = True
        self._renderer_text = self.gl.describe_renderer()
        self._renderer_label.setText("Renderer: " + self._renderer_text)
        self._start_btn.setEnabled(True)
        if "vsync ON" in self._renderer_text:
            self._status_label.setText(
                "Warning: the driver kept vsync on, so FPS may be capped at the "
                "monitor's refresh rate."
            )

    def _on_renderer_failed(self, message: str):
        self._renderer_ok = False
        self._renderer_text = message
        self._renderer_label.setText("Renderer: " + (self.gl.renderer_name or "unavailable"))
        self._renderer_label.setStyleSheet("font-size: 11px; color: " + COLORS["amber"] + ";")
        self._start_btn.setEnabled(False)
        self._status_label.setText("GPU stress test unavailable.")
        self._result_label.setText(message)

    def _reset_controls(self):
        self._start_btn.setEnabled(self._renderer_ok)
        self._cancel_btn.setEnabled(False)
        self._quality_combo.setEnabled(True)
        self._duration_combo.setEnabled(True)
        self._session_label.setText("Not started")

    def _leave_fullscreen(self):
        if self._fullscreen_box.isChecked():
            self._fullscreen_box.setChecked(False)
        self.apply_fullscreen_layout(False)
        win = self.window()
        if hasattr(win, "set_benchmark_fullscreen"):
            win.set_benchmark_fullscreen(False)

    # ------------------------------------------------------------- fullscreen
    def apply_fullscreen_layout(self, on: bool):
        """Show only the render area in fullscreen; the window owns the rest."""
        self._controls.setVisible(not on)
        self._live_card.setVisible(not on)
        self._result_card.setVisible(not on)
        self._history_card.setVisible(not on)
        self._fs_hint.setVisible(bool(on))
        if self._fullscreen_box.isChecked() != bool(on):
            self._fullscreen_box.blockSignals(True)
            self._fullscreen_box.setChecked(bool(on))
            self._fullscreen_box.blockSignals(False)

    # -------------------------------------------------------------- refresh
    def refresh(self, status: dict):
        bench = status.get("benchmark")
        if bench and bench.get("active"):
            self._elapsed = bench.get("elapsed_s", 0.0)
            self._elapsed_label.setText(f"{self._elapsed:.1f} s")
            live = bench.get("live_fps")
            if live:
                self._fps_label.setText(f"{float(live):.1f}")
        self._refresh_readings(status.get("reading") or {})
        # History list.
        benches = status.get("benchmarks") or []
        if benches:
            lines = []
            for b in benches[-5:]:
                line = (
                    f"• {b.get('profile_name', '—')} — {b.get('avg_fps')} avg FPS, "
                    f"1% low {b.get('low_1_fps')} | {b.get('avg_edge_c')}°C edge"
                )
                if b.get("resolution"):
                    line += f" | {b['resolution']}"
                if b.get("samples_per_pixel"):
                    line += f" @ {b['samples_per_pixel']} spp"
                lines.append(line)
            self._history_label.setText("\n".join(lines))
        else:
            self._history_label.setText("No runs recorded.")

    def _refresh_readings(self, reading: dict):
        """One glance: the card's temperature, clock, fan and power right now."""
        self._edge_label.setText(_reading(reading.get("edge_c"), " °C"))
        self._hotspot_label.setText(_reading(reading.get("hotspot_c"), " °C"))
        self._clock_label.setText(_reading(reading.get("clock_mhz"), " MHz", 0))
        self._fan_label.setText(_reading(reading.get("fan_pct"), " %", 0))
        self._power_label.setText(_reading(reading.get("power_w"), " W", 0))

    def on_show(self):
        if self.gl.renderer_name or self.gl.failure:
            self._renderer_label.setText(
                "Renderer: " + (self.gl.describe_renderer() or self.gl.failure)
            )

    def shutdown(self):
        self.gl.stop()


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


def _label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("dim")
    lbl.setStyleSheet("font-size: 11px;")
    return lbl


def _reading(value, suffix: str = "", decimals: int = 1) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{decimals}f}{suffix}"
    except (TypeError, ValueError):
        return "—"


def _value(color: str, size: int = 20) -> QLabel:
    lbl = QLabel("—")
    lbl.setStyleSheet(f"font-size: {size}px; font-weight: 600; color: {color};")
    return lbl


def _format_result(result: dict) -> str:
    if not result:
        return "No result."
    parts = [
        f"Profile: {result.get('profile_name', '—')}",
        f"Avg FPS: {result.get('avg_fps')}",
        f"1% low: {result.get('low_1_fps')}",
        f"Peak edge: {result.get('peak_edge_c')}°C",
        f"Avg power: {result.get('avg_power_w')} W",
        f"Avg clock: {result.get('avg_clock_mhz')} MHz",
        f"Duration: {result.get('duration_s')} s",
    ]
    if result.get("resolution"):
        parts.append(f"Resolution: {result['resolution']}")
    if result.get("samples_per_pixel"):
        parts.append(f"Work: {result['samples_per_pixel']} samples/pixel")
    if result.get("frames"):
        parts.append(f"Frames counted: {result['frames']}")
    if result.get("renderer"):
        parts.append(f"Renderer: {result['renderer']}")
    if result.get("fps_source"):
        parts.append(f"FPS source: {result['fps_source']}")
    return "\n".join(parts)
