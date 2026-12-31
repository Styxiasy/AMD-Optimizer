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
        form.addRow("", self._builtin_load)
        setup_layout.addLayout(form)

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
        step = [8, 12, 20][self._step_combo.currentIndex()]
        try:
            self.manager.start_auto_tune(
                {"step_seconds": step, "use_builtin_load": self._builtin_load.isChecked()}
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

    def _reset(self):
        self._start_btn.setEnabled(True)
        self._cancel_btn.setEnabled(False)

    # -------------------------------------------------------------- refresh
    def refresh(self, status: dict):
        tuner = status.get("tuner") or {}
        active = tuner.get("active", False)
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
        pass

    def shutdown(self):
        pass
