"""Photo carousel (booth/carousel.py and its Batch page tool)."""
import math
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from booth import carousel as C
from booth import layout as L
from conftest import wait_for

av = pytest.importorskip("av")

COLOURS = [(230, 30, 30), (30, 200, 40), (40, 60, 230), (240, 220, 30), (200, 40, 220), (30, 210, 220),
           (250, 140, 20), (120, 120, 120), (255, 255, 255), (90, 40, 10)]


# ------------------------------------------------------------------ helpers
def photos(folder: Path, count: int, size=(400, 300)) -> list[Path]:
    """Solid-colour photos named so file-name order is 1, 2, ... count."""
    folder.mkdir(parents=True, exist_ok=True)
    out = []
    for i in range(count):
        p = folder / f"IMG_{i + 1}.jpg"
        Image.new("RGB", size, COLOURS[i % len(COLOURS)]).save(p, quality=95)
        out.append(p)
    return out


def which_colour(rgb) -> int:
    """Index of the test colour closest to a picture's average."""
    mean = np.asarray(rgb, float).reshape(-1, 3).mean(axis=0)
    return int(np.argmin([np.abs(mean - c).sum() for c in COLOURS]))


def sides(img, layout: L.BoothLayout) -> list[int]:
    """Photo number (0-based) on each zone, in walking order."""
    a = np.asarray(img)
    out = []
    for i in C.walk_order(layout):
        z = layout.zones[i]
        x0 = z.x % layout.width
        out.append(which_colour(a[z.y + 8:z.y + z.height - 8, x0 + 8:min(layout.width, x0 + z.width) - 8]))
    return out


def video_frames(path):
    c = av.open(str(path))
    try:
        s = c.streams.video[0]
        frames = [f.to_ndarray(format="rgb24") for f in c.decode(s)]
        return frames, s.average_rate
    finally:
        c.close()


def opts(**kw):
    kw.setdefault("order", "name")
    return C.Options(**kw)


# ----------------------------------------------------------------- the walk
def test_walk_order_and_directions_for_every_layout():
    col, booth, corner, halves = (L.column_layout(), L.default_layout(), L.corner_layout(),
                                  L.corner_halves_layout())
    assert [col.zones[s.zone].name for s in C.slots(col)] == ["Side 1", "Side 2", "Side 3", "Side 4"]
    assert {s.move for s in C.slots(col)} == {"right"}
    assert [col.zones[s.zone].name for s in C.slots(col, reverse=True)] == ["Side 4", "Side 3", "Side 2", "Side 1"]
    assert {s.move for s in C.slots(col, reverse=True)} == {"left"}
    assert [booth.zones[s.zone].name for s in C.slots(booth)] == ["Left side", "Front", "Right side"]
    assert [s.move for s in C.slots(corner)] == ["right", "right"]
    snake = C.slots(halves, path="snake")                    # along the top, down, back along the bottom
    assert [halves.zones[s.zone].name for s in snake] == ["Side 1 top", "Side 2 top", "Side 2 bottom",
                                                         "Side 1 bottom"]
    assert [s.move for s in snake] == ["right", "right", "down", "left"]
    assert C.walk(col, "together") == C.walk(col, "snake") == [C.slots(col)]   # paths only matter with rows
    pairs = L.column_pairs_layout(1)                         # "Sides 4+1" wraps round the seam
    wrap = C.slots(pairs)[1]
    assert wrap.pieces == ((960, 0, 320, 960, 0), (0, 0, 320, 960, 320))
    assert [s.move for s in C.slots(pairs)] == ["right", "right"]
    assert [s.move for s in C.slots(pairs, reverse=True)] == ["left", "left"]


def lanes(layout, path, reverse=False):
    return [[(layout.zones[s.zone].name, s.move) for s in lane] for lane in C.walk(layout, path, reverse)]


def test_corner_halves_paths():
    h = L.corner_halves_layout()
    assert lanes(h, "rows_bottom") == [[("Side 1 bottom", "right"), ("Side 2 bottom", "right"),
                                        ("Side 1 top", "right"), ("Side 2 top", "right")]]      # the default
    assert C.Options().path == "rows_bottom"
    assert lanes(h, "rows_bottom", reverse=True) == [[("Side 2 top", "left"), ("Side 1 top", "left"),
                                                      ("Side 2 bottom", "left"), ("Side 1 bottom", "left")]]
    assert lanes(h, "rows_top") == [[("Side 1 top", "right"), ("Side 2 top", "right"),
                                     ("Side 1 bottom", "right"), ("Side 2 bottom", "right")]]
    assert lanes(h, "columns") == [[("Side 1 bottom", "up"), ("Side 1 top", "up"),
                                    ("Side 2 bottom", "up"), ("Side 2 top", "up")]]
    assert lanes(h, "together") == [[("Side 1 top", "right"), ("Side 2 top", "right")],
                                    [("Side 1 bottom", "right"), ("Side 2 bottom", "right")]]
    assert lanes(h, "opposite") == [[("Side 1 top", "right"), ("Side 2 top", "right")],
                                    [("Side 2 bottom", "left"), ("Side 1 bottom", "left")]]
    assert lanes(h, "opposite", reverse=True) == [[("Side 2 top", "left"), ("Side 1 top", "left")],
                                                  [("Side 1 bottom", "right"), ("Side 2 bottom", "right")]]
    assert C.direction_labels(h) == ("Side 1 bottom → Side 2 top", "Side 2 top → Side 1 bottom")
    assert C.direction_labels(h, "together") == ("Left to right", "Right to left")
    assert C.has_rows(h) and not C.has_rows(L.column_layout())


def test_lanes_move_photos_side_by_side():
    for P in (8, 9):                                          # even: each photo stays in one row
        k_max = C.steps(P, 2)
        assert k_max == (4 if P == 8 else 9)
        for k in range(k_max):
            on = [C.photo_at(k, j, P, lane, 2) for lane in (0, 1) for j in (0, 1)]
            assert len(set(on)) == 4                          # never the same photo twice at once
            for lane in (0, 1):                               # each photo moves one slot along its row
                assert C.photo_at(k + 1, 1, P, lane, 2) == C.photo_at(k, 0, P, lane, 2)
            assert C.photo_at(k + k_max, 0, P, 0, 2) == C.photo_at(k, 0, P, 0, 2)    # and the loop closes
        shown = {C.photo_at(k, 0, P, lane, 2) for k in range(k_max) for lane in (0, 1)}
        assert shown == set(range(P))                         # every photo gets its turn
    h = L.corner_halves_layout()
    assert C.describe(10, h, opts(mode="walk", path="together")) == (
        "10 photos → 5 images; 2 photos move at once, one per row.")
    assert C.plan_counts(10, h, opts(mode="video", path="together", hold=1, transition_time=1)) == (300, 10.0)


def test_every_photo_visits_every_side_once():
    for P, n in [(4, 4), (7, 4), (12, 3), (5, 2)]:
        seen = {p: [] for p in range(P)}
        for k in range(P):
            on = [C.photo_at(k, j, P) for j in range(n)]
            assert len(set(on)) == n                          # never the same photo twice at once
            for j, p in enumerate(on):
                seen[p].append((k, j))
        for p, visits in seen.items():                        # side 1 at step p, side 2 at step p+1, ...
            assert sorted(visits) == sorted(((p + j) % P, j) for j in range(n))
        assert [C.photo_at(k + 1, j + 1, P) for j in range(n - 1) for k in range(P)] == \
            [C.photo_at(k, j, P) for j in range(n - 1) for k in range(P)]          # each moves on one side


def test_dealing_uses_each_photo_once():
    used = [C.dealt(g, j, 10, 4) for g in range(math.ceil(10 / 4)) for j in range(4)]
    assert used[:10] == list(range(10)) and used[10:] == [0, 1]   # the last image tops up from the start


def test_describe_and_needs():
    col = L.column_layout()
    assert C.describe(41, col, opts(mode="video")) == (
        "41 photos → one 2:32 video that loops; each photo visits all 4 sides (3 s still + 0.7 s slide).")
    assert C.describe(41, col, opts(mode="walk")) == "41 photos → 41 images; each photo visits all 4 sides."
    assert C.describe(41, col, opts(mode="deal")) == (
        "41 photos → 11 images, one photo per side. The last image reuses photos from the start.")
    assert C.describe(3, col, opts()) == "Needs at least 4 photos for Column (4 sides) (one per side)."
    assert C.needs(col, opts(mode="deal")) == 1
    assert "4 zones" in C.describe(8, L.corner_halves_layout(), opts(mode="walk"))
    assert C.plan_counts(10, col, opts(mode="video", hold=1, transition_time=0.5, fps=60)) == (900, 15.0)


# ----------------------------------------------------------------- photos
def test_order(tmp_path):
    files = photos(tmp_path, 10)
    by_name = C.order_photos(files, "name")
    assert [p.name for p in by_name[:3]] == ["IMG_1.jpg", "IMG_2.jpg", "IMG_3.jpg"]   # 2 before 10
    assert by_name[-1].name == "IMG_10.jpg"
    a, b = C.order_photos(files, "shuffle", seed=1), C.order_photos(files, "shuffle", seed=1)
    assert a == b and a != by_name and sorted(a) == sorted(files)
    assert len({tuple(C.order_photos(files, "shuffle")) for _ in range(5)}) > 1     # new order each run
    for i, p in enumerate(files):                                                   # taken newest-first
        img = Image.open(p)
        exif = Image.Exif()
        exif.get_ifd(0x8769)[0x9003] = f"2026:05:{30 - i:02d} 12:00:00"
        img.save(p, exif=exif.tobytes(), quality=95)
    assert [p.name for p in C.order_photos(files, "date")][:2] == ["IMG_10.jpg", "IMG_9.jpg"]


def test_photos_are_upright_srgb_and_stretched(tmp_path):
    img = Image.new("RGB", (400, 200), (20, 20, 200))
    img.paste((240, 20, 20), (0, 0, 100, 50))                 # red block top-left as stored
    exif = Image.Exif()
    exif[0x0112] = 6                                          # phone held upright: turn 90° clockwise
    img.save(tmp_path / "phone.jpg", exif=exif.tobytes(), quality=95)
    out = C.load_photo(tmp_path / "phone.jpg", {(100, 300), (60, 60)})
    a = out[(100, 300)]
    assert a.shape == (300, 100, 3) and out[(60, 60)].shape == (60, 60, 3)        # stretched to fill
    assert a[10, 90, 0] > 200 and a[290, 10, 0] < 80          # red now top-right
    rgba = Image.new("RGBA", (50, 50), (255, 255, 255, 0))
    rgba.paste((0, 255, 0, 255), (0, 0, 25, 50))
    rgba.save(tmp_path / "logo.png")
    a = C.load_photo(tmp_path / "logo.png", {(50, 50)})[(50, 50)]
    assert tuple(a[25, 10]) == (0, 255, 0) and tuple(a[25, 40]) == (0, 0, 0)        # see-through shows black
    Image.new("CMYK", (40, 40), (0, 255, 255, 0)).save(tmp_path / "print.jpg")
    assert C.load_photo(tmp_path / "print.jpg", {(20, 20)})[(20, 20)][10, 10, 0] > 180


def test_only_photos_in_use_stay_in_memory(tmp_path):
    files = photos(tmp_path, 8)
    loader = C.Photos(files, {(32, 96)}, workers=2)
    try:
        loader.want(range(8))
        assert loader.get(5, (32, 96)).shape == (96, 32, 3)
        loader.keep({4, 5, 6})
        assert set(loader._futures) <= {4, 5, 6}
    finally:
        loader.close()


def test_big_jpegs_decode_reduced(tmp_path, monkeypatch):
    Image.new("RGB", (4000, 3000), (10, 120, 200)).save(tmp_path / "big.jpg")
    seen = []
    real = Image.Image.resize
    monkeypatch.setattr(Image.Image, "resize", lambda self, *a, **k: seen.append(self.size) or real(self, *a, **k))
    C.load_photo(tmp_path / "big.jpg", {(320, 960)})
    assert seen and seen[0][0] <= 2000                       # JPEG draft: not decoded at full size


# ----------------------------------------------------------------- pictures
def test_canvas_places_wrapping_zones_and_mirrors_faces():
    pairs = L.column_pairs_layout(1)
    sl = C.slots(pairs)
    pics = [np.full((960, 640, 3), 50, np.uint8), np.zeros((960, 640, 3), np.uint8)]
    pics[1][:, :320] = 200                                    # left half of "Sides 4+1" is side 4
    out = C.Canvas(pairs, sl).compose(pics)
    assert out[5, 1000, 0] == 200 and out[5, 100, 0] == 0 and out[5, 500, 0] == 50
    mirrored = L.layout_from_dict({"name": "M", "height": 20, "faces": [
        {"name": "A", "width": 40}, {"name": "B", "width": 40, "mirror": True}]})
    pic = np.zeros((20, 40, 3), np.uint8)
    pic[:, :10] = 255                                         # mark on the left of each face
    out = C.Canvas(mirrored, C.slots(mirrored)).compose([pic, pic])
    assert out[5, 2, 0] == 255 and out[5, 78, 0] == 255 and out[5, 42, 0] == 0     # face B flipped


def test_slide_and_crossfade():
    old, new = np.zeros((10, 20, 3), np.uint8), np.full((10, 20, 3), 200, np.uint8)
    assert (C.between(old, new, 0, "slide", "right") == old).all()
    assert (C.between(old, new, 1, "slide", "right") == new).all()
    half = C.between(old, new, 0.5, "slide", "right")
    assert (half[:, :10] == 200).all() and (half[:, 10:] == 0).all()   # new comes in from the left
    left = C.between(old, new, 0.25, "slide", "left")
    assert (left[:, 15:] == 200).all() and (left[:, :15] == 0).all()
    down = C.between(old, new, 0.3, "slide", "down")
    assert (down[:3] == 200).all() and (down[3:] == 0).all()
    up = C.between(old, new, 0.3, "slide", "up")
    assert (up[-3:] == 200).all() and (up[:-3] == 0).all()
    assert (C.between(old, new, 0.5, "crossfade", "right") == 100).all()
    assert C.ease(0) == 0 and C.ease(1) == 1 and C.ease(0.5) == 0.5 and C.ease(0.1) < 0.1


# ----------------------------------------------------------------- output
def test_walk_images(tmp_path, monkeypatch):
    col = L.column_layout()
    files = photos(tmp_path / "in", 6)
    res = C.make(files, col, opts(mode="walk"), tmp_path / "out")
    folder = tmp_path / "out" / "Column (4 sides) carousel"
    names = sorted(p.name for p in folder.iterdir())
    assert names == [f"Column (4 sides) carousel {k:03d}.jpg" for k in range(1, 7)]
    assert res.outputs == [folder / n for n in names] and not res.errors
    for k, name in enumerate(names):                      # image k: photo k on side 1, k-1 on side 2 ...
        assert sides(Image.open(folder / name), col) == [(k - j) % 6 for j in range(4)]
    assert not list((tmp_path / "out").glob("*.part"))
    binned = []
    monkeypatch.setattr(C, "discard", lambda p: binned.append(p.name) or p.unlink() or True)
    (folder / "my notes.txt").write_text("keep me")
    C.make(files[:4], col, opts(mode="walk", reverse=True), tmp_path / "out")
    assert sorted(binned) == names                         # last run's images go to the bin...
    assert sorted(p.name for p in folder.iterdir()) == [f"Column (4 sides) carousel {k:03d}.jpg"
                                                       for k in range(1, 5)] + ["my notes.txt"]
    first = Image.open(folder / "Column (4 sides) carousel 001.jpg")
    assert sides(first, col) == [1, 2, 3, 0]               # ...and reversed: newest photo on side 4


def test_deal_images(tmp_path):
    booth = L.default_layout()
    files = photos(tmp_path / "in", 7)
    res = C.make(files, booth, opts(mode="deal"), tmp_path / "out")
    assert [p.name for p in res.outputs] == [f"DJ Booth one per side {k:03d}.jpg" for k in (1, 2, 3)]
    got = [sides(Image.open(p), booth) for p in res.outputs]
    assert got == [[0, 1, 2], [3, 4, 5], [6, 0, 1]]
    assert Image.open(res.outputs[0]).size == (960, 384)
    assert "dealt onto DJ Booth: Left side → Front → Right side" in res.notes[0]


def test_video_loops_and_slides(tmp_path):
    col = L.column_layout()
    files = photos(tmp_path / "in", 5)
    o = opts(mode="video", hold=0.5, transition_time=0.4, fps=30)
    seen = []
    res = C.make(files, col, o, tmp_path / "out", preview=seen.append)
    assert [p.name for p in res.outputs] == ["Column (4 sides) carousel.mp4"]
    frames, rate = video_frames(res.outputs[0])
    assert rate == 30 and len(frames) == 5 * (15 + 12) and frames[0].shape == (960, 1280, 3)
    for k in range(5):
        assert sides(frames[k * 27 + 7], col) == [(k - j) % 5 for j in range(4)]       # held steps
    mid = frames[15 + 6]                                       # halfway through the first slide
    side1 = mid[100:860, 8:312]
    assert which_colour(side1[:, :130]) == 1 and which_colour(side1[:, 180:]) == 0     # photo 2 pushes in
    last = frames[-1]                                          # end of the loop runs into the first frame
    assert sides(last, col) == [0, 4, 3, 2]                # = the first frame, so the loop is seamless
    assert seen and seen[0].shape == (960, 1280, 3)
    assert not list((tmp_path / "out").glob("*.part"))
    fade = C.make(files, col, opts(mode="video", transition="crossfade", hold=0.2, transition_time=0.2,
                                   fps=30), tmp_path / "fade")
    frames, _ = video_frames(fade.outputs[0])
    blend = frames[6 + 3][480, 160].astype(int)                # side 1 between photo 1 (red) and 2 (green)
    assert 60 < blend[0] < 200 and 60 < blend[1] < 180


def test_corner_halves_video_slides_left_to_right(tmp_path):
    h = L.corner_halves_layout()
    files = photos(tmp_path / "in", 6)
    res = C.make(files, h, opts(mode="video", hold=0.3, transition_time=0.5, fps=30), tmp_path / "out")
    frames, _ = video_frames(res.outputs[0])
    assert len(frames) == 6 * (9 + 15)
    walk = C.walk_order(h)                                     # side 1 bottom, side 2 bottom, side 1 top, side 2 top
    held = np.asarray(frames[4])

    def on(frame, name):
        z = next(z for z in h.zones if z.name == name)
        return frame[z.y + 40:z.y + z.height - 40, z.x + 20:z.x + z.width - 20]
    names = [h.zones[i].name for i in walk]
    assert [which_colour(on(held, n)) for n in names] == [0, 5, 4, 3]
    mid = frames[9 + 7]                                        # halfway through the first slide
    top_left = on(mid, "Side 1 top")
    assert which_colour(top_left[:, :100]) == 5               # photo 6 comes in from the left edge...
    assert which_colour(top_left[:, -100:]) == 4               # ...pushing photo 5 out to the right
    bottom_right = on(mid, "Side 2 bottom")
    assert which_colour(bottom_right[:, :100]) == 0 and which_colour(bottom_right[:, -100:]) == 5
    together = C.make(files, h, opts(mode="video", path="together", hold=0.3, transition_time=0.5, fps=30),
                      tmp_path / "together")
    frames, _ = video_frames(together.outputs[0])
    assert len(frames) == 3 * (9 + 15)                         # 6 photos, two at a time
    held = frames[4]
    assert [which_colour(on(held, n)) for n in ("Side 1 top", "Side 2 top", "Side 1 bottom", "Side 2 bottom")] \
        == [0, 4, 1, 5]


def test_needs_enough_photos_and_bad_files(tmp_path):
    col = L.column_layout()
    files = photos(tmp_path / "in", 3)
    with pytest.raises(C.CarouselError, match="at least 4 photos"):
        C.make(files, col, opts(mode="walk"), tmp_path / "out")
    assert C.make(files, col, opts(mode="deal"), tmp_path / "out").outputs   # dealing works with any number
    broken = tmp_path / "in" / "IMG_9.jpg"
    broken.write_bytes(b"\xff\xd8 not really a jpeg")
    res = C.make(files + [broken], col, opts(mode="walk"), tmp_path / "out2")
    assert len(res.outputs) == 4 and len(res.errors) == 1 and "IMG_9.jpg" in res.errors[0]


def test_stop_keeps_the_last_result(tmp_path):
    col = L.column_layout()
    files = photos(tmp_path / "in", 6)
    first = C.make(files, col, opts(mode="video", hold=0.2, transition_time=0.2), tmp_path / "out")
    before = first.outputs[0].read_bytes()
    calls = []
    for when in (45, 65):              # during a still, during a slide (after the encoder has written)
        calls.clear()
        res = C.make(files, col, opts(mode="video", hold=2, transition_time=0.5), tmp_path / "out",
                     cancel=lambda: calls.append(1) or len(calls) > when)
        assert res.stopped and not res.outputs
        assert first.outputs[0].read_bytes() == before and not list((tmp_path / "out").glob("*.part"))
    calls.clear()
    res = C.make(files, col, opts(mode="walk"), tmp_path / "out", cancel=lambda: calls.append(1) or len(calls) > 2)
    assert res.stopped and not (tmp_path / "out" / "Column (4 sides) carousel").exists()
    assert not [p for p in (tmp_path / "out").iterdir() if p.name.endswith(".part")]


def test_odd_sized_layout_explains_video(tmp_path):
    odd = L.layout_from_dict({"name": "Odd", "height": 101, "faces": [{"name": "A", "width": 51}]})
    files = photos(tmp_path / "in", 2)
    with pytest.raises(Exception, match="even width and height"):
        C.make(files, odd, opts(mode="video"), tmp_path / "out")
    assert C.make(files, odd, opts(mode="walk"), tmp_path / "out").outputs        # stills are fine


def test_safe_names():
    assert C.safe_name("Corner, top/bottom halves") == "Corner, top-bottom halves"
    assert C.safe_name('a:b*c?"d<e>|') == "a-b-c--d-e--"
    assert C.output_names(L.corner_halves_layout(), opts(mode="deal")) == (
        "Corner, top-bottom halves one per side", "Corner, top-bottom halves one per side")


# --------------------------------------------------------------- the page
@pytest.fixture
def window(qapp, tmp_path):
    """The app with every built-in layout (the shared fixture has only the booth)."""
    from PySide6.QtCore import QSettings
    from booth.mainwindow import MainWindow
    from conftest import pump
    win = MainWindow(L.builtin_layouts(), [], None, settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    win.resize(1500, 900)
    win.show()
    pump(qapp, 0.05)
    yield win
    win.batch.shutdown()
    win.close()
    win.deleteLater()
    pump(qapp, 0.02)


def test_carousel_page(qapp, window, tmp_path):
    src = tmp_path / "gala"
    photos(src, 5)
    window.open_batch_for(str(src), "carousel")
    p = window.batch.carousel
    assert window.on_batch and window.batch.stack.currentWidget() is p
    assert p.layout_box.currentData() == "Column (4 sides)"          # the column first
    assert p.order_box.currentData() == "shuffle" and p.mode_box.currentData() == "video"
    assert p.transition_box.currentData() == "slide"
    assert (p.hold_spin.value(), p.trans_spin.value(), p.fps_box.currentData()) == (3.0, 0.7, 30)
    assert "5 photos" in p.count_label.text() and "0:18 video" in p.summary.text()
    assert [p.direction_box.itemText(i) for i in range(2)] == ["Side 1 → Side 4", "Side 4 → Side 1"]
    assert p.path_box.isHidden()                                    # the column has no rows
    p.layout_box.setCurrentIndex(p.layout_box.findData("Corner, top/bottom halves"))
    assert not p.path_box.isHidden() and p.path_box.currentData() == "rows_bottom"
    assert p.direction_box.itemText(0) == "Side 1 bottom → Side 2 top"
    p.path_box.setCurrentIndex(p.path_box.findData("together"))
    assert p.direction_box.itemText(0) == "Left to right" and "2 photos move at once" in p.summary.text()
    assert window.settings.value("batch/carousel/path") == "together" and p.options().path == "together"
    p.path_box.setCurrentIndex(p.path_box.findData("rows_bottom"))
    p.layout_box.setCurrentIndex(p.layout_box.findData("Column (4 sides)"))
    p.mode_box.setCurrentIndex(p.mode_box.findData("walk"))
    assert p.transition_box.isHidden() and p.hold_spin.isHidden()
    assert p.summary.text() == "5 photos → 5 images; each photo visits all 4 sides."
    p.order_box.setCurrentIndex(p.order_box.findData("name"))
    assert window.settings.value("batch/carousel/mode") == "walk"
    p.start()
    assert p.busy and not p.layout_box.isEnabled() and not p.start_btn.isEnabled()
    assert wait_for(qapp, lambda: not p.busy, timeout=60)
    out = src / "carousel" / "Column (4 sides) carousel"
    assert len(list(out.glob("*.jpg"))) == 5
    assert p.status.text().startswith("Done: 5 files") and not p.preview.image().isNull()
    assert p._open_target == out and p.bucket_out_btn.isEnabled()
    assert "5 photos in file-name order, moving Column (4 sides)" in p.log.toPlainText()
    p.layout_box.setCurrentIndex(p.layout_box.findData("__all__"))
    p.mode_box.setCurrentIndex(p.mode_box.findData("deal"))
    assert p.direction_box.itemText(1) == "Reverse" and p.summary.text().count("\n") == 3
    p.start()
    assert wait_for(qapp, lambda: not p.busy, timeout=60)
    made = sorted(d.name for d in (src / "carousel").iterdir() if d.is_dir())
    assert made == ["Column (4 sides) carousel", "Column (4 sides) one per side", "Corner (2 sides) one per side",
                    "Corner, top-bottom halves one per side", "DJ Booth one per side"]
    assert p._open_target == src / "carousel"


def test_carousel_page_stop_and_refusals(qapp, window, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    told = []
    monkeypatch.setattr(QMessageBox, "information", staticmethod(lambda *a: told.append(a[2])))
    src = tmp_path / "few"
    photos(src, 2)
    p = window.batch.carousel
    p.set_folder(str(src))
    p.mode_box.setCurrentIndex(p.mode_box.findData("video"))
    p.start()
    assert not p.busy and told[-1] == "Needs at least 4 photos for Column (4 sides) (one per side)."
    photos(src, 6)
    p.set_folder(str(tmp_path))
    p.set_folder(str(src))
    p.hold_spin.setValue(20)
    p.start()
    assert wait_for(qapp, lambda: p.progress.value() > 0, timeout=60)
    p.stop()
    assert not p.busy and p.start_btn.isEnabled() and "Stopped" in p.status.text()
    window.batch.shutdown()
    assert not list((src / "carousel").glob("*.part")) and not list((src / "carousel").glob("*.mp4"))
