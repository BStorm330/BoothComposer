"""The column, corner and split layouts: geometry, wrapping, spans, rendering, UI."""
import json

import pytest
from PySide6.QtCore import QMimeData, QPointF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent

from booth import layout as layout_mod
from booth.compositor import Compositor
from booth.layout import (LayoutError, builtin_layouts, column_layout, column_pairs_layout, corner_halves_layout,
                          corner_layout, default_layout, layout_from_dict, layout_to_dict, load_layouts)
from booth.media import MediaLibrary
from booth.mockup import render_booth, view_presets
from booth.model import Composition
from conftest import halves, near, pump, px, solid


def by_name(name):
    return next(l for l in builtin_layouts() if l.name == name)


def boxes(lay, zone):
    return {o.zones: o.box for o in lay.span_options(zone)}


# ------------------------------------------------------------------ geometry
def test_builtin_layouts():
    names = [(l.name, l.width, l.height, l.zone_count) for l in builtin_layouts()]
    assert names == [("DJ Booth", 960, 384, 3), ("Column (4 sides)", 1280, 960, 4),
                     ("Corner (2 sides)", 640, 1920, 2), ("Corner, top/bottom halves", 640, 1920, 4)]
    assert column_layout().closed and not corner_layout().closed and not default_layout().closed
    assert corner_layout().portrait and not column_layout().portrait
    for lay in builtin_layouts() + [column_pairs_layout(0), column_pairs_layout(1)]:
        assert layout_from_dict(layout_to_dict(lay)) == lay


def test_column_spans_include_pairs_across_the_seam():
    col = column_layout()
    opts = boxes(col, 0)  # side 1
    assert opts[(0,)] == (0, 0, 320, 960)
    assert opts[(0, 1)] == (0, 0, 640, 960)
    assert opts[(0, 3)] == (960, 0, 640, 960)          # side 4 + side 1, wrapping
    assert opts[(0, 1, 2, 3)] == (0, 0, 1280, 960)
    assert col.span_label((0, 3)) == "Side 4 + Side 1"
    assert [(r.x(), r.width()) for r in col.pieces(col.surface_rect((0, 3)))] == [(960, 320), (0, 320)]


def test_column_pairs_zone_wraps():
    lay = column_pairs_layout(1)
    assert [z.name for z in lay.zones] == ["Sides 2+3", "Sides 4+1"]
    assert [(r.x(), r.width()) for r in lay.zone_pieces(1)] == [(960, 320), (0, 320)]
    assert lay.zone_at(10, 10) == 1 and lay.zone_at(1270, 10) == 1 and lay.zone_at(500, 10) == 0


def test_corner_halves_spans():
    lay = corner_halves_layout()
    assert [z.name for z in lay.zones] == ["Side 1 top", "Side 2 top", "Side 1 bottom", "Side 2 bottom"]
    opts = boxes(lay, 0)
    assert set(opts) == {(0,), (0, 1), (0, 2), (0, 1, 2, 3)}
    assert opts[(0, 1)] == (0, 0, 640, 960) and opts[(0, 2)] == (0, 0, 320, 1920)
    assert lay.span_label((0, 1)) == "Top: Side 1 + Side 2"
    assert lay.span_label((1, 3)) == "Side 2, full height"
    assert not lay.is_valid_span((0, 3))  # diagonal quarters aren't one rectangle
    assert lay.zone_at(400, 1500) == 3


# ------------------------------------------------------------------ rendering
def _comp(lay):
    lib = MediaLibrary()
    return Composition(lay, is_opaque=lib.is_opaque), Compositor(lib)


def test_wrap_pair_renders_across_the_file_edges(qapp, tmp_path):
    h = halves(tmp_path / "h.png")  # left half white, right half black
    comp, r = _comp(column_pairs_layout(1))
    comp.place(h, 1)  # Sides 4+1
    img = r.render(comp)
    assert near(px(img, 970, 10), (255, 255, 255)) and near(px(img, 1270, 10), (255, 255, 255))
    assert near(px(img, 10, 10), (0, 0, 0)) and near(px(img, 310, 10), (0, 0, 0))
    # plain column, span sides 4+1 chosen from the menu
    comp, r = _comp(column_layout())
    blue = solid(tmp_path / "b.png", 10, 10, (0, 0, 255))
    comp.place(blue, 1)
    comp.place(h, (3, 0))
    img = r.render(comp)
    assert near(px(img, 1000, 5), (255, 255, 255)) and near(px(img, 5, 5), (0, 0, 0))
    assert near(px(img, 400, 5), (0, 0, 255))  # side 2 untouched
    # remove the wrap from side 1 only: side 4 keeps its half, side 1 goes empty
    comp.clear_zone(0)
    img = r.render(comp)
    assert near(px(img, 1000, 5), (255, 255, 255)) and comp.top(0) is None


def test_corner_halves_render(qapp, tmp_path):
    comp, r = _comp(corner_halves_layout())
    cols = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    comp.place_many([solid(tmp_path / f"q{i}.png", 10, 10, c) for i, c in enumerate(cols)], 0)
    img = r.render(comp)
    for (x, y), c in zip(((10, 10), (630, 10), (10, 1900), (630, 1900)), cols):
        assert near(px(img, x, y), c)
    h = halves(tmp_path / "h.png")
    comp.place(h, (2, 3))        # bottom half across the corner
    img = r.render(comp)
    assert near(px(img, 10, 1000), (255, 255, 255)) and near(px(img, 630, 1000), (0, 0, 0))
    assert near(px(img, 10, 10), (255, 0, 0))  # top untouched
    comp.place(h, (1, 3))        # side 2, full height
    img = r.render(comp)
    assert near(px(img, 330, 10), (255, 255, 255)) and near(px(img, 630, 1900), (0, 0, 0))
    with pytest.raises(ValueError):
        comp.place(h, (0, 3))


def test_3d_preview_maps_sides(qapp, tmp_path):
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter
    comp, r = _comp(column_layout())
    comp.place(solid(tmp_path / "r.png", 10, 10, (255, 0, 0)), 0)
    comp.place(solid(tmp_path / "b.png", 10, 10, (0, 0, 255)), 1)
    design = r.render(comp)
    for yaw, want in ((0, "red"), (-90, "blue")):  # Side 1 / Side 2 straight on
        img = QImage(400, 400, QImage.Format_ARGB32_Premultiplied)
        p = QPainter(img)
        render_booth(p, QRectF(0, 0, 400, 400), comp.layout, design, yaw, 0)
        p.end()
        c = QColor(img.pixel(200, 200))
        assert (c.red() > 150 and c.blue() < 80) if want == "red" else (c.blue() > 150 and c.red() < 80)
    assert [b[0] for b in view_presets(corner_layout())] == ["Side 1", "Corner", "Side 2"]
    assert [b[0] for b in view_presets(default_layout())] == ["Left", "¾ Left", "Front", "¾ Right", "Right"]


# ------------------------------------------------------------------ JSON
def test_json_legacy_and_new_schema(tmp_path, monkeypatch):
    legacy = {"name": "Old booth", "height": 384,
              "zones": [{"name": "L", "width": 192, "facing": -90}, {"name": "F", "width": 576},
                        {"name": "R", "width": 192, "facing": 90}]}
    lay = layout_from_dict(legacy)
    assert [f.name for f in lay.faces] == ["L", "F", "R"] and lay.zone_count == 3
    pairs = {"name": "My column pairs", "width": 1280, "height": 960,
             "faces": [{"name": f"S{i}", "width": 320, "facing": f} for i, f in enumerate((0, 90, 180, -90), 1)],
             "zones": [{"name": "S2+S3", "x": 320, "width": 640}, {"name": "S4+S1", "x": 960, "width": 640}]}
    lay = layout_from_dict(pairs)
    assert lay.closed and len(lay.zone_pieces(1)) == 2
    rows = {"name": "Split corner", "height": 1920, "split_rows": ["Top", "Bottom"],
            "faces": [{"name": "A", "width": 320, "facing": -45}, {"name": "B", "width": 320, "facing": 45}]}
    lay = layout_from_dict(rows)
    assert [z.name for z in lay.zones] == ["A top", "B top", "A bottom", "B bottom"]
    path = tmp_path / "layouts.json"
    path.write_text(json.dumps({"layouts": [legacy, pairs, rows]}))
    monkeypatch.setattr(layout_mod, "layout_file_candidates", lambda: [str(path)])
    layouts, warnings = load_layouts()
    assert not warnings and len(layouts) == 7


@pytest.mark.parametrize("bad, why", [
    ({"zones": [{"name": "a", "x": 0, "width": 640, "height": 1000},
                {"name": "b", "x": 0, "y": 960, "width": 640, "height": 960}]}, "overlap"),
    ({"zones": [{"name": "a", "x": 0, "width": 320}]}, "cover"),
    ({"zones": [{"name": "a", "x": 0, "width": 320}, {"name": "b", "x": 320, "width": 640}]}, "right edge"),
    ({"split_rows": ["Top", "Middle", "Bottom", "X", "Y", "Z", "Q"]}, "equal rows"),
])
def test_json_zone_errors(bad, why):
    base = {"name": "Corner-ish", "height": 1920,
            "faces": [{"name": "A", "width": 320, "facing": -45}, {"name": "B", "width": 320, "facing": 45}]}
    with pytest.raises(LayoutError, match=why):
        layout_from_dict({**base, **bad})


# ------------------------------------------------------------------ window
def _switch(window, name):
    names = [l.name for l in window.layouts]
    window._on_layout_chosen(names.index(name))


@pytest.fixture
def all_window(qapp, tmp_path, monkeypatch):
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QMessageBox
    from booth.mainwindow import MainWindow
    # switching layouts with images placed asks "clear the zones?": answer yes
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.Yes))
    win = MainWindow(builtin_layouts(), [], None, settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    win.resize(1500, 900)
    win.show()
    pump(qapp, 0.05)
    yield win
    win.close()


def test_switching_shapes_rearranges_window(qapp, all_window):
    w = all_window
    assert hasattr(w, "layout_combo") and w.layout_combo.count() == 4
    assert w._portrait is False
    _switch(w, "Corner, top/bottom halves")
    pump(qapp, 0.05)
    assert w._portrait is True and w.arrangement.currentWidget() is w.p_split
    assert w.mockup.preset_labels() == ["Side 1", "Corner", "Side 2"]
    assert w.act_export.text() == "Export 640×1920…"
    _switch(w, "DJ Booth")
    pump(qapp, 0.05)
    assert w._portrait is False and w.mockup.preset_labels()[0] == "Left"


def _drop(qapp, canvas, path, pos):
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(path)])
    for ev in (QDragEnterEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier),
               QDragMoveEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)):
        qapp.sendEvent(canvas, ev)
    qapp.sendEvent(canvas, QDropEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    pump(qapp, 0.02)


def test_drops_and_menus_on_new_shapes(qapp, all_window, tmp_path):
    w = all_window
    img = solid(tmp_path / "x.png", 50, 50, (200, 10, 10))
    _switch(w, "Corner, top/bottom halves")
    pump(qapp, 0.05)
    c = w.canvas
    _drop(qapp, c, img, QPointF(c._zone_rect(3).center()))
    assert w.comp.top(3) is not None and w.comp.top(0) is None
    texts = []
    menu = c.build_context_menu(3)
    for a in menu.actions():
        if a.menu():
            texts += [x.text() for x in a.menu().actions()]
    assert "Bottom: Side 1 + Side 2" in texts and "Side 2, full height" in texts
    _drop(qapp, c, img, QPointF(c._span_band_rect().center()))
    assert w.comp.top(0).zones == (0, 1, 2, 3)
    _switch(w, "Column (4 sides)")
    pump(qapp, 0.05)
    w.comp.place(img, 0)
    texts = [x.text() for a in w.canvas.build_context_menu(0).actions() if a.menu() for x in a.menu().actions()]
    assert "Side 4 + Side 1" in texts and "Side 1 + Side 2" in texts


# ------------------------------------------------------------------ Shift-sweep
def test_sweep_rule():
    col = column_layout()
    W = col.width
    assert col.seam_target("right", 10) == (0, W) and col.seam_target("left", 10) == (3, -W)
    assert col.sweep_span(2, 2) == (2,)
    assert col.sweep_span(3, 0, W) == (0, 3)            # side 4 -> right pad = 4+1
    assert col.sweep_span(3, 0) == (0, 1, 2, 3)         # side 4 -> side 1 the long way
    assert col.sweep_span(2, 0, W) == (0, 2, 3)         # side 3 -> right pad = 3+4+1
    assert col.sweep_span(1, 3, -W) == (0, 1, 3)        # side 2 -> left pad = 4+1+2
    assert col.sweep_span(0, 0, W) == (0, 1, 2, 3)      # all the way round = everything
    booth = default_layout()
    assert booth.sweep_span(0, 2) == (0, 1, 2) and booth.sweep_span(2, 1) == (1, 2)
    assert booth.seam_target("right", 5) is None        # open shapes have no pads
    halves_ = corner_halves_layout()
    assert halves_.sweep_span(0, 3) == (0, 1, 2, 3)     # diagonal fills the rectangle
    assert halves_.sweep_span(2, 3) == (2, 3) and halves_.sweep_span(1, 3) == (1, 3)
    pairs = column_pairs_layout(1)                       # custom layout with a wrapping zone
    assert pairs.seam_target("right", 5) == (1, 0)


def _sweep_events(qapp, canvas, path, points, final_mods=None):
    """Drag-enter at points[0], move through (pos, mods) pairs, drop at the last."""
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(path)])
    first = points[0][0]
    qapp.sendEvent(canvas, QDragEnterEvent(QPointF(first), Qt.CopyAction, mime, Qt.LeftButton, points[0][1]))
    for pos, mods in points:
        qapp.sendEvent(canvas, QDragMoveEvent(QPointF(pos), Qt.CopyAction, mime, Qt.LeftButton, mods))
    return mime


def test_shift_sweep_on_the_column(qapp, all_window, tmp_path):
    w = all_window
    _switch(w, "Column (4 sides)")
    pump(qapp, 0.05)
    c = w.canvas
    h = halves(tmp_path / "h.png")
    S, N = Qt.ShiftModifier, Qt.NoModifier
    z = lambda i: c._zone_rect(i).center()
    pad = c._pad_rect("right").center()
    # side 3 -> side 4 -> right pad with Shift: 3+4+1, shown live
    mime = _sweep_events(qapp, c, h, [(z(2), S), (z(3), S), (pad, S)])
    assert c._drop_target == (0, 2, 3)
    # back off the pad: shrinks to 3+4
    qapp.sendEvent(c, QDragMoveEvent(QPointF(z(3)), Qt.CopyAction, mime, Qt.LeftButton, S))
    assert c._drop_target == (2, 3)
    qapp.sendEvent(c, QDragMoveEvent(QPointF(pad), Qt.CopyAction, mime, Qt.LeftButton, S))
    qapp.sendEvent(c, QDropEvent(QPointF(pad), Qt.CopyAction, mime, Qt.LeftButton, S))
    pump(qapp, 0.02)
    pl = w.comp.top(0)
    assert pl.zones == (0, 2, 3) and w.comp.top(1) is None
    img = w.output_image()
    # the image runs side 3 -> side 4 -> side 1: its left (white) half starts on side 3,
    # its right (black) part ends on side 1 at the start of the file
    assert near(px(img, 650, 10), (255, 255, 255)) and near(px(img, 300, 10), (0, 0, 0))
    assert "Stretched" in w.statusBar().currentMessage()
    w.comp.clear_all()
    # Shift pressed mid-drag: the sweep starts where Shift went down (side 2)
    mime = _sweep_events(qapp, c, h, [(z(0), N), (z(1), S), (z(2), S)])
    assert c._drop_target == (1, 2)
    # let go of Shift: back to a single zone
    qapp.sendEvent(c, QDragMoveEvent(QPointF(z(2)), Qt.CopyAction, mime, Qt.LeftButton, N))
    assert c._drop_target == (2,)
    c._end_drag()
    # a wrap pad without Shift is the zone across the seam
    mime = _sweep_events(qapp, c, h, [(pad, N)])
    assert c._drop_target == (0,)
    c._end_drag()


def test_shift_sweep_on_open_shapes(qapp, all_window, tmp_path):
    w = all_window
    S = Qt.ShiftModifier
    img = solid(tmp_path / "s.png", 20, 20, (10, 200, 10))
    _switch(w, "Corner, top/bottom halves")
    pump(qapp, 0.05)
    c = w.canvas
    assert c._pad_at(QPointF(c._image_rect().right() + 20, c._image_rect().center().y())) is None
    mime = _sweep_events(qapp, c, img, [(c._zone_rect(0).center(), S), (c._zone_rect(3).center(), S)])
    assert c._drop_target == (0, 1, 2, 3)
    qapp.sendEvent(c, QDragMoveEvent(QPointF(c._zone_rect(2).center()), Qt.CopyAction, mime, Qt.LeftButton, S))
    assert c._drop_target == (0, 2)  # full-height side 1
    c._end_drag()
    _switch(w, "DJ Booth")
    pump(qapp, 0.05)
    c = w.canvas
    mime = _sweep_events(qapp, c, img, [(c._zone_rect(2).center(), S), (c._zone_rect(1).center(), S)])
    qapp.sendEvent(c, QDropEvent(QPointF(c._zone_rect(1).center()), Qt.CopyAction, mime, Qt.LeftButton, S))
    pump(qapp, 0.02)
    assert w.comp.top(1).zones == (1, 2) and w.comp.top(0) is None

