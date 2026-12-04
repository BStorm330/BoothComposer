"""Drag-and-drop on the real canvas, plus the packaged-app smoke test."""
import os

from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent

from booth.model import FIT_STRETCH
from conftest import near, pump, px, solid


def drop(qapp, canvas, paths, zone=None, band=False, mods=Qt.NoModifier):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(p) for p in paths])
    pos = canvas._span_band_rect().center() if band else canvas._zone_rect(zone).center()
    actions = Qt.CopyAction | Qt.MoveAction
    qapp.sendEvent(canvas, QDragEnterEvent(QPointF(pos), actions, mime, Qt.LeftButton, mods))
    move = QDragMoveEvent(QPointF(pos), actions, mime, Qt.LeftButton, mods)
    qapp.sendEvent(canvas, move)
    assert move.isAccepted() and move.dropAction() == Qt.CopyAction  # never Move: files stay put
    qapp.sendEvent(canvas, QDropEvent(QPointF(pos), actions, mime, Qt.LeftButton, mods))
    pump(qapp, 0.02)


def test_drops(qapp, window, tmp_path):
    # Paths are compared as stored: one normalised spelling, whatever the source.
    c = window.canvas
    r, g, b = (solid(tmp_path / f"{n}.png", 40, 40, col) for n, col in
               (("r", (255, 0, 0)), ("g", (0, 255, 0)), ("b", (0, 0, 255))))
    drop(qapp, c, [r], band=True)
    assert window.comp.top(0).is_span
    drop(qapp, c, [g], zone=1)
    assert window.comp.top(1).path == os.path.normpath(g) and window.comp.top(0).is_span
    window.comp.clear_all()
    drop(qapp, c, [r, g, b], zone=0)
    assert [os.path.basename(window.comp.top(z).path) for z in range(3)] == ["r.png", "g.png", "b.png"]
    window.comp.clear_all()
    drop(qapp, c, [b], zone=2, mods=Qt.ShiftModifier)
    assert window.comp.top(1).is_span
    assert window.comp.top(1).fit == FIT_STRETCH
    out = window.output_image()
    assert out.width() == 960 and near(px(out, 5, 5), (0, 0, 255))


def test_smoke_test_passes(qapp, tmp_path):
    from booth.smoke import run_smoke_test
    log = tmp_path / "smoke.log"
    assert run_smoke_test(str(log)) == 0, log.read_text()
    assert "RESULT: PASS" in log.read_text()
