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
    # Shift with no sweep (dropped where Shift went down) is just that zone;
    # the bar above the image is how to fill every zone.
    drop(qapp, c, [b], zone=2, mods=Qt.ShiftModifier)
    assert window.comp.top(2).zones == (2,) and window.comp.top(1) is None
    drop(qapp, c, [b], band=True)
    assert window.comp.top(1).is_span
    assert window.comp.top(1).fit == FIT_STRETCH
    out = window.output_image()
    assert out.width() == 960 and near(px(out, 5, 5), (0, 0, 255))


def test_smoke_test_passes(qapp, tmp_path):
    from booth.smoke import run_smoke_test
    log = tmp_path / "smoke.log"
    assert run_smoke_test(str(log)) == 0, log.read_text()
    assert "RESULT: PASS" in log.read_text()


# --- Drag images must never sit under the pointer (Windows drop bug, Dec 2026) ---
def test_drag_images_are_small_and_beside_the_pointer(qapp, window, tmp_path):
    from booth.theme import DRAG_IMAGE_MAX
    for n in range(3):
        solid(tmp_path / f"t{n}.png", 400, 300, (200, 50 * n, 0))
    window.bucket.set_folder(str(tmp_path))
    pump(qapp, 0.5)  # thumbnails
    lst = window.bucket.list
    items = [lst.item(i) for i in range(lst.count())]
    for chosen in (items[:1], items):  # one file, and several with a count badge
        drag = lst.build_drag(chosen)
        pix = drag.pixmap()
        assert max(pix.width(), pix.height()) <= DRAG_IMAGE_MAX
        hs = drag.hotSpot()
        # pointer is outside the image (above-left of it), so the image can't catch the drop
        assert hs.x() < 0 and hs.y() < 0
        assert [u.toLocalFile() for u in drag.mimeData().urls()]
    window.comp.place(str(tmp_path / "t0.png"), 0, 2)
    drag = window.canvas.build_zone_drag(0)
    assert max(drag.pixmap().width(), drag.pixmap().height()) <= DRAG_IMAGE_MAX
    assert drag.hotSpot().x() < 0 and drag.hotSpot().y() < 0


def _folder_drop(qapp, widget, folder, pos):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(folder))])
    actions = Qt.CopyAction | Qt.MoveAction
    enter = QDragEnterEvent(QPointF(pos), actions, mime, Qt.LeftButton, Qt.NoModifier)
    qapp.sendEvent(widget, enter)
    assert enter.isAccepted() and enter.dropAction() == Qt.CopyAction
    qapp.sendEvent(widget, QDropEvent(QPointF(pos), actions, mime, Qt.LeftButton, Qt.NoModifier))
    pump(qapp, 0.05)


def test_folder_dropped_on_bucket_or_zones_opens_in_bucket(qapp, window, tmp_path):
    a = tmp_path / "show_a"
    b = tmp_path / "show_b"
    a.mkdir()
    b.mkdir()
    solid(a / "x.png", 20, 20, (1, 2, 3))
    _folder_drop(qapp, window.bucket, a, window.bucket.rect().center())
    assert window.bucket.folder == os.path.normpath(str(a))
    assert window.bucket.list.count() == 1
    _folder_drop(qapp, window.canvas, b, window.canvas._zone_rect(1).center())
    assert window.bucket.folder == os.path.normpath(str(b))
    assert not window.comp.placements  # a folder never lands in a zone


def test_cabinet_grid_hidden_from_toolbar_and_preview(qapp, window):
    from booth.mockup import BoothMockup, render_booth
    import inspect
    toolbar_texts = [a.text() for a in window.toolbar.actions()]
    assert "Cabinet grid" not in toolbar_texts
    assert window.act_cabinets in window.more_menu.actions()
    assert window.act_cabinets in window.actions()  # C shortcut still works
    assert window.mockup.view.seams is False
    assert inspect.signature(render_booth).parameters["seams"].default is False


def test_drag_diagnostics_record_how_far_a_drag_got(qapp, window, tmp_path):
    from booth.dragdiag import LOG
    img = solid(tmp_path / "d.png", 30, 30, (9, 9, 9))
    LOG.reset()
    drop(qapp, window.canvas, [img], zone=1)
    assert LOG.enters == 1 and LOG.accepted_moves >= 1 and LOG.drops == 1
    text = open(LOG.path, encoding="utf-8").read()
    assert "canvas dragEnter" in text and "isfile=True supported=True" in text and "canvas drop" in text
    # A drag that never reaches the zones gets a clear explanation.
    LOG.reset()
    assert "never received" in LOG.failure_message()
    # A refused drag (not an image) says why.
    mime = QMimeData()
    mime.setText("hello")
    pos = window.canvas._zone_rect(0).center()
    ev = QDragEnterEvent(QPointF(pos), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    qapp.sendEvent(window.canvas, ev)
    assert not ev.isAccepted() and LOG.refused == 1
    assert "refused" in LOG.failure_message()


def test_drag_entering_below_the_zones_is_still_accepted(qapp, window, tmp_path):
    """Regression (1.1.1): bucket drags enter the canvas at its bottom edge, outside
    the zones. Refusing that enter makes Qt drop all later move events."""
    img = solid(tmp_path / "e.png", 30, 30, (9, 9, 9))
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(img)])
    c = window.canvas
    edge = QPointF(c.width() / 2, c.height() - 2)  # below the zones and the info row
    assert c._drop_target_at(edge, Qt.NoModifier) is None
    enter = QDragEnterEvent(edge, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    qapp.sendEvent(c, enter)
    assert enter.isAccepted()
    move = QDragMoveEvent(edge, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    qapp.sendEvent(c, move)
    assert not move.isAccepted()  # no drop allowed right there…
    inside = c._zone_rect(2).center()
    move = QDragMoveEvent(QPointF(inside), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    qapp.sendEvent(c, move)
    assert move.isAccepted()      # …but allowed once over a zone
