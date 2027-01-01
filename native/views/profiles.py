"""Profiles view: saved and active tuning profiles."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

# Fan curve choices offered when a profile is created. The value is the
# fan_preset the backend resolves into a real curve.
FAN_PRESET_CHOICES = (
    ("Stock fan control", "stock"),
    ("Quiet (fan stops until about 55 °C)", "quiet"),
    ("Balanced", "balanced"),
    ("Aggressive (thermal guard curve)", "aggressive"),
)
DEFAULT_FAN_PRESET_INDEX = 2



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


class ProfilesView(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._profile_ids: dict[str, dict] = {}
        self._last_profile_sig = None
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        top = QHBoxLayout()
        top.setSpacing(18)

        list_card, list_layout = _card("Profiles")
        self._list = QListWidget()
        self._list.currentItemChanged.connect(self._on_select)
        list_layout.addWidget(self._list)

        btn_row = QHBoxLayout()
        self._new_btn = QPushButton("New profile")
        self._new_btn.clicked.connect(self._new)
        btn_row.addWidget(self._new_btn)
        self._apply_btn = QPushButton("Apply")
        self._apply_btn.setObjectName("primary")
        self._apply_btn.clicked.connect(self._apply)
        self._apply_btn.setEnabled(False)
        btn_row.addWidget(self._apply_btn)
        self._del_btn = QPushButton("Delete")
        self._del_btn.setObjectName("danger")
        self._del_btn.clicked.connect(self._delete)
        self._del_btn.setEnabled(False)
        btn_row.addWidget(self._del_btn)
        list_layout.addLayout(btn_row)
        top.addWidget(list_card, 2)

        detail_card, detail_layout = _card("Profile")
        self._name_label = QLabel("—")
        self._name_label.setStyleSheet("font-size: 18px; font-weight: 700;")
        detail_layout.addWidget(self._name_label)
        self._detail_label = QLabel("—")
        self._detail_label.setObjectName("muted")
        self._detail_label.setWordWrap(True)
        detail_layout.addWidget(self._detail_label)
        self._active_label = QLabel("—")
        self._active_label.setObjectName("dim")
        detail_layout.addWidget(self._active_label)
        top.addWidget(detail_card, 1)
        root.addLayout(top)

    # ---------------------------------------------------------------- actions
    def _new(self):
        dialog = ProfileDialog(self.manager, self)
        if dialog.exec():
            self.refresh(self.manager.status())

    def _apply(self):
        profile = self._selected_profile()
        if not profile:
            return
        try:
            self.manager.apply_profile(profile["id"])
        except Exception as exc:
            self._detail_label.setText("Apply error: " + str(exc))
            return
        self.refresh(self.manager.status())

    def _delete(self):
        profile = self._selected_profile()
        if not profile:
            return
        try:
            self.manager.delete_profile(profile["id"])
            self.refresh(self.manager.status())
        except Exception as exc:
            self._detail_label.setText("Delete error: " + str(exc))

    def _on_select(self, current, previous):
        profile = self._selected_profile()
        self._apply_btn.setEnabled(bool(profile))
        self._del_btn.setEnabled(bool(profile) and profile.get("id") != "stock")
        if not profile:
            self._name_label.setText("—")
            self._detail_label.setText("—")
            self._active_label.setText("—")
            return
        self._name_label.setText(profile.get("name", "—"))
        parts = []
        if profile.get("clock_offset_mhz") is not None:
            parts.append(f"Clock: +{profile.get('clock_offset_mhz')} MHz")
        if profile.get("power_limit_pct") is not None:
            parts.append(f"Power cap: {profile.get('power_limit_pct')}%")
        if profile.get("fan_preset"):
            parts.append(f"Fan: {profile.get('fan_preset')}")
        self._detail_label.setText("\n".join(parts) if parts else "—")
        self._active_label.setText("Active" if profile.get("active") else "Not active")

    def _selected_profile(self) -> dict | None:
        item = self._list.currentItem()
        if not item:
            return None
        return self._profile_ids.get(item.data(0))

    # -------------------------------------------------------------- refresh
    def refresh(self, status: dict):
        profiles = status.get("profiles", [])
        sig = tuple((p.get("id"), p.get("name")) for p in profiles)
        if sig != self._last_profile_sig:
            self._last_profile_sig = sig
            current_id = None
            if self._list.currentItem():
                current_id = self._profile_ids.get(self._list.currentItem().data(0), {}).get("id")
            self._list.clear()
            self._profile_ids = {}
            for p in profiles:
                label = p.get("name", p.get("id", "—"))
                if p.get("id") == status.get("active_profile_id"):
                    label += "  ●"
                item = QListWidgetItem(label)
                self._list.addItem(item)
                self._profile_ids[p.get("id")] = p
            if current_id:
                idx = next((i for i, p in enumerate(profiles) if p.get("id") == current_id), 0)
                self._list.setCurrentRow(idx)
            elif self._list.count():
                self._list.setCurrentRow(0)
            self._on_select(self._list.currentItem(), None)


class ProfileDialog(QDialog):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self.setWindowTitle("New profile")
        self.setMinimumWidth(440)
        form = QFormLayout(self)
        form.setSpacing(12)
        self._name = QLineEdit()
        self._clock = QDoubleSpinBox()
        self._clock.setRange(-500.0, 500.0)
        self._clock.setSingleStep(25.0)
        self._clock.setSuffix(" MHz")
        self._power = QDoubleSpinBox()
        self._power.setRange(0.0, 20.0)
        self._power.setSuffix(" %")
        self._fan = QComboBox()
        for label, preset in FAN_PRESET_CHOICES:
            self._fan.addItem(label, preset)
        self._fan.setCurrentIndex(DEFAULT_FAN_PRESET_INDEX)
        self._fan.setToolTip(
            "Quiet keeps the fan off until the card is warm. Balanced is the default. "
            "Aggressive is the thermal guard's curve: it never stops the fan."
        )
        form.addRow("Profile name", self._name)
        form.addRow("Clock offset", self._clock)
        form.addRow("Power cap", self._power)
        form.addRow("Fan curve", self._fan)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self):
        name = self._name.text().strip()
        if not name:
            return
        self.manager.create_profile(
            {
                "name": name,
                "clock_offset_mhz": self._clock.value(),
                "power_limit_pct": self._power.value(),
                "fan_preset": self._fan.currentData(),
            }
        )
        super().accept()
