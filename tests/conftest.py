import os
import sys
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from PySide6.QtCore import QSettings
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    from booth.theme import apply_dark_theme
    apply_dark_theme(app)
    return app


def pump(app, seconds: float = 0.1) -> None:
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.005)


def wait_for(app, cond, timeout: float = 3.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.01)
    return cond()


def retry_while_locked(action, timeout=5.0):
    """Run a file write, retrying while Windows reports the file as in use.

    On Windows a file can't be written or renamed over while another program
    (the virus scanner, the search indexer) briefly has it open. Image editors
    retry their saves for the same reason, so the tests do too.
    """
    deadline = time.monotonic() + timeout
    while True:
        try:
            if action() is not False:
                return
            problem = "save failed"
        except PermissionError as exc:
            problem = exc
        if time.monotonic() > deadline:
            raise AssertionError(f"file stayed locked for {timeout}s: {problem}")
        time.sleep(0.1)


def solid(path, w, h, rgb, alpha=255) -> str:
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(QColor(*rgb, alpha))
    retry_while_locked(lambda: img.save(str(path)))
    return str(path)


def halves(path, w=200, h=100) -> str:
    """Left half white, right half black: shows flips and crops."""
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor(0, 0, 0))
    p = QPainter(img)
    p.fillRect(0, 0, w // 2, h, QColor(255, 255, 255))
    p.end()
    assert img.save(str(path))
    return str(path)


def logo_with_alpha(path, w=400, h=400, rgb=(255, 200, 0)) -> str:
    """Transparent canvas with an opaque square in the middle."""
    img = QImage(w, h, QImage.Format_ARGB32)
    img.fill(QColor(0, 0, 0, 0))
    p = QPainter(img)
    p.fillRect(w // 4, h // 4, w // 2, h // 2, QColor(*rgb))
    p.end()
    assert img.save(str(path))
    return str(path)


def px(img: QImage, x: int, y: int) -> tuple[int, int, int]:
    c = QColor(img.pixel(x, y))
    return (c.red(), c.green(), c.blue())


def near(a, b, tol=6) -> bool:
    return all(abs(i - j) <= tol for i, j in zip(a, b))


@pytest.fixture
def window(qapp, tmp_path):
    from booth.layout import default_layout
    from booth.mainwindow import MainWindow
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.IniFormat)
    win = MainWindow([default_layout()], [], None, settings=settings)
    win.resize(1500, 900)
    win.show()
    pump(qapp, 0.05)
    yield win
    win.batch.shutdown()  # so closing doesn't ask about a run a test left going
    win.close()
    win.deleteLater()
    pump(qapp, 0.02)


@pytest.fixture(autouse=True)
def _drag_log_in_tmp(tmp_path, monkeypatch):
    """Keep the drag diagnostics log out of the real %APPDATA% during tests."""
    from booth.dragdiag import LOG
    monkeypatch.setattr(LOG, "path", str(tmp_path / "drag_log.txt"))
    LOG.reset()


@pytest.fixture(autouse=True)
def windows_replace_rule(monkeypatch):
    """Windows won't replace a file that is open anywhere; Linux will. On Linux,
    make os.replace refuse the same way when this process still has the target
    open, so Windows-only failures show up here and not first on the build."""
    if not sys.platform.startswith("linux") or not os.path.isdir("/proc/self/fd"):
        yield
        return
    real = os.replace

    def replace(src, dst, *args, **kwargs):
        target = os.path.realpath(os.fspath(dst))
        for fd in os.listdir("/proc/self/fd"):
            try:
                if os.path.realpath(os.readlink(f"/proc/self/fd/{fd}")) == target:
                    raise PermissionError(13, "file is open (Windows would refuse)", os.fspath(dst))
            except OSError as exc:
                if isinstance(exc, PermissionError):
                    raise
        return real(src, dst, *args, **kwargs)
    monkeypatch.setattr(os, "replace", replace)
    yield
