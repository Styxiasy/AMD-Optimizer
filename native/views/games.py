"""Games view: manage games, scan Steam, and launch with presets."""
from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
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


class GamesView(QWidget):
    def __init__(self, manager, parent=None):
        super().__init__(parent)
        self.manager = manager
        self._game_ids: dict[str, dict] = {}
        self._last_game_sig = None
        self._build()

    def _build(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(18)

        top = QHBoxLayout()
        top.setSpacing(18)

        # List.
        list_card, list_layout = _card("Games")
        self._list = QListWidget()
        self._list.currentItemChanged.connect(self._on_select)
        list_layout.addWidget(self._list)

        btn_row = QHBoxLayout()
        self._scan_btn = QPushButton("Scan Steam")
        self._scan_btn.clicked.connect(self._scan)
        btn_row.addWidget(self._scan_btn)
        self._add_btn = QPushButton("Add game")
        self._add_btn.clicked.connect(self._add)
        btn_row.addWidget(self._add_btn)
        self._edit_btn = QPushButton("Edit")
        self._edit_btn.clicked.connect(self._edit)
        self._edit_btn.setEnabled(False)
        btn_row.addWidget(self._edit_btn)
        self._del_btn = QPushButton("Remove")
        self._del_btn.setObjectName("danger")
        self._del_btn.clicked.connect(self._delete)
        self._del_btn.setEnabled(False)
        btn_row.addWidget(self._del_btn)
        list_layout.addLayout(btn_row)
        top.addWidget(list_card, 2)

        # Details.
        detail_card, detail_layout = _card("Details")
        self._name_label = QLabel("—")
        self._name_label.setStyleSheet("font-size: 18px; font-weight: 700;")
        detail_layout.addWidget(self._name_label)
        self._path_label = QLabel("—")
        self._path_label.setObjectName("dim")
        self._path_label.setWordWrap(True)
        detail_layout.addWidget(self._path_label)

        detail_layout.addWidget(_label("Graphics preset"))
        self._preset_combo = QComboBox()
        detail_layout.addWidget(self._preset_combo)
        self._preset_summary = QLabel("—")
        self._preset_summary.setObjectName("muted")
        self._preset_summary.setWordWrap(True)
        detail_layout.addWidget(self._preset_summary)

        detail_layout.addWidget(_label("Profile"))
        self._profile_combo = QComboBox()
        detail_layout.addWidget(self._profile_combo)

        self._launch_btn = QPushButton("Launch game")
        self._launch_btn.setObjectName("primary")
        self._launch_btn.clicked.connect(self._launch)
        self._launch_btn.setEnabled(False)
        detail_layout.addWidget(self._launch_btn)
        self._save_btn = QPushButton("Save changes")
        self._save_btn.clicked.connect(self._save)
        self._save_btn.setEnabled(False)
        detail_layout.addWidget(self._save_btn)
        top.addWidget(detail_card, 1)
        root.addLayout(top)

    # ---------------------------------------------------------------- actions
    def _scan(self):
        try:
            result = self.manager.scan_steam_games()
            self._status = result.get("message", "Scan complete.")
        except Exception as exc:
            self._status = "Scan error: " + str(exc)

    def _add(self):
        dialog = GameDialog(self.manager, self)
        if dialog.exec():
            self.refresh(self.manager.status())

    def _edit(self):
        game = self._selected_game()
        if not game:
            return
        dialog = GameDialog(self.manager, self, game=game)
        if dialog.exec():
            self.refresh(self.manager.status())

    def _delete(self):
        game = self._selected_game()
        if not game:
            return
        try:
            self.manager.delete_game(game["id"])
            self.refresh(self.manager.status())
        except Exception as exc:
            self._status = "Delete error: " + str(exc)

    def _launch(self):
        game = self._selected_game()
        if not game:
            return
        try:
            self.manager.launch_game(game["id"])
            self._status = f"Launching {game.get('name')}…"
        except Exception as exc:
            self._status = "Launch error: " + str(exc)

    def _save(self):
        game = self._selected_game()
        if not game:
            return
        preset = self._preset_combo.currentData()
        profile_id = self._profile_combo.currentData() or "stock"
        try:
            self.manager.update_game(
                game["id"],
                {
                    "graphics_preset": preset,
                    "profile_id": profile_id,
                },
            )
            self._save_btn.setEnabled(False)
        except Exception as exc:
            self._status = "Save error: " + str(exc)

    def _on_select(self, current, previous):
        game = self._selected_game()
        self._edit_btn.setEnabled(bool(game))
        self._del_btn.setEnabled(bool(game))
        self._launch_btn.setEnabled(bool(game))
        self._save_btn.setEnabled(False)
        if not game:
            self._name_label.setText("—")
            self._path_label.setText("—")
            return
        self._name_label.setText(game.get("name", "—"))
        self._path_label.setText(game.get("path", "—"))
        presets = self.manager.status().get("game_presets", [])
        self._preset_combo.clear()
        for p in presets:
            self._preset_combo.addItem(p.get("name", p.get("id")), p.get("id"))
        idx = self._preset_combo.findData(game.get("graphics_preset"))
        if idx >= 0:
            self._preset_combo.setCurrentIndex(idx)
        self._update_preset_summary()
        profiles = self.manager.status().get("profiles", [])
        self._profile_combo.clear()
        self._profile_combo.addItem("Safe Stock", "stock")
        for pr in profiles:
            self._profile_combo.addItem(pr.get("name", pr.get("id")), pr.get("id"))
        pidx = self._profile_combo.findData(game.get("profile_id"))
        if pidx >= 0:
            self._profile_combo.setCurrentIndex(pidx)

    def _update_preset_summary(self):
        pid = self._preset_combo.currentData()
        presets = self.manager.status().get("game_presets", [])
        for p in presets:
            if p.get("id") == pid:
                self._preset_summary.setText(p.get("summary", ""))
                return

    def _selected_game(self) -> dict | None:
        item = self._list.currentItem()
        if not item:
            return None
        return self._game_ids.get(item.data(0))

    # -------------------------------------------------------------- refresh
    def refresh(self, status: dict):
        # Preserve the current selection across polls by only rebuilding the
        # list when the game set actually changes.
        games = status.get("games", [])
        sig = tuple((g.get("id"), g.get("name"), g.get("active")) for g in games)
        if sig != self._last_game_sig:
            self._last_game_sig = sig
            current_id = None
            if self._list.currentItem():
                current_id = self._game_ids.get(self._list.currentItem().data(0), {}).get("id")
            self._list.clear()
            self._game_ids = {}
            for g in games:
                item = QListWidgetItem(g.get("name", "—"))
                if g.get("active"):
                    item.setText(g.get("name", "—") + "  ●")
                self._list.addItem(item)
                self._game_ids[g.get("id")] = g
            if current_id:
                idx = next((i for i, g in enumerate(games) if g.get("id") == current_id), 0)
                self._list.setCurrentRow(idx)
            elif self._list.count():
                self._list.setCurrentRow(0)
            self._on_select(self._list.currentItem(), None)

        presets = status.get("game_presets", [])
        if self._preset_combo.count() != len(presets):
            self._preset_combo.clear()
            for p in presets:
                self._preset_combo.addItem(p.get("name", p.get("id")), p.get("id"))
        self._update_preset_summary()


class GameDialog(QDialog):
    def __init__(self, manager, parent=None, game=None):
        super().__init__(parent)
        self.manager = manager
        self.game = game
        self.setWindowTitle("Add game" if not game else "Edit game")
        self.setMinimumWidth(440)
        form = QFormLayout(self)
        form.setSpacing(12)
        self._name = QLineEdit(game.get("name", "") if game else "")
        self._path = QLineEdit(game.get("path", "") if game else "")
        self._args = QLineEdit(game.get("args", "") if game else "")
        form.addRow("Name", self._name)
        form.addRow("Executable path", self._path)
        form.addRow("Arguments", self._args)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        form.addRow(buttons)

    def accept(self):
        data = {
            "name": self._name.text().strip(),
            "path": self._path.text().strip(),
            "args": self._args.text().strip(),
        }
        if not data["name"] or not data["path"]:
            return
        if self.game:
            self.manager.update_game(self.game["id"], data)
        else:
            self.manager.add_game(data)
        super().accept()
