"""QSS theme for the native PulseTune UI.

Mirrors the dark dashboard palette from ``web/styles.css`` so the native
app keeps the same visual identity.
"""

THEME = """
* {
  font-family: "Segoe UI Variable Text", "Segoe UI", "Inter", system-ui, sans-serif;
  font-size: 14px;
  color: #eef3fa;
}
QMainWindow, QWidget { background: #070a0f; }

QFrame#sidebar {
  background: #0a0e15;
  border-right: 1px solid rgba(148, 170, 200, 0.13);
}
QFrame#card {
  background: #0e141d;
  border: 1px solid rgba(148, 170, 200, 0.13);
  border-radius: 16px;
}
QFrame#cardAlt {
  background: #121a25;
  border: 1px solid rgba(148, 170, 200, 0.13);
  border-radius: 16px;
}

QLabel { background: transparent; }
QLabel#eyebrow { color: #8b9bb1; font-size: 11px; font-weight: 600; letter-spacing: 1.5px; }
QLabel#muted { color: #8b9bb1; }
QLabel#dim { color: #76879f; }
QLabel#bigValue { font-size: 34px; font-weight: 700; color: #eef3fa; }
QLabel#metricValue { font-size: 20px; font-weight: 600; color: #eef3fa; }
QLabel#hint { color: #8b9bb1; font-style: italic; }

QPushButton {
  background: #172130;
  border: 1px solid rgba(148, 170, 200, 0.26);
  border-radius: 10px;
  padding: 9px 16px;
  color: #eef3fa;
}
QPushButton:hover { background: #1d2a3d; border-color: rgba(148, 170, 200, 0.4); }
QPushButton:disabled { color: #566273; background: #11161d; border-color: rgba(148, 170, 200, 0.1); }
QPushButton#primary { background: #ff5a1f; border-color: #ff5a1f; color: #ffffff; font-weight: 600; }
QPushButton#primary:hover { background: #ff7235; border-color: #ff7235; }
QPushButton#primary:disabled { background: #3a1d12; border-color: #3a1d12; color: #7a4a2c; }
QPushButton#danger { background: #3a1420; border-color: rgba(255, 67, 88, 0.4); color: #ff8090; }
QPushButton#danger:hover { background: #4a1a2a; }
QPushButton#ghost { background: transparent; border-color: rgba(148, 170, 200, 0.13); }

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
  background: #0a0e15;
  border: 1px solid rgba(148, 170, 200, 0.26);
  border-radius: 8px;
  padding: 7px 10px;
  selection-background-color: #ff5a1f;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
  border-color: #ff5a1f;
}
QComboBox QAbstractItemView {
  background: #0e141d;
  border: 1px solid rgba(148, 170, 200, 0.26);
  selection-background-color: #1d2a3d;
  outline: 0;
}

QListWidget, QTreeWidget, QTableWidget {
  background: #0a0e15;
  border: 1px solid rgba(148, 170, 200, 0.13);
  border-radius: 10px;
  outline: 0;
}
QListWidget::item, QTreeWidget::item { padding: 8px 6px; border: none; }
QListWidget::item:selected, QTreeWidget::item:selected { background: #1d2a3d; }
QHeaderView::section { background: #0e141d; color: #8b9bb1; border: none; padding: 8px; font-weight: 600; }
QTableWidget::item { padding: 6px; }
QTableWidget::item:selected { background: #1d2a3d; }

QProgressBar {
  background: #0a0e15;
  border: 1px solid rgba(148, 170, 200, 0.13);
  border-radius: 6px;
  text-align: center;
}
QProgressBar::chunk { background: #ff5a1f; border-radius: 5px; }

QSlider::groove:horizontal { height: 6px; background: #172130; border-radius: 3px; }
QSlider::handle:horizontal {
  background: #ff5a1f; width: 16px; margin: -5px 0; border-radius: 8px;
}
QSlider::sub-page:horizontal { background: #ff5a1f; border-radius: 3px; }

QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #1d2a3d; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #2a3d52; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #1d2a3d; border-radius: 5px; min-width: 30px; }

QGroupBox {
  border: 1px solid rgba(148, 170, 200, 0.13);
  border-radius: 12px;
  margin-top: 14px;
  padding-top: 10px;
}
QGroupBox::title {
  subcontrol-origin: margin; left: 12px; padding: 0 6px; color: #8b9bb1;
}
QStatusBar { background: #0a0e15; color: #8b9bb1; }
QMenuBar { background: #0a0e15; }
QMenuBar::item:selected { background: #1d2a3d; }
"""

# Semantic colour helpers used across views.
COLORS = {
    "text": "#eef3fa",
    "muted": "#8b9bb1",
    "dim": "#76879f",
    "ember": "#ff5a1f",
    "amber": "#ffb02e",
    "teal": "#24d6c4",
    "blue": "#6d9bff",
    "red": "#ff4358",
    "green": "#37d67a",
    "panel": "#0e141d",
    "panel2": "#121a25",
    "bg": "#070a0f",
    "line": "rgba(148, 170, 200, 0.13)",
    "line_strong": "rgba(148, 170, 200, 0.26)",
}
