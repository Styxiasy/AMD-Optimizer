"""Safety view: thermal and power envelopes."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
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


class SafetyView(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        top = QHBoxLayout()
        top.setSpacing(18)

        # Thermal envelope.
        thermal, thermal_layout = _card("Thermal envelope")
        form1 = QFormLayout()
        form1.setSpacing(14)
        self._edge_target = _spin(50.0, 95.0, 0.5, " °C")
        self._edge_limit = _spin(60.0, 110.0, 0.5, " °C")
        self._hot_target = _spin(60.0, 110.0, 0.5, " °C")
        self._hot_limit = _spin(70.0, 120.0, 0.5, " °C")
        form1.addRow("Edge target", self._edge_target)
        form1.addRow("Edge hard limit", self._edge_limit)
        form1.addRow("Hotspot target", self._hot_target)
        form1.addRow("Hotspot hard limit", self._hot_limit)
        thermal_layout.addLayout(form1)
        top.addWidget(thermal, 1)

        # Power & fan.
        power, power_layout = _card("Power & fan")
        form2 = QFormLayout()
        form2.setSpacing(14)
        self._power_cap = _spin(0.0, 20.0, 0.5, " %")
        self._clock_offset = _spin(0.0, 15.0, 0.5, " %")
        self._max_fan = _spin(50.0, 100.0, 1.0, " %")
        self._min_fan = _spin(20.0, 60.0, 1.0, " %")
        form2.addRow("Power limit cap", self._power_cap)
        form2.addRow("Max clock offset", self._clock_offset)
        form2.addRow("Max fan speed", self._max_fan)
        form2.addRow("Min fan speed", self._min_fan)
        self._guard_check = QCheckBox("Thermal guard enabled")
        self._guard_check.setChecked(True)
        form2.addRow("", self._guard_check)
        power_layout.addLayout(form2)

        self._save_btn = QPushButton("Save safety envelope")
        self._save_btn.setObjectName("primary")
        self._save_btn.clicked.connect(self._save)
        power_layout.addWidget(self._save_btn)
        top.addWidget(power, 1)
        root.addLayout(top)

        # Status.
        status_card, status_layout = _card("Current status")
        self._status_label = QLabel("—")
        self._status_label.setObjectName("metricValue")
        status_layout.addWidget(self._status_label)
        self._blocked_label = QLabel("")
        self._blocked_label.setObjectName("hint")
        self._blocked_label.setWordWrap(True)
        status_layout.addWidget(self._blocked_label)
        root.addWidget(status_card)

    # ---------------------------------------------------------------- actions
    def _save(self):
        data = {
            "edge_target_c": self._edge_target.value(),
            "edge_limit_c": self._edge_limit.value(),
            "hotspot_target_c": self._hot_target.value(),
            "hotspot_limit_c": self._hot_limit.value(),
            "power_limit_cap_pct": self._power_cap.value(),
            "max_clock_offset_pct": self._clock_offset.value(),
            "max_fan_pct": self._max_fan.value(),
            "min_fan_pct": self._min_fan.value(),
            "thermal_guard": self._guard_check.isChecked(),
        }
        try:
            self.manager.update_safety(data)
        except Exception as exc:
            self._status_label.setText("Save error")
            self._status_label.setStyleSheet("color: " + COLORS["red"] + "; font-size: 20px; font-weight: 600;")
            self._blocked_label.setText(str(exc))
            return
        self.refresh(self.manager.status())

    # -------------------------------------------------------------- refresh
    def refresh(self, status: dict):
        safety = status.get("safety", {})
        if not safety:
            return
        # Only sync from backend when the values differ, to avoid clobbering
        # user edits mid-typing.
        self._sync(self._edge_target, safety.get("edge_target_c"))
        self._sync(self._edge_limit, safety.get("edge_limit_c"))
        self._sync(self._hot_target, safety.get("hotspot_target_c"))
        self._sync(self._hot_limit, safety.get("hotspot_limit_c"))
        self._sync(self._power_cap, safety.get("power_limit_cap_pct"))
        self._sync(self._clock_offset, safety.get("max_clock_offset_pct"))
        self._sync(self._max_fan, safety.get("max_fan_pct"))
        self._sync(self._min_fan, safety.get("min_fan_pct"))
        self._guard_check.setChecked(bool(safety.get("thermal_guard", True)))

        st = status.get("status") or {}
        state = st.get("state", "unknown")
        color = COLORS["green"] if state == "ok" else (COLORS["amber"] if state == "watch" else COLORS["red"])
        self._status_label.setText(state.upper())
        self._status_label.setStyleSheet("color: " + color + "; font-size: 20px; font-weight: 600;")
        blocked = status.get("tuning_blocked_reason")
        self._blocked_label.setText(blocked or "")

    def _sync(self, spin: QDoubleSpinBox, value):
        if value is None:
            return
        if abs(spin.value() - float(value)) > 0.01:
            spin.setValue(float(value))

    def on_show(self):
        pass

    def shutdown(self):
        pass


def _spin(lo: float, hi: float, step: float, suffix: str) -> QDoubleSpinBox:
    spin = QDoubleSpinBox()
    spin.setRange(lo, hi)
    spin.setSingleStep(step)
    spin.setDecimals(1)
    spin.setSuffix(suffix)
    return spin
