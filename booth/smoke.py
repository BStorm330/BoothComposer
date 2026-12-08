"""Self-test used by the Windows build: `BoothComposer.exe --smoke-test [log.txt]`.

Builds the real main window and checks that the packaged app can read and
write PNG/JPEG, lays zones out at the right pixels, handles @2x files,
exports and saves a mockup, and that video works end to end (the bundled
FFmpeg writes an H.264 clip, it plays, scrubs, and exports as an MP4 with the
right frames). Exit code 0 = pass. A log is always written.
"""
from __future__ import annotations

import os
import tempfile
import time
import traceback
from fractions import Fraction

from PySide6.QtCore import QSettings, QSize, qVersion
from PySide6.QtGui import QColor, QGuiApplication, QImage, QImageReader
from PySide6.QtWidgets import QApplication, QMessageBox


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

        _video_checks(win, tmp, check, lines)
        _batch_checks(win, tmp, check, lines)
        _video_batch_checks(win, tmp, check, lines)
        _carousel_checks(win, tmp, check, lines)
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


def _video_checks(win, tmp: str, check, lines: list[str]) -> None:
    from . import video
    lines.append("video engine: " + video.version_text())
    check(video.AVAILABLE, "video engine (PyAV + FFmpeg) bundled")
    if not video.AVAILABLE:
        return
    red, blue = (255, 0, 0), (0, 0, 255)
    clip = os.path.join(tmp, "clip.mp4")
    w = video.Mp4Writer(clip, 320, 180, Fraction(30))
    for i in range(30):  # 1 s: red for the first half, blue for the second
        img = QImage(320, 180, QImage.Format_RGB32)
        img.fill(QColor(*(red if i < 15 else blue)))
        w.write(img)
    w.close()
    check(os.path.getsize(clip) > 0, "write an H.264 clip")

    win._on_layout_chosen(0)
    lay = win.booth
    win.comp.clear_all()
    win.comp.place(clip, 1)
    check(win.has_video and abs(win._length - 1.0) < 0.05, f"clip length {win._length:.2f} s")
    centre = lay.zone_rect(1).center()

    def colour_at(t: float) -> QColor:
        win.seek(t)
        out = win.output_image()
        return QColor(out.pixel(centre.x(), centre.y()))

    check(_near(colour_at(0.25), red), "scrub to 0.25 s shows the first half")
    check(_near(colour_at(0.75), blue), "scrub to 0.75 s shows the second half")
    check(_near(colour_at(1.25), red), "clips loop (1.25 s = 0.25 s)")

    win.seek(0.0)
    win.play()
    end = time.monotonic() + 0.6
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)
    moved = win.playhead
    win.pause()
    check(moved > 0.2, f"playback advances (playhead {moved:.2f} s after 0.6 s)")

    out_path = os.path.join(tmp, "booth.mp4")
    check(win.write_video(out_path, "30") and not os.path.exists(out_path + ".part"), "export MP4")
    src = video.VideoSource(out_path, 4096, None)
    try:
        check(src.size() == QSize(lay.width, lay.height), f"MP4 is {src.size().width()}x{src.size().height()}")
        check(src.frame_count == 30, f"MP4 has {src.frame_count} frames (expected 30)")
        a = QColor(src.frame(0.25).pixel(centre.x(), centre.y()))
        b = QColor(src.frame(0.75).pixel(centre.x(), centre.y()))
        check(_near(a, red) and _near(b, blue), "MP4 frames show the right colours")
    finally:
        src.close()


def _batch_checks(win, tmp: str, check, lines: list[str]) -> None:
    """Batch page: normalize a folder of awkward files with the bundled libraries."""
    import PIL
    from PIL import Image
    from . import normalize as N
    from .facedetect import RotationDetector
    try:
        import cv2
        cv = cv2.__version__
    except Exception as exc:
        cv = f"missing ({exc})"
    lines.append(f"batch libraries: Pillow {PIL.__version__}, OpenCV {cv}, HEIC {'yes' if N.HEIF_OK else 'NO'}")
    det = RotationDetector()
    check(det.load(), f"face model loads ({det.error or 'ok'})")
    check(det.detect(Image.new("RGB", (640, 480), (90, 90, 90))) == (None, 0), "no faces, no rotation suggestion")
    check(N.HEIF_OK, "HEIC support bundled")

    src = os.path.join(tmp, "batch_in")
    os.makedirs(src, exist_ok=True)
    Image.new("RGBA", (64, 64), (10, 200, 30, 100)).save(os.path.join(src, "translucent.png"))
    Image.new("CMYK", (64, 32), (0, 255, 255, 0)).save(os.path.join(src, "cmyk.jpg"), quality=95)
    Image.new("RGB", (4400, 2400), (30, 60, 90)).save(os.path.join(src, "huge.jpg"), quality=80)
    bars = Image.new("RGB", (800, 600), (0, 0, 0))
    bars.paste((200, 180, 50), (0, 100, 800, 500))
    bars.save(os.path.join(src, "bars.png"))
    Image.new("RGB", (64, 64), (0, 128, 0)).save(os.path.join(src, "fine.jpg"), quality=90)
    if N.HEIF_OK:
        Image.new("RGB", (120, 80), (240, 120, 30)).save(os.path.join(src, "phone.heic"), quality=90)

    win.show_page("batch")
    check(win.toolbar.isHidden() and not win.act_play.isEnabled(), "Batch page hides the Compose toolbar and shortcuts")
    panel = win.batch.normalize
    panel.set_folder(src)
    panel.start()
    end = time.monotonic() + 90
    while panel.busy and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    check(panel._phase == "review" and [c.sug.path.name for c in panel.cards] == ["bars.png"],
          f"analysis: {panel._phase}, review {[c.sug.path.name for c in panel.cards]}")
    panel.write_reviewed()
    end = time.monotonic() + 60
    while panel.busy and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    check(panel._phase == "done", f"writing finished ({panel._phase})")
    out = os.path.join(src, "output")

    def info(name):
        try:
            im = Image.open(os.path.join(out, name))
            return im.format, im.mode, im.size
        except Exception as exc:
            return str(exc)
    bmp = os.path.join(out, "translucent.bmp")
    bits = N.file_depth(bmp, Image.open(bmp))[0] if os.path.exists(bmp) else 0
    check(info("translucent.bmp")[0] == "BMP" and bits == 32, f"transparent PNG -> 32-bit BMP ({bits}-bit)")
    check(info("cmyk.jpg")[:2] == ("JPEG", "RGB"), f"CMYK JPEG -> RGB JPEG {info('cmyk.jpg')}")
    check(info("huge.jpg")[2] == (3960, 2160), f"downscaled to fit 4096x2160 {info('huge.jpg')}")
    check(info("bars.png")[2] == (800, 400), f"approved crop applied {info('bars.png')}")
    check(os.path.getsize(os.path.join(out, "fine.jpg")) == os.path.getsize(os.path.join(src, "fine.jpg")),
          "files already fine are copied unchanged")
    if N.HEIF_OK:
        check(info("phone.jpg")[:2] == ("JPEG", "RGB"), f"HEIC -> JPEG {info('phone.jpg')}")
    win.show_page("compose")
    check(not win.toolbar.isHidden() and win.act_play.isEnabled(), "back on Compose: toolbar and shortcuts return")


def _video_batch_checks(win, tmp: str, check, lines: list[str]) -> None:
    """Batch page: normalize videos (AV1/Opus from the web, iPhone HDR shot upright, letterbox)."""
    from . import video
    if not video.AVAILABLE:
        return
    import av
    import numpy as np
    from . import testclips as T

    src = os.path.join(tmp, "video_in")
    os.makedirs(src, exist_ok=True)
    T.make(os.path.join(src, "social.webm"), "libsvtav1", (320, 180), 30, 60, picture=T.flash(30),
           audio=("libopus", 48000, "stereo"), beep_at=1.0, options={"preset": "12"})
    T.make(os.path.join(src, "iphone.mov"), "libx265", (320, 180), 30, 10, "yuv420p10le",
           picture=lambda i, w, h: np.full((h, w, 3), 191, np.uint8), audio=("aac", 44100, "stereo"),
           rotation=-90, hdr="hlg")
    T.make(os.path.join(src, "letterbox.mp4"), size=(640, 360), frames=20, picture=T.bars(top=45),
           audio=("aac", 48000, "stereo"))
    T.make(os.path.join(src, "fine.mp4"), size=(320, 180), frames=10, audio=("aac", 48000, "stereo"))

    def fields(i, w, h):  # interlaced: the second field is half a frame later
        img = np.zeros((h, w, 3), np.uint8)
        img[100:476:2, 100 + 40 * i:300 + 40 * i] = 220
        img[101:476:2, 120 + 40 * i:320 + 40 * i] = 220
        return img
    T.make(os.path.join(src, "camcorder.mpg"), "mpeg2video", (720, 576), 25, 6, picture=fields,
           options={"flags": "+ildct+ilme"})

    panel = win.batch.videos
    win.open_batch_for(src, "videos")
    check(win.batch.stack.currentWidget() is panel and panel.folder() is not None, "Normalize videos opens")
    panel.start()
    end = time.monotonic() + 120
    while (panel._phase != "review" or panel._queued) and panel.busy and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    check(panel._phase == "review" and [c.sug.path.name for c in panel.cards] == ["letterbox.mp4"],
          f"video analysis: {panel._phase}, review {[c.sug.path.name for c in panel.cards]}")
    panel.write_reviewed()
    end = time.monotonic() + 120
    while panel.busy and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    check(panel._phase == "done", f"video writing finished ({panel._phase})")
    out = os.path.join(src, "output")

    def probe(name):
        try:
            c = av.open(os.path.join(out, name))
            try:
                v = c.streams.video[0].codec_context
                frames = [f.to_ndarray(format="rgb24") for f in c.decode(video=0)]
                return v.name, (v.width, v.height), bool(c.streams.audio), frames
            finally:
                c.close()
        except Exception as exc:
            return str(exc), None, False, []
    name, size, sound, _ = probe("social.mp4")
    check(name == "h264" and size == (320, 180) and sound, f"AV1 + Opus -> H.264 + AAC ({name} {size})")
    try:
        c = av.open(os.path.join(out, "social.mp4"))
        lum = [(float(f.time), f.to_ndarray(format="gray").mean()) for f in c.decode(video=0)]
        c.close()
        c = av.open(os.path.join(out, "social.mp4"))
        beep = None
        for f in c.decode(audio=0):
            idx = np.nonzero(np.abs(f.to_ndarray()[0]) > 0.4)[0]
            if idx.size:
                beep = float(f.time) + idx[0] / f.sample_rate
                break
        c.close()
        flash = max(lum, key=lambda x: x[1])[0]
        check(beep is not None and abs(flash - beep) < 0.02, f"sound in sync (picture {flash:.3f} s, sound {beep} s)")
    except Exception as exc:
        check(False, f"sound sync check ({exc})")
    name, size, sound, frames = probe("iphone.mp4")
    grey = int(frames[0][160, 90, 1]) if frames else -1
    check(size == (180, 320) and abs(grey - 241) <= 8 and sound,
          f"iPhone HDR shot upright -> standard range, upright {size}, white {grey}")
    check(probe("letterbox.mp4")[1] == (640, 268), f"black bars cropped {probe('letterbox.mp4')[1]}")
    check(os.path.getsize(os.path.join(out, "fine.mp4")) == os.path.getsize(os.path.join(src, "fine.mp4")),
          "clips that already play are copied unchanged")
    log = panel.log.toPlainText()
    check("camcorder.mpg → camcorder.mp4" in log and "Deinterlaced" in log, "interlaced MPEG-2 -> deinterlaced MP4")
    win.show_page("compose")


def _carousel_checks(win, tmp: str, check, lines: list[str]) -> None:
    """Batch page: photo carousel round the column, as images and as a video."""
    from PIL import Image
    from . import video
    src = os.path.join(tmp, "carousel_in")
    os.makedirs(src, exist_ok=True)
    colours = [(230, 30, 30), (30, 200, 40), (40, 60, 230), (240, 220, 30), (200, 40, 220)]
    for i, c in enumerate(colours):
        Image.new("RGB", (400, 300), c).save(os.path.join(src, f"photo {i + 1}.jpg"), quality=95)
    panel = win.batch.carousel
    win.open_batch_for(src, "carousel")
    check(win.batch.stack.currentWidget() is panel, "Photo carousel opens")
    col = next((i for i in range(panel.layout_box.count()) if "Column" in panel.layout_box.itemText(i)), -1)
    check(col >= 0, "the column is offered")
    panel.layout_box.setCurrentIndex(col)
    panel.order_box.setCurrentIndex(panel.order_box.findData("name"))
    modes = ["walk"] + (["video"] if video.AVAILABLE else [])
    for mode in modes:
        panel.mode_box.setCurrentIndex(panel.mode_box.findData(mode))
        panel.hold_spin.setValue(0.5)
        panel.trans_spin.setValue(0.3)
        panel.start()
        end = time.monotonic() + 120
        while panel.busy and time.monotonic() < end:
            QApplication.processEvents()
            time.sleep(0.01)
        check(panel.status.text().startswith("Done"), f"carousel ({mode}) finished: {panel.status.text()}")
    out = os.path.join(src, "carousel")
    walk = os.path.join(out, "Column (4 sides) carousel")
    jpgs = sorted(f for f in os.listdir(walk) if f.endswith(".jpg")) if os.path.isdir(walk) else []
    ok = len(jpgs) == 5
    if ok:
        img = Image.open(os.path.join(walk, jpgs[1])).convert("RGB")
        ok = img.size == (1280, 960) and img.getpixel((160, 480))[1] > 150 and img.getpixel((480, 480))[0] > 150
    check(ok, f"carousel images: {len(jpgs)} made, photo 2 on side 1 and photo 1 on side 2 in the second")
    if video.AVAILABLE:
        import av
        try:
            c = av.open(os.path.join(out, "Column (4 sides) carousel.mp4"))
            n = sum(1 for _ in c.decode(video=0))
            c.close()
        except Exception as exc:
            n = f"{exc}"
        check(n == 5 * (15 + 9), f"carousel video: {n} frames (5 steps of 0.5 s still + 0.3 s slide)")
    win.show_page("compose")
