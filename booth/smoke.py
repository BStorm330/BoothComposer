"""Self-test used by the Windows build: `BoothComposer.exe --smoke-test [log.txt]`.

Builds the real main window and checks that the packaged app can read and
write PNG/JPEG, lays zones out at the right pixels, handles @2x files, and
exports and saves a mockup. Exit code 0 = pass. A log is always written.
"""
from __future__ import annotations

import os
import tempfile
import traceback

from PySide6.QtCore import QSettings, QSize, qVersion
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader
from PySide6.QtWidgets import QMessageBox


def _near(c: QColor, rgb: tuple[int, int, int], tol: int = 12) -> bool:
    return all(abs(a - b) <= tol for a, b in zip((c.red(), c.green(), c.blue()), rgb))


def run_smoke_test(log_path: str | None = None) -> int:
    from .layout import load_layouts
    from .mainwindow import MainWindow

    lines: list[str] = []
    failures: list[str] = []

    def check(cond: bool, what: str) -> None:
        lines.append(("PASS  " if cond else "FAIL  ") + what)
        if not cond:
            failures.append(what)

    # Never block on a dialog in an unattended run.
    for name in ("warning", "critical", "information", "question"):
        setattr(QMessageBox, name, staticmethod(
            lambda *a, _n=name, **k: (lines.append(f"dialog[{_n}]: {a[2] if len(a) > 2 else ''}"),
                                      QMessageBox.Yes)[1]))
    tmp = tempfile.mkdtemp(prefix="booth_smoke_")
    try:
        lines.append(f"Qt {qVersion()} · platform {QGuiApplication.platformName()} · temp {tmp}")
        fmts = {f.data().decode().lower() for f in QImageReader.supportedImageFormats()}
        lines.append("image formats: " + " ".join(sorted(fmts)))
        check("png" in fmts and "jpeg" in fmts, "PNG and JPEG plugins bundled")

        def make(name: str, w: int, h: int, rgb: tuple[int, int, int]) -> str:
            img = QImage(w, h, QImage.Format_RGB32)
            img.fill(QColor(*rgb))
            path = os.path.join(tmp, name)
            check(img.save(path), f"write {name}")
            return path

        red = make("red.png", 300, 600, (255, 0, 0))
        blue = make("blue.jpg", 900, 500, (0, 0, 255))
        green2x = make("logo@2x.png", 100, 100, (0, 255, 0))

        layouts, warnings = load_layouts()
        lines.extend(f"layout warning: {w}" for w in warnings)
        settings = QSettings(os.path.join(tmp, "settings.ini"), QSettings.IniFormat)
        win = MainWindow(layouts, [], tmp, settings=settings)
        lay = win.booth
        check(lay.zone_count >= 3, f"layout {lay.label} has {lay.zone_count} zones")

        win.comp.place(red, 0)
        win.comp.place(blue, 1)
        win.comp.place(green2x, 2)
        out = win.output_image()
        check(out.size() == QSize(lay.width, lay.height), f"output is {out.width()}x{out.height()}")
        z0, z1, z2 = (lay.zone_rect(i) for i in range(3))
        for zr, rgb, label in ((z0, (255, 0, 0), "zone 1 PNG"), (z1, (0, 0, 255), "zone 2 JPEG"),
                               (z2, (0, 255, 0), "zone 3 @2x PNG")):
            for pt in (zr.topLeft(), zr.center(), zr.bottomRight()):  # corners catch @2x shrinking
                check(_near(QColor(out.pixel(pt.x(), pt.y())), rgb), f"{label} pixel at {pt.x()},{pt.y()}")

        png = os.path.join(tmp, "out.png")
        jpg = os.path.join(tmp, "out.jpg")
        check(win.write_output(png) and QImage(png).size() == out.size(), "export PNG")
        check(win.write_output(jpg) and QImage(jpg).size() == out.size(), "export JPEG")
        mock = os.path.join(tmp, "mockup.png")
        check(win.write_mockup(mock, QSize(640, 360)) and QImage(mock).width() == 640, "save mockup")

        # Every shape: one colour per zone lands in that zone's area (wrapping zones too).
        palette = [(255, 0, 0), (0, 200, 0), (0, 0, 255), (255, 200, 0), (200, 0, 200), (0, 200, 200)]
        swatches = [make(f"zone{i}.png", 40, 40, c) for i, c in enumerate(palette)]
        for li, lay in enumerate(win.layouts):
            win._on_layout_chosen(li)
            win.comp.place_many(swatches[:lay.zone_count], 0)
            out = win.output_image()
            ok = out.size() == QSize(lay.width, lay.height)
            for z in range(lay.zone_count):
                for piece in lay.zone_pieces(z):
                    c = piece.center()
                    ok = ok and _near(QColor(out.pixel(c.x(), c.y())), palette[z])
            path = os.path.join(tmp, f"layout{li}.png")
            ok = ok and win.write_output(path) and QImage(path).size() == out.size()
            check(ok, f"layout {lay.label}: {lay.zone_count} zones render and export")
        win.close()
    except Exception:
        failures.append("exception")
        lines.append(traceback.format_exc())

    lines.append("RESULT: " + ("PASS" if not failures else f"FAIL ({len(failures)})"))
    text = "\n".join(lines)
    path = log_path or os.path.join(tmp, "smoke_test.log")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    except OSError:
        pass
    print(text)
    return 0 if not failures else 1
