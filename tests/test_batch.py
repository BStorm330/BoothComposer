"""Batch page and the normalize tool (ported from image_formatter.py)."""
import hashlib
import os
import struct
import zlib
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QColorSpace
from PySide6.QtWidgets import QMessageBox

PIL = pytest.importorskip("PIL")
from PIL import Image  # noqa: E402

from booth import normalize as N  # noqa: E402
from booth.facedetect import RotationDetector, decide, turn  # noqa: E402
from conftest import pump, wait_for  # noqa: E402


# ------------------------------------------------------------------ helpers
def png16(path, w, h, rgb16, alpha16=None):
    """Write a 16-bit-per-channel PNG by hand (Pillow can't): 48-bit RGB or 64-bit RGBA."""
    ctype, px = (2, struct.pack(">3H", *rgb16)) if alpha16 is None else (6, struct.pack(">4H", *rgb16, alpha16))
    raw = b"".join(b"\0" + px * w for _ in range(h))

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    data = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, ctype, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))
    Path(path).write_bytes(data)
    return Path(path)


def bars(path, w=800, h=600, bar=100, colour=(200, 180, 50)):
    """Letterboxed picture: black bars top and bottom."""
    im = Image.new("RGB", (w, h), (0, 0, 0))
    im.paste(colour, (0, bar, w, h - bar))
    im.save(path)
    return Path(path)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def run(path, tmp_path, opts=None, accept=lambda s: (True, True), detector=None):
    files = N.gather(Path(path).parent)
    return N.process(Path(path), opts or N.Options(detect_rotation=False), tmp_path / "out",
                     N.shared_stems(files), detector, accept)


def p3_profile() -> bytes:
    return bytes(QColorSpace(QColorSpace.NamedColorSpace.DisplayP3).iccProfile().data())


class FakeDetector:
    """Stands in for the face model: suggests a turn for chosen file names."""
    def __init__(self, turns=None):
        self.turns = turns or {}
        self.error = None

    def load(self):
        return True

    def detect(self, img):
        deg = self.turns.get(img.info.get("_name"), None) if self.turns else None
        return (deg, 2) if deg else (None, 0)


@pytest.fixture()
def src(tmp_path):
    d = tmp_path / "in"
    d.mkdir()
    return d


# ---------------------------------------------------------------- fixes from the review
def test_48_and_64_bit_pngs_no_longer_slip_through(qapp, src, tmp_path):
    deep = png16(src / "deep48.png", 40, 20, (65535, 32896, 0))
    res = run(deep, tmp_path)
    assert res.changed and "Converted PNG 48-bit → PNG 24-bit" in res.actions
    assert N.file_depth(res.out, Image.open(res.out)) == (24, False)
    assert Image.open(res.out).getpixel((5, 5)) == (255, 128, 0)
    rgba = png16(src / "deep64.png", 40, 20, (0, 0, 65535), alpha16=65535)  # fully opaque
    res = run(rgba, tmp_path)
    assert res.out.suffix == ".png" and N.file_depth(res.out, Image.open(res.out)) == (24, False)
    assert "Saved at 24-bit (was 64-bit)" in res.actions


def test_16_bit_grey_is_scaled_not_clipped_to_white(qapp, src, tmp_path):
    Image.new("I;16", (32, 32), 32896).save(src / "grey16.tif")
    res = run(src / "grey16.tif", tmp_path)
    assert res.out.suffix == ".jpg"
    assert abs(Image.open(res.out).convert("L").getpixel((5, 5)) - 128) <= 2
    Image.new("I;16", (32, 32), 32896).save(src / "grey16.png")   # 16-bit grey PNG is fine as it is
    res = run(src / "grey16.png", tmp_path)
    assert not res.changed and sha(res.out) == sha(src / "grey16.png")


def test_display_p3_photos_are_converted_to_srgb(qapp, src, tmp_path):
    Image.new("RGB", (40, 30), (200, 60, 40)).save(src / "p3.jpg", quality=100, icc_profile=p3_profile())
    res = run(src / "p3.jpg", tmp_path)
    assert "Colours converted from Display P3 to sRGB" in res.actions
    out = Image.open(res.out)
    assert not out.info.get("icc_profile")
    expect = QColorSpace(QColorSpace.NamedColorSpace.DisplayP3).transformationToColorSpace(
        QColorSpace(QColorSpace.NamedColorSpace.SRgb)).map(QColor(200, 60, 40))
    got = out.getpixel((20, 15))
    assert all(abs(a - b) <= 4 for a, b in zip(got, (expect.red(), expect.green(), expect.blue()))), got
    # Without the option the colours are left alone (the original behaviour).
    res = run(src / "p3.jpg", tmp_path, N.Options(detect_rotation=False, to_srgb=False))
    assert not res.changed


def test_srgb_tagged_files_are_left_alone(qapp, src, tmp_path):
    from PIL import ImageCms
    srgb = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (40, 30), (200, 60, 40)).save(src / "s.jpg", quality=95, icc_profile=srgb)
    res = run(src / "s.jpg", tmp_path)
    assert not res.changed and sha(res.out) == sha(src / "s.jpg")


@pytest.mark.parametrize("name,make,ext,bits", [
    ("opaque.png", lambda p: Image.new("RGBA", (20, 20), (1, 2, 3, 255)).save(p), ".png", 24),
    ("see_through.png", lambda p: Image.new("RGBA", (20, 20), (1, 2, 3, 100)).save(p), ".bmp", 32),
    ("grey_alpha.png", lambda p: Image.new("LA", (20, 20), (128, 100)).save(p), ".bmp", 32),
    ("logo.gif", lambda p: Image.new("P", (20, 20), 0).save(p, transparency=0), ".bmp", 32),
])
def test_transparency_rules(qapp, src, tmp_path, name, make, ext, bits):
    make(src / name)
    res = run(src / name, tmp_path)
    assert res.out.suffix == ext
    assert N.file_depth(res.out, Image.open(res.out))[0] == bits


def test_other_conversions(qapp, src, tmp_path):
    Image.new("CMYK", (20, 10), (0, 255, 255, 0)).save(src / "cmyk.jpg", quality=95)
    res = run(src / "cmyk.jpg", tmp_path)
    assert "Converted CMYK JPEG → RGB JPEG" in res.actions and Image.open(res.out).mode == "RGB"
    Image.new("1", (16, 16), 1).save(src / "onebit.bmp")
    res = run(src / "onebit.bmp", tmp_path)
    assert res.out.name == "onebit.png" and "Converted BMP 1-bit → PNG 24-bit" in res.actions
    Image.new("L", (16, 16), 90).save(src / "grey.jpg")
    assert Image.open(run(src / "grey.jpg", tmp_path).out).mode == "RGB"   # JPEG must be RGB


def test_exif_rotation_is_baked(qapp, src, tmp_path):
    im = Image.new("RGB", (40, 20), (0, 0, 255))
    im.paste((255, 0, 0), (0, 0, 20, 20))
    exif = Image.Exif()
    exif[274] = 6  # rotate 90° clockwise to display
    im.save(src / "o6.jpg", exif=exif.tobytes(), quality=95)
    res = run(src / "o6.jpg", tmp_path)
    out = Image.open(res.out)
    assert "Applied EXIF rotation" in res.actions and out.size == (20, 40)
    assert out.getpixel((10, 5))[0] > 200 and out.getexif().get(274, 1) == 1


def test_heic_becomes_jpeg(qapp, src, tmp_path):
    if not N.HEIF_OK:
        pytest.skip("pillow-heif not installed")
    Image.new("RGB", (60, 40), (240, 120, 30)).save(src / "phone.heic", quality=90)
    res = run(src / "phone.heic", tmp_path)
    assert res.out.name == "phone.jpg" and "Converted HEIC/HEIF → JPEG" in res.actions


def test_downscale_rounds_and_fits():
    assert N.fit_size(8192, 4320) == (4096, 2160)
    assert N.fit_size(4100, 2161) == (4096, 2159)   # used to truncate to 2158
    assert N.fit_size(3000, 4000) == (1620, 2160)
    assert N.fit_size(1920, 1080) == (1920, 1080)


def test_originals_untouched_unchanged_copied_and_reruns_overwrite(qapp, src, tmp_path):
    Image.new("RGB", (30, 30), (0, 128, 0)).save(src / "fine.jpg", quality=90)
    Image.new("RGB", (30, 30), (0, 0, 128)).save(src / "photo.jpg", quality=90)
    Image.new("RGBA", (30, 30), (9, 9, 9, 50)).save(src / "photo.png")   # same name, different type
    before = {p.name: sha(p) for p in src.iterdir()}
    for _ in range(2):  # run twice: the second run overwrites, no "(1)" copies
        for p in N.gather(src):
            run(p, tmp_path)
    assert {p.name: sha(p) for p in src.iterdir()} == before
    names = sorted(p.name for p in (tmp_path / "out").iterdir())
    assert names == ["fine.jpg", "photo (jpg).jpg", "photo (png).bmp"]
    assert sha(tmp_path / "out" / "fine.jpg") == before["fine.jpg"]


def test_broken_files_are_reported(qapp, src, tmp_path):
    (src / "broken.png").write_bytes(b"not a png")
    res = run(src / "broken.png", tmp_path)
    assert res.error and "Could not open" in res.error


# ----------------------------------------------------------------- crop + rotation
def test_crop_box_follows_rotation(qapp, src):
    img = Image.open(bars(src / "b.png", 900, 600, 120))
    box = N.detect_black_border_crop(img)
    assert box == (0, 120, 900, 480)
    for deg in (90, 180, 270):
        redetected = N.detect_black_border_crop(turn(img, deg))
        mapped = N.rotate_box(box, deg, img.size)
        assert all(abs(a - b) <= 1 for a, b in zip(redetected, mapped)), (deg, redetected, mapped)


def test_rotation_rules():
    assert decide({0: 0.0, 90: 0.0, 180: 0.0, 270: 0.0}) is None          # no faces
    assert decide({0: 0.0, 90: 1.8, 180: 0.0, 270: 0.0}) == 90
    assert decide({0: 0.9, 90: 1.2, 180: 0.0, 270: 0.0}) is None          # not 50% better than upright
    assert decide({0: 0.9, 90: 1.4, 180: 0.0, 270: 0.0}) == 90
    assert decide({0: 1.9, 90: 0.9, 180: 0.0, 270: 0.0}) is None          # already upright


def test_face_model_ships_and_runs(qapp):
    pytest.importorskip("cv2")
    det = RotationDetector()
    assert det.load(), det.error
    assert det.detect(Image.new("RGB", (800, 600), (80, 80, 80))) == (None, 0)


def test_face_check_shrinks_before_turning(qapp, monkeypatch):
    pytest.importorskip("cv2")
    det = RotationDetector()
    assert det.load()
    seen = []
    monkeypatch.setattr(det, "_faces", lambda im: seen.append(im.size) or [])
    det.scores(Image.new("RGB", (6000, 4000)))
    assert seen == [(1024, 683), (683, 1024), (1024, 683), (683, 1024)]


def size_of(path):
    with Image.open(path) as im:  # closed again: Windows can't replace a file that's open
        return im.size


def test_approved_rotation_and_crop_are_applied_together(qapp, src, tmp_path):
    im = Image.new("RGB", (600, 800), (0, 0, 0))
    im.paste((10, 200, 30), (100, 0, 500, 800))   # pillarboxed portrait
    im.save(src / "side.png")
    det = FakeDetector()
    det.detect = lambda img: (90, 1)
    opts = N.Options()
    res = run(src / "side.png", tmp_path, opts, detector=det)
    assert not res.error and size_of(res.out) == (800, 400)   # turned to landscape, then the bars cropped
    assert "Rotated 90° clockwise (approved)" in res.actions
    res = run(src / "side.png", tmp_path, opts, detector=det, accept=lambda s: (False, True))
    assert not res.error and size_of(res.out) == (400, 800)   # crop only (and the rerun overwrote it)


# ---------------------------------------------------------------------- the page
def wait_idle(qapp, panel, timeout=30):
    return wait_for(qapp, lambda: not panel.busy, timeout=timeout)


def test_tabs_switch_pages_and_compose_shortcuts(qapp, window, tmp_path):
    from conftest import solid
    window.comp.place(solid(tmp_path / "a.png", 20, 20, (255, 0, 0)), 0)
    assert window.act_undo.isEnabled()
    window.page_tabs.button(1).click()
    assert window.on_batch and window.toolbar.isHidden()
    assert not any(a.isEnabled() for a in window._compose_actions)  # Space, Ctrl+Z, Ctrl+E... do nothing here
    window.page_tabs.button(0).click()
    assert not window.on_batch and not window.toolbar.isHidden()
    assert window.act_undo.isEnabled() and window.act_play.isEnabled() and not window.act_redo.isEnabled()


def test_review_grid_flow(qapp, window, src):
    bars(src / "b_one.png", 800, 600, 100, (200, 180, 50))
    bars(src / "a_two.png", 800, 600, 150, (30, 150, 200))
    Image.new("RGB", (40, 40), (0, 128, 0)).save(src / "fine.jpg", quality=90)
    window.open_batch_for(str(src))
    p = window.batch.normalize
    assert window.on_batch and p.folder() == src
    assert p.out_label.text() == str(src / "output") and "3 images" in p.count_label.text()
    p.start()
    assert wait_idle(qapp, p)
    assert p._phase == "review"
    assert [c.sug.path.name for c in p.cards] == ["a_two.png", "b_one.png"]   # name order
    assert (src / "output" / "fine.jpg").exists()                                # written straight away
    assert not (src / "output" / "a_two.png").exists()                           # waits for review
    a, b = p.cards
    assert a.after_image().size() != a.thumb.size()      # preview shows the crop
    b.set_all(False)
    assert b.after_image().size() == b.thumb.size()      # unticked: unchanged
    p.write_reviewed()
    assert wait_idle(qapp, p)
    assert p._phase == "done" and not p.cards
    assert Image.open(src / "output" / "a_two.png").size == (800, 300)
    assert sha(src / "output" / "b_one.png") == sha(src / "b_one.png")
    log = p.log.toPlainText()
    assert "b_one.png: copied unchanged (crop skipped)" in log and "Done: 1 converted, 2 copied" in log
    p.bucket_out_btn.click()
    assert not window.on_batch and window.bucket.folder == str(src / "output")


def test_rotation_cards_preview_turn_and_crop(qapp, window, src, monkeypatch):
    import booth.batchpage as bp
    for name in ("p1.png", "p2.png"):
        im = Image.new("RGB", (600, 800), (0, 0, 0))
        im.paste((10, 200, 30), (100, 0, 500, 800))   # pillarboxed portrait, shot sideways
        im.save(src / name)

    class Fake(FakeDetector):
        def detect(self, img):
            return (90, 2)
    monkeypatch.setattr(bp, "RotationDetector", Fake)
    p = window.batch.normalize
    p.set_folder(str(src))
    p.start()
    assert wait_idle(qapp, p) and len(p.cards) == 2
    card, other = p.cards
    assert card.rotate is not None and card.crop is not None
    w, h = card.thumb.width(), card.thumb.height()
    after = card.after_image()
    assert after.width() > after.height() and abs(after.width() - h) <= 2      # turned, then cropped
    card.crop.setChecked(False)
    assert (card.after_image().width(), card.after_image().height()) == (h, w)  # turned only
    card.crop.setChecked(True)
    other.set_all(False)
    p.write_reviewed()
    assert wait_idle(qapp, p)
    assert Image.open(src / "output" / "p1.png").size == (800, 400)   # turned to landscape, bars cropped
    assert sha(src / "output" / "p2.png") == sha(src / "p2.png")
    assert "p2.png: copied unchanged (rotation skipped, crop skipped)" in p.log.toPlainText()


def test_stop_and_start_again(qapp, window, src):
    for i in range(12):
        Image.new("RGB", (1200, 900), (i * 20, 50, 50)).save(src / f"f{i:02}.png")
    p = window.batch.normalize
    p.set_folder(str(src))
    p.start()
    assert wait_for(qapp, lambda: p._done >= 1, timeout=20)
    p.stop()
    assert p._phase == "idle" and not p.busy and p.start_btn.isEnabled()
    from booth.batchpage import NormalizeRun
    pump(qapp, 0.5)
    p.start()
    stopped = [r for r in p.findChildren(NormalizeRun) if r is not p.run]
    assert stopped
    before = p._done
    stopped[0].analysed.emit(N.FileResult(path=src / "f00.png"))   # a late result from the stopped run
    assert p._done == before                                        # is ignored
    assert wait_idle(qapp, p) and p._phase == "done"
    assert len(list((src / "output").iterdir())) == 12


def test_folder_and_output_rules(qapp, window, src, tmp_path, monkeypatch):
    p = window.batch.normalize
    p.folder_edit.setText(str(tmp_path))          # typed or pasted: output follows (used to stay behind)
    assert p.out_label.text() == str(tmp_path / "output")
    p.folder_edit.setText(str(src))
    assert p.out_label.text() == str(src / "output")
    Image.new("RGB", (10, 10)).save(src / "x.png")
    p._custom_out = str(src)                      # output = source would overwrite the originals
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", staticmethod(lambda *a, **k: warned.append(a[2])))
    p.start()
    assert warned and not p.busy and not (src / "output").exists()


def test_bucket_right_click_opens_batch(qapp, window, src):
    sub = src / "photos"
    sub.mkdir()
    window.bucket.set_folder(str(src))
    item = next(window.bucket.list.item(i) for i in range(window.bucket.list.count())
                if window.bucket.list.item(i).text() == "photos")
    pos = window.bucket.list.visualItemRect(item).center()
    acts = [a for a in window.bucket.context_menu(pos).actions() if not a.isSeparator()]
    assert [a.text() for a in acts] == ["Normalize images in “photos” for the LED player…",
                                        "Normalize videos in “photos” for the LED player…",
                                        "Photo carousel from “photos”…",
                                        "Normalize images in this folder for the LED player…",
                                        "Normalize videos in this folder for the LED player…",
                                        "Photo carousel from this folder…"]
    acts[0].trigger()
    assert window.on_batch and window.batch.normalize.folder() == sub
    assert window.batch.stack.currentWidget() is window.batch.normalize
    window.show_page("compose")
    acts[4].trigger()
    assert window.on_batch and window.batch.videos.folder() == src
    assert window.batch.stack.currentWidget() is window.batch.videos
    window.show_page("compose")
    acts[2].trigger()
    assert window.batch.carousel.folder() == sub and window.batch.stack.currentWidget() is window.batch.carousel


def test_restart_asks_before_discarding_reviews(qapp, window, src, monkeypatch):
    bars(src / "b.png")
    p = window.batch.normalize
    p.set_folder(str(src))
    p.start()
    assert wait_idle(qapp, p) and p._phase == "review"
    monkeypatch.setattr(QMessageBox, "question", staticmethod(lambda *a, **k: QMessageBox.No))
    p.start()
    assert p._phase == "review" and len(p.cards) == 1


def test_writes_retry_while_windows_holds_the_file(qapp, src, tmp_path, monkeypatch):
    """A virus scanner glancing at a just-written file makes Windows refuse
    the swap for a moment: retry. A file kept open (say, in a viewer) is
    reported in the log instead of crashing the run."""
    Image.new("RGBA", (20, 20), (1, 2, 3, 100)).save(src / "a.png")
    real, calls = os.replace, []

    def flaky(a, b):
        calls.append(b)
        if len(calls) <= 2:
            raise PermissionError(13, "in use")
        return real(a, b)
    monkeypatch.setattr(os, "replace", flaky)
    res = run(src / "a.png", tmp_path)
    assert not res.error and res.out.exists() and len(calls) == 3
    monkeypatch.setattr(os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError(13, "in use")))
    monkeypatch.setattr(N, "_replace", lambda tmp, out, timeout=0.2, _r=N._replace: _r(tmp, out, 0.2))
    res = run(src / "a.png", tmp_path)
    assert res.error and "a.bmp is open in another program" in res.error
    assert not list((tmp_path / "out").glob("*.part"))    # no half-written leftovers
