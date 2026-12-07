"""Dark theme tuned for dim control rooms."""
from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

ACCENT = QColor("#29b6f6")
ACCENT_DARK = QColor("#0d7fb8")
OK = QColor("#4cd07d")
WARN = QColor("#ffb74d")
BG = QColor("#16181c")
PANEL = QColor("#1e2126")
PANEL_2 = QColor("#262a30")
BORDER = QColor("#343943")
TEXT = QColor("#e6e9ee")
TEXT_DIM = QColor("#8d95a3")

STYLE = f"""
QMainWindow, QWidget {{ color: {TEXT.name()}; }}
QToolBar {{
    background: {PANEL.name()}; border: none; border-bottom: 1px solid {BORDER.name()};
    padding: 4px 6px; spacing: 4px;
}}
QToolBar QToolButton {{
    padding: 5px 9px; border-radius: 5px; border: 1px solid transparent;
}}
QToolBar QToolButton:hover {{ background: {PANEL_2.name()}; border-color: {BORDER.name()}; }}
QToolBar QToolButton:checked {{ background: #12384d; border-color: {ACCENT_DARK.name()}; }}
QToolBar QToolButton:disabled {{ color: #59606c; }}
QToolButton#primary {{
    background: {ACCENT_DARK.name()}; color: white; font-weight: 600; border-color: {ACCENT.name()};
}}
QToolButton#primary:hover {{ background: {ACCENT.name()}; color: #06222f; }}
QToolBar QLabel {{ color: {TEXT_DIM.name()}; padding: 0 2px 0 8px; }}
QComboBox, QLineEdit {{
    background: {BG.name()}; border: 1px solid {BORDER.name()}; border-radius: 5px; padding: 4px 8px;
    selection-background-color: {ACCENT_DARK.name()};
}}
QComboBox:hover, QLineEdit:focus {{ border-color: {ACCENT_DARK.name()}; }}
QComboBox QAbstractItemView {{ background: {PANEL.name()}; border: 1px solid {BORDER.name()}; }}
QPushButton, QToolButton {{
    background: {PANEL_2.name()}; border: 1px solid {BORDER.name()}; border-radius: 5px; padding: 4px 10px;
}}
QPushButton:hover, QToolButton:hover {{ border-color: {ACCENT_DARK.name()}; }}
QPushButton:checked, QToolButton:checked {{ background: #12384d; border-color: {ACCENT.name()}; }}
QSplitter::handle {{ background: {BG.name()}; }}
QSplitter::handle:hover {{ background: {ACCENT_DARK.name()}; }}
QListWidget {{
    background: {BG.name()}; border: 1px solid {BORDER.name()}; border-radius: 6px; outline: none;
}}
QListWidget::item {{ border-radius: 6px; padding: 4px; }}
QListWidget::item:hover {{ background: {PANEL_2.name()}; }}
QListWidget::item:selected {{ background: #12384d; border: 1px solid {ACCENT_DARK.name()}; }}
QStatusBar {{ background: {PANEL.name()}; border-top: 1px solid {BORDER.name()}; color: {TEXT_DIM.name()}; }}
QStatusBar QLabel {{ color: {TEXT_DIM.name()}; padding: 0 8px; }}
QMenu {{ background: {PANEL.name()}; border: 1px solid {BORDER.name()}; padding: 4px; }}
QMenu::item {{ padding: 5px 22px 5px 22px; border-radius: 4px; }}
QMenu::item:selected {{ background: #12384d; }}
QMenu::item:disabled {{ color: {TEXT_DIM.name()}; }}
QMenu::separator {{ height: 1px; background: {BORDER.name()}; margin: 4px 6px; }}
QSlider::groove:horizontal {{ height: 4px; background: {BORDER.name()}; border-radius: 2px; }}
QSlider::handle:horizontal {{ width: 14px; margin: -6px 0; border-radius: 7px; background: {ACCENT.name()}; }}
QFrame#panel {{ background: {PANEL.name()}; border: 1px solid {BORDER.name()}; border-radius: 8px; }}
QLabel#panelTitle {{ font-weight: 600; color: {TEXT.name()}; }}
QLabel#dim {{ color: {TEXT_DIM.name()}; }}
QToolTip {{ background: {PANEL_2.name()}; color: {TEXT.name()}; border: 1px solid {BORDER.name()}; }}
QPushButton:disabled {{ color: #59606c; border-color: {PANEL_2.name()}; }}
QPushButton#primary {{
    background: {ACCENT_DARK.name()}; color: white; font-weight: 600; border-color: {ACCENT.name()};
    padding: 6px 16px;
}}
QPushButton#primary:hover {{ background: {ACCENT.name()}; color: #06222f; }}
QPushButton#primary:disabled {{ background: {PANEL_2.name()}; color: #59606c; border-color: {PANEL_2.name()}; }}
QToolBar#pagesBar {{ padding: 0 6px; spacing: 0; background: {BG.name()}; }}
QToolButton#pageTab {{
    background: transparent; color: {TEXT_DIM.name()}; padding: 7px 18px; border: none;
    border-bottom: 2px solid transparent; border-radius: 0; font-weight: 600;
}}
QToolButton#pageTab:hover {{ color: {TEXT.name()}; background: transparent; border-color: transparent; }}
QToolButton#pageTab:checked {{ color: {TEXT.name()}; background: transparent; border-bottom: 2px solid {ACCENT.name()}; }}
QTabWidget::pane {{ border: 1px solid {BORDER.name()}; border-radius: 6px; top: -1px; background: {BG.name()}; }}
QTabBar::tab {{
    background: {PANEL.name()}; color: {TEXT_DIM.name()}; padding: 6px 14px; border: 1px solid {BORDER.name()};
    border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px; margin-right: 2px;
}}
QTabBar::tab:selected {{ color: {TEXT.name()}; background: {BG.name()}; }}
QProgressBar {{
    background: {BG.name()}; border: 1px solid {BORDER.name()}; border-radius: 5px; text-align: center;
    min-height: 16px;
}}
QProgressBar::chunk {{ background: {ACCENT_DARK.name()}; border-radius: 4px; }}
QPlainTextEdit {{ background: {BG.name()}; border: none; font-family: Consolas, monospace; }}
QFrame#card {{ background: {PANEL.name()}; border: 1px solid {BORDER.name()}; border-radius: 8px; }}
QFrame#card QLabel#thumb {{ background: #3a3f48; border-radius: 4px; }}
QLabel#pageTitle {{ font-size: 17px; font-weight: 600; }}
"""


# Drag images stay small and sit beside the pointer (like Explorer), so they
# never hide the zone you're aiming at.
DRAG_IMAGE_MAX = 80
DRAG_IMAGE_OFFSET = 16  # px right of and below the pointer


def drag_hotspot():
    from PySide6.QtCore import QPoint
    return QPoint(-DRAG_IMAGE_OFFSET, -DRAG_IMAGE_OFFSET)


def apply_dark_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    pal = QPalette()
    pal.setColor(QPalette.Window, BG)
    pal.setColor(QPalette.WindowText, TEXT)
    pal.setColor(QPalette.Base, BG)
    pal.setColor(QPalette.AlternateBase, PANEL)
    pal.setColor(QPalette.ToolTipBase, PANEL_2)
    pal.setColor(QPalette.ToolTipText, TEXT)
    pal.setColor(QPalette.Text, TEXT)
    pal.setColor(QPalette.Button, PANEL_2)
    pal.setColor(QPalette.ButtonText, TEXT)
    pal.setColor(QPalette.BrightText, QColor("white"))
    pal.setColor(QPalette.Highlight, ACCENT_DARK)
    pal.setColor(QPalette.HighlightedText, QColor("white"))
    pal.setColor(QPalette.Link, ACCENT)
    pal.setColor(QPalette.PlaceholderText, TEXT_DIM)
    for role in (QPalette.WindowText, QPalette.Text, QPalette.ButtonText):
        pal.setColor(QPalette.Disabled, role, QColor("#5d6470"))
    app.setPalette(pal)
    app.setStyleSheet(STYLE)
