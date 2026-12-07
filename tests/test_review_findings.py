"""One regression test per finding from the December 2026 review."""
import json
import os
import time

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QColorSpace, QImage, QImageReader
from PySide6.QtWidgets import QFileDialog

from booth import layout as layout_mod
from booth.compositor import Compositor
from booth.layout import BoothLayout, Face, default_layout, load_layouts
from booth.media import ImageSource, MediaLibrary, normalize_image
from booth.model import FIT_FIT, FIT_STRETCH, Composition
from conftest import halves, logo_with_alpha, near, pump, px, retry_while_locked, solid, wait_for


# --- High: @2x artwork filled only a quarter of its zone -------------------------
def test_at2x_artwork_fills_whole_zone(qapp, tmp_path):
    path = solid(tmp_path / "logo@2x.png", 100, 100, (255, 0, 0))
    assert QImageReader(path).read().devicePixelRatio() == 2.0  # the trap exists
    lib = MediaLibrary()
    comp = Composition(default_layout())
    comp.place(path, 1)
    img = Compositor(lib).render(comp)
    for x, y in ((192, 0), (480, 192), (767, 383), (700, 370)):
        assert near(px(img, x, y), (255, 0, 0)), (x, y)
    # thumbnails go through the same normalisation
    assert normalize_image(QImageReader(path).read()).devicePixelRatio() == 1.0


# --- High: export could differ from the preview and saved mockup -----------------
def _replace_atomically(src_path: str, rgb) -> None:
    tmp = src_path + ".tmp.png"
    solid(tmp, 64, 64, rgb)
    retry_while_locked(lambda: os.replace(tmp, src_path))  # how many editors save
    t = time.time() + 2
    os.utime(src_path, (t, t))


@pytest.mark.parametrize("how", ["rename", "overwrite"])
def test_source_edit_updates_preview_mockup_and_export(qapp, window, tmp_path, how):
    path = solid(tmp_path / "art.png", 64, 64, (255, 0, 0))
    window.comp.place(path, 1)
    assert near(px(window.canvas._composite, 480, 190), (255, 0, 0))
    if how == "rename":
        _replace_atomically(path, (0, 0, 255))
    else:
        solid(path, 64, 64, (0, 0, 255))
        t = time.time() + 2
        os.utime(path, (t, t))
    # The file watcher alone must update the editor and the 3D preview.
    assert wait_for(qapp, lambda: near(px(window.canvas._composite, 480, 190), (0, 0, 255)))
    assert near(px(window.mockup.view._composite, 480, 190), (0, 0, 255))
    out = tmp_path / "out.png"
    assert window.write_output(str(out))
    assert near(px(QImage(str(out)), 480, 190), (0, 0, 255))
    mock = tmp_path / "mock.png"
    assert window.write_mockup(str(mock), QSize(800, 450))
    m = QImage(str(mock))
    c = QColor(m.pixel(400, 225))
    assert c.blue() > 100 and c.red() < 60  # the front face is blue, not stale red


def test_export_rerenders_even_without_watcher(qapp, window, tmp_path):
    path = solid(tmp_path / "art.png", 64, 64, (255, 0, 0))
    window.comp.place(path, 1)
    window._source_watcher.blockSignals(True)  # e.g. a network drive that sends nothing
    solid(path, 64, 64, (0, 255, 0))
    t = time.time() + 2
    os.utime(path, (t, t))
    out = tmp_path / "out.png"
    window.write_output(str(out))
    assert near(px(QImage(str(out)), 480, 190), (0, 255, 0))
    # the same render reached the views
    assert near(px(window.canvas._composite, 480, 190), (0, 255, 0))
    assert near(px(window.mockup.view._composite, 480, 190), (0, 255, 0))


# --- Medium: filling the sides changed the front artwork -------------------------
def test_transparent_logo_keeps_wrap_behind_it(qapp, tmp_path):
    lib = MediaLibrary()
    comp = Composition(default_layout(), is_opaque=lib.is_opaque)
    r = Compositor(lib)
    wrap = solid(tmp_path / "wrap.png", 300, 100, (0, 200, 0))
    logo = logo_with_alpha(tmp_path / "logo.png")
    red = solid(tmp_path / "red.png", 50, 50, (255, 0, 0))
    comp.place(wrap, 0, 2)
    comp.place(logo, 1)
    comp.place(red, 0)
    comp.place(red, 2)  # the last side: this used to drop the wrap
    assert any(p.path == wrap for p in comp.placements)
    img = r.render(comp)
    assert near(px(img, 200, 10), (0, 200, 0))      # transparent corner of the logo shows the wrap
    assert near(px(img, 480, 192), (255, 200, 0))   # logo itself
    # Opaque artwork still cleans up layers it fully hides.
    comp.place(red, 1)
    assert not any(p.path == wrap for p in comp.placements)


def test_letterboxed_image_counts_as_opaque(qapp, tmp_path):
    lib = MediaLibrary()
    comp = Composition(default_layout(), is_opaque=lib.is_opaque)
    wrap = solid(tmp_path / "wrap.png", 300, 100, (0, 200, 0))
    logo = logo_with_alpha(tmp_path / "logo.png")
    comp.place(wrap, 0, 2)
    for z in range(3):
        comp.place(logo, z, fit=FIT_FIT)
    assert not any(p.path == wrap for p in comp.placements)


# --- Medium: zone controls could affect the entire wrap -------------------------
def _wrap_window(window, tmp_path):
    wrap = halves(tmp_path / "wrap.png", 960, 384)
    window.comp.place(wrap, 0, 2)
    return wrap


def test_double_click_on_wrap_zone_changes_that_zone_only(qapp, window, tmp_path, monkeypatch):
    wrap = _wrap_window(window, tmp_path)
    red = solid(tmp_path / "red.png", 50, 50, (255, 0, 0))
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (red, "")))
    window.choose_image_for_zone(1)
    comp = window.comp
    assert comp.top(1).path == red and not comp.top(1).is_span
    assert comp.top(0).path == wrap and comp.top(2).path == wrap
    out = window.output_image()
    assert near(px(out, 10, 10), (255, 255, 255)) and near(px(out, 950, 10), (0, 0, 0))
    assert near(px(out, 480, 190), (255, 0, 0))


def test_delete_on_wrap_zone_removes_it_there_only(qapp, window, tmp_path):
    wrap = _wrap_window(window, tmp_path)
    messages = []
    window.canvas.statusMessage.connect(messages.append)
    window.canvas.select_zone(1)
    assert window.canvas.delete_in_zone(1) == "hidden"
    comp = window.comp
    assert comp.top(1) is None and comp.top(0).path == wrap and comp.top(2).path == wrap
    assert "only" in messages[-1] and "Front" in messages[-1]
    out = window.output_image()
    assert near(px(out, 480, 190), (0, 0, 0)) and near(px(out, 10, 10), (255, 255, 255))
    # the wrap keeps its geometry on the sides: left slice still white, right slice black
    assert near(px(out, 950, 10), (0, 0, 0))
    # restore puts it back
    comp.restore_zone(comp.hidden_span_index(1), 1)
    assert comp.top(1).path == wrap
    # removing from every zone removes the placement
    for z in range(3):
        window.canvas.delete_in_zone(z)
    assert not comp.placements


def test_wrap_menu_labels_say_whole_wrap(qapp, window, tmp_path):
    _wrap_window(window, tmp_path)
    texts = [a.text() for a in window.canvas.build_context_menu(0).actions()]
    assert "Flip whole wrap horizontally" in texts
    assert "Remove wrap from all 3 zones" in texts
    assert "Put another image or video on Left side only…" in texts
    assert "Remove the wrap from Left side only" in texts
    assert "Replace wrap image…" in texts
    assert "Flip horizontally" not in texts
    window.comp.place(solid(tmp_path / "r.png", 9, 9, (255, 0, 0)), 1)
    single = [a.text() for a in window.canvas.build_context_menu(1).actions()]
    assert "Flip horizontally" in single and "Replace image… (keeps fit and flip)" in single
    assert "Remove image (shows what's underneath)" in single


def test_layout_mirror_corrects_hardware_in_export_only(qapp, tmp_path):
    lay = BoothLayout("Mirrored", 960, 384, (Face("Left side", 0, 192, -90),
                                            Face("Front", 192, 576, 0),
                                            Face("Right side", 768, 192, 90, mirror=True)),
                      cabinet_w=192, cabinet_h=192)
    lib = MediaLibrary()
    comp = Composition(lay, is_opaque=lib.is_opaque)
    comp.place(halves(tmp_path / "h.png"), 2)
    r = Compositor(lib)
    design = r.render(comp)
    out = Compositor.to_output(design, lay)
    assert near(px(design, 770, 10), (255, 255, 255)) and near(px(design, 957, 10), (0, 0, 0))
    assert near(px(out, 770, 10), (0, 0, 0)) and near(px(out, 957, 10), (255, 255, 255))
    assert px(out, 400, 10) == px(design, 400, 10)  # other zones untouched


# --- Medium: new drops inherited the previous image's settings -------------------
def test_new_drop_uses_toolbar_setting_replace_keeps(qapp, window, tmp_path, monkeypatch):
    comp = window.comp
    a = solid(tmp_path / "a.png", 64, 32, (255, 0, 0))
    b = solid(tmp_path / "b.png", 64, 32, (0, 0, 255))
    c = solid(tmp_path / "c.png", 64, 32, (0, 255, 0))
    comp.place(a, 1, fit=FIT_FIT)
    comp.set_flip(comp.top_index(1), True)
    window.fit_combo.setCurrentIndex(window.fit_combo.findData(FIT_STRETCH))
    window.place_in_selected(b)  # bucket double-click on selected zone (Front)
    assert comp.top(1).path == b and comp.top(1).fit == FIT_STRETCH and not comp.top(1).flip_h
    comp.set_fit(comp.top_index(1), FIT_FIT)
    comp.set_flip(comp.top_index(1), True)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(lambda *a, **k: (c, "")))
    window.replace_placement_image(comp.top_index(1))  # explicit Replace keeps them
    assert comp.top(1).path == c and comp.top(1).fit == FIT_FIT and comp.top(1).flip_h


# --- Medium: embedded colour profiles were ignored --------------------------------
def test_display_p3_converted_to_srgb(qapp, tmp_path):
    rgb = (120, 160, 90)
    img = QImage(8, 8, QImage.Format_ARGB32)
    img.fill(QColor(*rgb))
    img.setColorSpace(QColorSpace(QColorSpace.DisplayP3))
    path = str(tmp_path / "p3.png")
    assert img.save(path)
    assert QImageReader(path).read().colorSpace() == QColorSpace(QColorSpace.DisplayP3)
    got = QColor(ImageSource(path).frame().pixel(4, 4))
    want = QColorSpace(QColorSpace.DisplayP3).transformationToColorSpace(
        QColorSpace(QColorSpace.SRgb)).map(QColor(*rgb))
    assert near((got.red(), got.green(), got.blue()), (want.red(), want.green(), want.blue()), tol=4)
    assert abs(got.red() - rgb[0]) > 5  # it really changed
    # untagged files pass through untouched
    plain = solid(tmp_path / "plain.png", 8, 8, rgb)
    q = QColor(ImageSource(plain).frame().pixel(4, 4))
    assert (q.red(), q.green(), q.blue()) == rgb


# --- Lower: malformed layouts.json blocked startup ------------------------------
BAD_LAYOUT_FILES = [
    b"{not json",
    b"\xff\xfe\x00garbage",
    b'{"layouts": 5}',
    b'{"layouts": ["oops"]}',
    b"[1, 2]",
    b'{"layouts": [{"name": "x"}]}',
    b'{"layouts": [{"name": "x", "height": 0, "zones": [{"width": 10}]}]}',
    b'{"layouts": [{"name": "x", "height": 384, "zones": [{"width": "192"}]}]}',
    b'{"layouts": [{"name": "x", "height": 384, "zones": [{"width": 100, "mirror": "yes"}]}]}',
    b'{"layouts": [{"name": "x", "height": 384, "cabinet": 5, "zones": [{"width": 100}]}]}',
]


@pytest.mark.parametrize("content", BAD_LAYOUT_FILES)
def test_malformed_layouts_fall_back_to_builtin(tmp_path, monkeypatch, content):
    path = tmp_path / "layouts.json"
    path.write_bytes(content)
    monkeypatch.setattr(layout_mod, "layout_file_candidates", lambda: [str(path)])
    layouts, warnings = load_layouts()
    assert layouts[0] == default_layout()
    assert warnings


def test_valid_custom_layout_with_mirror_loads(tmp_path, monkeypatch):
    path = tmp_path / "layouts.json"
    path.write_text(json.dumps({"layouts": [{"name": "DJ Booth", "width": 960, "height": 384,
                                              "zones": [{"name": "L", "width": 192, "facing": -90},
                                                        {"name": "F", "width": 576},
                                                        {"name": "R", "width": 192, "facing": 90,
                                                         "mirror": True}]}]}))
    monkeypatch.setattr(layout_mod, "layout_file_candidates", lambda: [str(path)])
    layouts, warnings = load_layouts()
    assert not warnings
    booth = next(l for l in layouts if l.name == "DJ Booth")
    assert booth.mirrored_faces == [2]


# --- Lower: source cache was capped by count, not memory -------------------------
def test_large_photos_decoded_small_and_cache_budgeted(qapp, tmp_path):
    big = QImage(6000, 4000, QImage.Format_RGB32)  # 24 MP
    big.fill(QColor(30, 60, 90))
    path = str(tmp_path / "big.jpg")
    assert big.save(path, "JPG", 80)
    del big
    src = ImageSource(path)
    assert max(src.size().width(), src.size().height()) <= 2048
    assert src.nbytes <= 2048 * 1366 * 4  # ~11 MB, not 96 MB
    paths = []
    for i in range(5):
        img = QImage(3000, 2000, QImage.Format_RGB32)
        img.fill(QColor(i * 40, 0, 0))
        p = str(tmp_path / f"p{i}.jpg")
        img.save(p, "JPG", 80)
        paths.append(p)
    lib = MediaLibrary(budget_bytes=30 * 1024 * 1024)
    for p in paths:
        assert lib.get(p) is not None
    assert lib.cached_bytes <= 30 * 1024 * 1024
    assert len(lib) < 5
    assert lib.get(paths[-1]) is not None
