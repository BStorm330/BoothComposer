"""Layout, model and compositor basics."""
import os

from PySide6.QtGui import QColor

from booth.compositor import Compositor
from booth.layout import default_layout, layout_from_dict, layout_to_dict
from booth.media import MediaLibrary, is_supported
from booth.model import FIT_FILL, FIT_FIT, Composition
from conftest import halves, near, px, solid


def make(tmp_path):
    lib = MediaLibrary()
    comp = Composition(default_layout(), is_opaque=lib.is_opaque)
    files = {
        "red": solid(tmp_path / "red.png", 64, 64, (255, 0, 0)),
        "green": solid(tmp_path / "green.png", 64, 64, (0, 255, 0)),
        "blue": solid(tmp_path / "blue.png", 64, 64, (0, 0, 255)),
        "halves": halves(tmp_path / "halves.png"),
    }
    return comp, Compositor(lib), files


def test_layout_geometry():
    lay = default_layout()
    assert (lay.width, lay.height) == (960, 384)
    assert [(z.x, z.width) for z in lay.zones] == [(0, 192), (192, 576), (768, 192)]
    assert lay.zone_at_x(191) == 0 and lay.zone_at_x(192) == 1 and lay.zone_at_x(768) == 2
    assert layout_from_dict(layout_to_dict(lay)) == lay
    assert is_supported("a.PNG") and is_supported("b.jpeg") and not is_supported("c.txt")


def test_zone_boundaries_are_pixel_exact(qapp, tmp_path):
    comp, r, f = make(tmp_path)
    comp.place_many([f["red"], f["green"], f["blue"]], 0)
    img = r.render(comp)
    for x, col in [(0, (255, 0, 0)), (191, (255, 0, 0)), (192, (0, 255, 0)), (767, (0, 255, 0)),
                   (768, (0, 0, 255)), (959, (0, 0, 255))]:
        for y in (0, 383):
            assert near(px(img, x, y), col), (x, y)


def test_fit_modes_and_flip(qapp, tmp_path):
    comp, r, f = make(tmp_path)
    comp.place(f["halves"], 1)
    i = comp.top_index(1)
    img = r.render(comp)
    assert near(px(img, 200, 100), (255, 255, 255)) and near(px(img, 760, 100), (0, 0, 0))
    comp.set_flip(i, True)
    img = r.render(comp)
    assert near(px(img, 200, 100), (0, 0, 0)) and near(px(img, 760, 100), (255, 255, 255))
    comp.set_flip(i, False)
    comp.set_fit(i, FIT_FIT)
    comp.set_background(QColor(10, 20, 30))
    img = r.render(comp)  # 2:1 in 576x384 -> 48 px bars top and bottom
    assert near(px(img, 480, 10), (10, 20, 30)) and near(px(img, 480, 373), (10, 20, 30))
    comp.set_fit(i, FIT_FILL)
    img = r.render(comp)
    assert near(px(img, 300, 2), (255, 255, 255)) and near(px(img, 700, 381), (0, 0, 0))


def test_wrap_layering_undo(qapp, tmp_path):
    comp, r, f = make(tmp_path)
    comp.place(f["red"], 1)
    comp.place(f["halves"], 0, 2)
    assert len(comp.placements) == 1  # opaque wrap hides the old front image
    comp.place(f["green"], 1)
    img = r.render(comp)
    assert near(px(img, 10, 10), (255, 255, 255)) and near(px(img, 500, 10), (0, 255, 0)) \
        and near(px(img, 950, 10), (0, 0, 0))
    comp.undo()
    assert len(comp.placements) == 1
    comp.redo()
    assert len(comp.placements) == 2


def test_move_swap_copy_and_spans(qapp, tmp_path):
    comp, r, f = make(tmp_path)
    comp.place(f["red"], 0)
    comp.place(f["blue"], 2)
    assert comp.move_placement(comp.top_index(0), 2, 2) == "swap"
    assert comp.top(0).path == f["blue"] and comp.top(2).path == f["red"]
    assert comp.move_placement(comp.top_index(0), 1, 1) == "move"
    assert comp.top(0) is None and comp.top(1).path == f["blue"]
    assert comp.move_placement(comp.top_index(1), 0, 0, copy=True) == "copy"
    comp.clear_all()
    comp.place(f["red"], 0, 2)
    comp.set_span(comp.top_index(1), 1, 1)
    assert len(comp.placements) == 1 and comp.top(0) is None and comp.top(2) is None
    comp.clear_all()
    assert comp.place_many([f["red"], f["green"], f["blue"]], 1) == 2


def test_paths_stored_in_one_form(qapp, tmp_path):
    """Explorer drops arrive as forward-slash URLs on Windows; all sources must
    end up stored the same way (regression from the first Windows CI run)."""
    comp, r, f = make(tmp_path)
    forward = f["red"].replace(os.sep, "/").replace("/red.png", "/./red.png")  # also differs on Linux
    comp.place(forward, 0)
    comp.place_many([forward], 1)
    comp.place(f["red"], 2)
    assert comp.top(0).path == comp.top(1).path == comp.top(2).path == os.path.normpath(f["red"])
    comp.replace_path(comp.top_index(2), forward)
    assert comp.top(2).path == os.path.normpath(f["red"])


def test_missing_file_placeholder(qapp, tmp_path):
    comp, r, f = make(tmp_path)
    comp.place(str(tmp_path / "nope.png"), 1)
    assert r.missing_paths(comp) == [str(tmp_path / "nope.png")]
    assert px(r.render(comp), 480, 5)[0] > 50
