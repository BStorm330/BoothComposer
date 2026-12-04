"""Booth Composer — entry point.

Run from source:   python main.py [optional folder of images]
Build the .exe:    build_exe.bat
"""
from __future__ import annotations

import os
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from booth import __version__
from booth.layout import default_layout, load_layouts
from booth.mainwindow import MainWindow
from booth.theme import apply_dark_theme


def resource_path(rel: str) -> str:
    base = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
    return os.path.join(base, rel)


def main() -> int:
    if sys.platform == "win32":
        try:  # own taskbar icon instead of the generic Python one
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(f"BoothComposer.{__version__}")
        except Exception:
            pass
    app = QApplication(sys.argv)
    app.setApplicationName("Booth Composer")
    app.setOrganizationName("BoothComposer")
    app.setApplicationVersion(__version__)
    apply_dark_theme(app)
    icon = resource_path(os.path.join("assets", "app.png"))
    if os.path.exists(icon):
        app.setWindowIcon(QIcon(icon))
    if "--smoke-test" in sys.argv:
        from booth.smoke import run_smoke_test
        i = sys.argv.index("--smoke-test")
        log = sys.argv[i + 1] if i + 1 < len(sys.argv) else None
        return run_smoke_test(log)
    try:
        layouts, warnings = load_layouts()
    except Exception as exc:  # belt and braces: never fail to start over a config file
        layouts, warnings = [default_layout()], [f"Couldn't load layouts ({exc}). Using the built-in DJ booth."]
    start_folder = next((a for a in sys.argv[1:] if os.path.isdir(a)), None)
    win = MainWindow(layouts, warnings, start_folder)
    win.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
