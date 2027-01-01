"""Tune view: safe auto-tune setup, progress, and results."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..gpu_load import GpuLoadEngine, probe_renderer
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


def _label(text: str) -> QLabel:
    lbl = QLabel(text)
    lbl.setObjectName("dim")
    lbl.setStyleSheet("font-size: 11px;")
    return lbl


class TuneView(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._logged_events = 0
        self._load = GpuLoadEngine(parent=self)
        self._load.sample.connect(self._on_load_fps)
        self._load.failed.connect(self._on_load_failed)
        self._feed_id: str | None = None
        self._load_failed_for: str | None = None
        self._load_fps = 0.0
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        top = QHBoxLayout()
        top.setSpacing(18)

        # Setup.
        setup, setup_layout = _card("Auto-tune setup")
        form = QFormLayout()
        form.setSpacing(14)
        self._step_combo = QComboBox()
        self._step_combo.addItems(["8 s", "12 s", "20 s"])
        form.addRow("Step duration", self._step_combo)
        self._builtin_load = QCheckBox("Use built-in GPU load")
        self._builtin_load.setChecked(True)
        self._builtin_load.setToolTip(
            "Render the stress scene in this app (native OpenGL) and tune against its "
            "measured FPS. Turn it off to tune against a game you launched separately; "
            "FPS then comes from AMD ADLX."
        )
        form.addRow("", self._builtin_load)
        setup_layout.addLayout(form)

        self._renderer_label = QLabel("Load renderer: checking…")
        self._renderer_label.setObjectName("dim")
        self._renderer_label.setWordWrap(True)
        self._renderer_label.setStyleSheet("font-size: 11px;")
        setup_layout.addWidget(self._renderer_label)

        self._start_btn = QPushButton("Start auto-tune")
        self._start_btn.setObjectName("primary")
        self._start_btn.clicked.connect(self._start)
        setup_layout.addWidget(self._start_btn)
        self._cancel_btn = QPushButton("Cancel")
        self._cancel_btn.setObjectName("danger")
        self._cancel_btn.clicked.connect(self._cancel)
        self._cancel_btn.setEnabled(False)
        setup_layout.addWidget(self._cancel_btn)
        top.addWidget(setup, 2)

        # Progress.
        progress, progress_layout = _card("Progress")
        self._state_label = QLabel("Idle")
        self._state_label.setObjectName("metricValue")
        progress_layout.addWidget(self._state_label)
        self._progress_label = QLabel("—")
        self._progress_label.setObjectName("muted")
        progress_layout.addWidget(self._progress_label)
        self._elapsed_label = QLabel("—")
        self._elapsed_label.setObjectName("dim")
        progress_layout.addWidget(self._elapsed_label)
        self._load_label = QLabel("GPU load: idle")
        self._load_label.setObjectName("dim")
        self._load_label.setWordWrap(True)
        self._load_label.setStyleSheet("font-size: 11px;")
        progress_layout.addWidget(self._load_label)
        top.addWidget(progress, 1)

        root.addLayout(top)

        # Log + result.
        bottom = QHBoxLayout()
        bottom.setSpacing(18)
        log_card, log_layout = _card("Log")
        self._log = QPlainTextEdit()
        self._log.setReadOnly(True)
        self._log.setMaximumBlockCount(200)
        log_layout.addWidget(self._log)
        bottom.addWidget(log_card, 2)

        res_card, res_layout = _card("Result")
        self._result_label = QLabel("No auto-tune run yet.")
        self._result_label.setObjectName("muted")
        self._result_label.setWordWrap(True)
        res_layout.addWidget(self._result_label)
        bottom.addWidget(res_card, 1)
        root.addLayout(bottom)

    # ---------------------------------------------------------------- actions
    def _start(self):
        use_load = self._builtin_load.isChecked()
        if use_load:
            # Never start a run whose load cannot touch the card: the tuner
            # would then be measuring an idle GPU and could save a profile on
            # noise. Say why, and let him tune against a game instead.
            probe = probe_renderer()
            if probe.get("error") or probe.get("software"):
                message = probe.get("error") or _software_load_message(probe)
                self._renderer_label.setText("Load renderer: unusable for a stress test")
                self._log.appendPlainText("Built-in GPU load unavailable: " + message)
                self._result_label.setText(message)
                return
        step = [8, 12, 20][self._step_combo.currentIndex()]
        try:
            self.manager.start_auto_tune(
                {"step_seconds": step, "use_builtin_load": use_load}
            )
        except Exception as exc:
            self._log.appendPlainText("Start error: " + str(exc))
            return
        self._start_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._log.appendPlainText("Auto-tune started.")

    def _cancel(self):
        try:
            self.manager.cancel_auto_tune()
            self._log.appendPlainText("Auto-tune cancelled.")
        except Exception as exc:
            self._log.appendPlainText("Cancel error: " + str(exc))
        self._reset()

    # ------------------------------------------------------------- GPU load
    def _on_load_fps(self, fps: float):
        self._load_fps = fps
        if self._feed_id:
            try:
                self.manager.record_feed(self._feed_id, fps)
            except Exception:
                pass
        facts = self._load.facts()
        self._load_label.setText(
            f"GPU load: {fps:.1f} FPS · {facts['resolution']} · "
            f"{facts['samples_per_pixel']} samples/pixel · {facts['renderer'] or 'unknown'}"
        )

    def _on_load_failed(self, message: str):
        self._feed_id = None
        self._load_label.setText("GPU load: stopped")
        self._log.appendPlainText("GPU load failed: " + message)

    def _sync_load(self, tuner: dict):
        """Start or stop the native GPU load to match the tuner's feed."""
        feed_id = tuner.get("feed_id") if tuner.get("active") else None
        wants_load = bool(feed_id) and tuner.get("use_builtin_load", True)
        if not wants_load:
            if self._load.running:
                self._load.stop()
                self._log.appendPlainText("GPU load stopped.")
            self._feed_id = None
            self._load_failed_for = None
            if not tuner.get("active"):
                self._load_label.setText("GPU load: idle")
            return
        if self._feed_id == feed_id and self._load.running:
            return
        if self._load_failed_for == feed_id:
            return  # already reported this failure; do not retry every poll
        if self._load.start():
            self._feed_id = feed_id
            self._load_failed_for = None
            self._log.appendPlainText("GPU load started (native OpenGL).")
            self._load_label.setText("GPU load: calibrating…")
        else:
            self._feed_id = None
            self._load_failed_for = feed_id
            self._on_load_failed(self._load.failure or "unknown error")

    def _reset(self):
        self._start_btn.setEnabled(True)
        self._cancel_btn.setEnabled(False)

    # -------------------------------------------------------------- refresh
    def refresh(self, status: dict):
        tuner = status.get("tuner") or {}
        active = tuner.get("active", False)
        self._sync_load(tuner)
        if active:
            self._state_label.setText("Running")
            self._state_label.setStyleSheet("color: " + COLORS["teal"] + "; font-size: 20px; font-weight: 600;")
            self._cancel_btn.setEnabled(True)
            self._start_btn.setEnabled(False)
        else:
            self._state_label.setText("Idle")
            self._state_label.setStyleSheet("color: " + COLORS["dim"] + "; font-size: 20px; font-weight: 600;")
            self._cancel_btn.setEnabled(False)
            self._start_btn.setEnabled(True)

        step = tuner.get("step_seconds")
        if step:
            self._progress_label.setText(f"Current step: {step:g} s")
        trial = tuner.get("trial_index")
        if trial is not None:
            self._progress_label.setText(f"Trial {trial} · step {step:g} s" if step else f"Trial {trial}")

        elapsed = tuner.get("elapsed_s")
        if elapsed is not None:
            self._elapsed_label.setText(f"Elapsed: {elapsed:.1f} s")

        # Log only new events (avoid re-adding the same tail every poll).
        events = status.get("events", [])
        if len(events) > self._logged_events:
            for ev in events[self._logged_events:]:
                self._log.appendPlainText(f"[{ev.get('ts', 0):.0f}] {ev.get('message', '')}")
        self._logged_events = len(events)

        # Result.
        auto = status.get("auto_result")
        if auto:
            parts = []
            if auto.get("status"):
                parts.append("Status: " + str(auto.get("status")))
            # avg FPS lives on the best trial (or the profile stats).
            avg_fps = None
            best = auto.get("best") or {}
            if best.get("avg_fps") is not None:
                avg_fps = best.get("avg_fps")
            elif auto.get("profile") and auto["profile"].get("stats"):
                avg_fps = auto["profile"]["stats"].get("avg_fps")
            if avg_fps is not None:
                parts.append(f"Avg FPS: {avg_fps}")
            # Profile name lives on the profile dict.
            profile = auto.get("profile") or {}
            if profile.get("name"):
                parts.append("Profile: " + str(profile.get("name")))
            if auto.get("message"):
                parts.append(str(auto.get("message")))
            self._result_label.setText("\n".join(parts) if parts else str(auto))

    def on_show(self):
        probe = probe_renderer()
        if probe.get("error"):
            self._renderer_label.setText("Load renderer: unavailable — " + probe["error"])
        elif probe.get("software"):
            self._renderer_label.setText(
                "Load renderer: " + (probe.get("renderer") or "software") + " (software — cannot load the GPU)"
            )
        else:
            self._renderer_label.setText(
                "Load renderer: "
                + (probe.get("renderer") or "unknown")
                + (f" ({probe['vendor']})" if probe.get("vendor") else "")
                + (f" · GL {probe['gl_version']}" if probe.get("gl_version") else "")
            )

    def shutdown(self):
        self._load.shutdown()


def _software_load_message(probe: dict) -> str:
    from ..gl_quality import software_renderer_message

    return software_renderer_message(probe.get("renderer"), probe.get("vendor"))
