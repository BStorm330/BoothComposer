"""Video: decoding, colours, looping, playback, scrubbing and MP4 export."""
import os
import shutil
import statistics
import subprocess
import sys
import time
from fractions import Fraction

import pytest
from PySide6.QtCore import QMimeData, QPointF, QSettings, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDragMoveEvent, QDropEvent, QImage, QPainter
from PySide6.QtWidgets import QMessageBox

from booth import video
from booth.compositor import Compositor
from booth.layout import BoothLayout, Face, builtin_layouts, column_layout, default_layout
from booth.media import MediaLibrary, is_supported
from booth.model import Composition
from conftest import near, pump, px, retry_while_locked, solid, wait_for

av = pytest.importorskip("av")


# ------------------------------------------------------------------ helpers
def code(i: int) -> tuple[int, int, int]:
    """Frame i's colour (0-63): red counts 0-15 in steps of 16, blue the sixteens."""
    return ((i % 16) * 16 + 8, 60, (i // 16) * 64 + 16)


def frame_no(rgb) -> int:
    return rgb[0] // 16 + 16 * (rgb[2] // 64)


def make_clip(path, n=30, fps=30, w=320, h=180, colour=code, paint=None) -> str:
    wr = video.Mp4Writer(str(path), w, h, Fraction(fps))
    for i in range(n):
        img = QImage(w, h, QImage.Format_RGB32)
        img.fill(QColor(*colour(i)))
        if paint:
            p = QPainter(img)
            paint(p, i, w, h)
            p.end()
        wr.write(img)
    wr.close()
    return str(path)


def halves(p, _i, w, h):  # left half white, right half black: shows mirroring
    p.fillRect(0, 0, w // 2, h, QColor(255, 255, 255))
    p.fillRect(w // 2, 0, w - w // 2, h, QColor(0, 0, 0))


def read_back(path):
    """(frames as QImages via our reader, stream info) for an exported MP4."""
    c = av.open(path)
    s = c.streams.video[0]
    cc = s.codec_context
    info = dict(codec=cc.name, w=cc.width, h=cc.height, pix_fmt=cc.pix_fmt, rate=s.average_rate,
                colorspace=int(cc.colorspace), color_range=int(cc.color_range),
                frames=sum(1 for _ in c.decode(s)))
    c.close()
    return info


@pytest.fixture()
def no_dialogs(monkeypatch):
    seen = []
    for name in ("warning", "critical", "information", "question"):
        monkeypatch.setattr(QMessageBox, name, staticmethod(
            lambda *a, _n=name, **k: (seen.append((_n, a[2] if len(a) > 2 else "")), QMessageBox.Yes)[1]))
    return seen


# ---------------------------------------------------------------- the engine
def test_video_files_are_recognised():
    for ext in (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi"):
        assert is_supported("clip" + ext)


def test_frames_land_exactly_and_loop(qapp, tmp_path):
    src = video.VideoSource(make_clip(tmp_path / "idx.mp4"), 2048, None)
    assert src.duration == pytest.approx(1.0) and src.fps == 30 and src.opaque
    assert [frame_no(px(src.frame(i / 30), 5, 5)) for i in range(30)] == list(range(30))
    # random access, backwards, and looping (the clip repeats every second)
    for t, i in ((0.5, 15), (0.1, 3), (0.9, 27), (1.5, 15), (2.0 + 1 / 30, 1), (0.0, 0), (0.999, 29)):
        assert frame_no(px(src.frame(t), 5, 5)) == i, t
    src.close()


def test_export_colours_round_trip_and_are_tagged_bt709(qapp, tmp_path):
    swatches = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 255), (128, 128, 128), (255, 140, 0)]

    def paint(p, _i, w, h):
        for k, c in enumerate(swatches):
            p.fillRect(k * w // 6, 0, w // 6, h, QColor(*c))
    path = make_clip(tmp_path / "sw.mp4", n=2, w=1260, h=720, paint=paint)
    src = video.VideoSource(path, 4096, None)
    img = src.frame(0)
    for k, c in enumerate(swatches):
        assert near(px(img, int((k + 0.5) * 1260 / 6), 360), c, tol=4), c
    src.close()
    info = read_back(path)
    assert info["codec"] == "h264" and info["pix_fmt"] == "yuv420p"
    assert info["colorspace"] == 1 and info["color_range"] == 1  # BT.709, limited ("TV") range
    # The red really is BT.709 red, so other players show the same colour.
    c = av.open(path)
    f = next(c.decode(video=0))
    y, u, v = (bytes(p) for p in f.planes)
    ls = [p.line_size for p in f.planes]
    x, row = 105, 360
    assert abs(y[row * ls[0] + x] - 63) <= 2
    assert abs(u[(row // 2) * ls[1] + x // 2] - 102) <= 2
    assert abs(v[(row // 2) * ls[2] + x // 2] - 240) <= 2
    c.close()


@pytest.mark.parametrize("w,h,yuv,tag", [
    (1280, 720, (63, 102, 240), 1),   # tagged BT.709
    (1280, 720, (63, 102, 240), 0),   # untagged HD: players assume BT.709
    (640, 480, (81, 90, 240), 0),     # untagged SD: players assume BT.601
    (1280, 720, (81, 90, 240), 6),    # tagged BT.601 at HD size
])
def test_camera_files_decode_with_the_right_colour_matrix(qapp, tmp_path, w, h, yuv, tag):
    path = str(tmp_path / f"red_{w}_{tag}.mp4")
    out = av.open(path, "w")
    s = out.add_stream("libx264", rate=30)
    s.width, s.height, s.pix_fmt = w, h, "yuv420p"
    s.codec_context.options = {"qp": "0", "preset": "veryfast"}
    if tag:
        s.codec_context.colorspace, s.codec_context.color_range = tag, 1
    fr = av.VideoFrame(w, h, "yuv420p")
    for plane, val in zip(fr.planes, yuv):
        plane.update(bytes([val]) * plane.buffer_size)
    fr.pts = 0
    for pk in s.encode(fr):
        out.mux(pk)
    for pk in s.encode(None):
        out.mux(pk)
    out.close()
    src = video.VideoSource(path, 4096, None)
    assert near(px(src.frame(0), 8, 8), (255, 0, 0), tol=3)
    src.close()


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs the ffmpeg command to tag rotation")
@pytest.mark.parametrize("rot", [90, -90, 180])
def test_phone_rotation_matches_ffmpeg(qapp, tmp_path, rot):
    def paint(p, _i, w, h):
        p.fillRect(0, 0, w // 2, h, QColor(255, 0, 0))
        p.fillRect(0, 0, w, 40, QColor(0, 255, 0))
    land = make_clip(tmp_path / "land.mp4", n=2, w=640, h=360, colour=lambda i: (0, 0, 255), paint=paint)
    rotated, ref = str(tmp_path / "rot.mp4"), str(tmp_path / "ref.png")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-display_rotation", str(rot), "-i", land, "-c", "copy",
                    rotated], check=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", rotated, "-frames:v", "1", ref], check=True)
    expected = QImage(ref)
    src = video.VideoSource(rotated, 4096, None)
    ours = src.frame(0)
    src.close()
    assert ours.size() == expected.size()
    # A grid of points clear of the colour edges (which blur differently per decoder).
    fr = (0.03, 0.25, 0.75, 0.97)
    for fx in fr:
        for fy in fr:
            x, y = int(fx * (ours.width() - 1)), int(fy * (ours.height() - 1))
            assert near(px(ours, x, y), px(expected, x, y), tol=12), (x, y)


def test_frames_are_decoded_just_big_enough():
    box = QSize(960, 384)
    assert video.work_size(1920, 1080, box, 2048) == QSize(960, 540)     # covers 960 wide AND 384 tall
    assert video.work_size(3840, 2160, box, 2048) == QSize(960, 540)
    assert video.work_size(640, 360, box, 2048) == QSize(640, 360)       # never upscaled
    tall = video.work_size(1920, 1080, QSize(640, 1920), 3840)            # corner: full height needed
    assert tall == QSize(1920, 1080)
    assert video.work_size(1920, 1080, None, 256) == QSize(256, 144)      # thumbnails


def test_time_labels():
    assert video.format_time(7.5) == "0:07.50"
    assert video.format_time(61.234) == "1:01.23"
    assert video.format_length(0.4) == "0:01" and video.format_length(10.0) == "0:10"


def test_live_playback_keeps_up_without_blocking(qapp, tmp_path, monkeypatch):
    lay = default_layout()
    lib = MediaLibrary(box=QSize(lay.width, lay.height))
    comp = Composition(lay, is_opaque=lib.is_opaque)
    for z in range(3):
        comp.place(make_clip(tmp_path / f"c{z}.mp4", n=60), z)
    r = Compositor(lib)
    assert r.duration(comp) == pytest.approx(2.0)
    r.render(comp, 0.0, live=True)
    # From here on the window must never decode: only read-ahead threads do.
    import threading
    gui = threading.get_ident()
    decoded_here = []
    real_convert = video.VideoSource.convert

    def spy(self, frame):
        if threading.get_ident() == gui:
            decoded_here.append(frame)
        return real_convert(self, frame)
    monkeypatch.setattr(video.VideoSource, "convert", spy)
    start = time.perf_counter()
    costs, seen = [], set()
    while time.perf_counter() - start < 1.5:
        t = time.perf_counter() - start
        a = time.perf_counter()
        img = r.render(comp, t, live=True)
        costs.append(time.perf_counter() - a)
        seen.add(frame_no(px(img, 480, 190)))
        time.sleep(max(0.0, 1 / 30 - costs[-1]))
    # Jumps (loop restart, scrubbing while playing): read-ahead has nothing
    # ready yet, and the window must still not decode.
    for t in (0.0, 1.9, 0.5):
        a = time.perf_counter()
        r.render(comp, t, live=True)
        costs.append(time.perf_counter() - a)
    lib.stop_live()
    assert not decoded_here
    assert statistics.median(costs) < 0.03  # the window never waits for decoding
    assert len(seen) >= 15                   # and the picture really moves
    lib.clear()


def replace_like_windows(src: str, dst: str) -> None:
    """os.replace, but refuse the way Windows does when ``dst`` is still open.

    Windows won't replace a file that any program has open, whatever sharing
    flags it used. Linux would allow it, so emulate the rule here and every
    platform checks the same thing: the app has really let go of the file.
    """
    if sys.platform.startswith("linux"):
        target = os.path.realpath(dst)
        for fd in os.listdir("/proc/self/fd"):
            try:
                link = os.path.realpath(os.readlink(f"/proc/self/fd/{fd}"))
            except OSError:
                continue
            if link == target:
                raise PermissionError(13, "file is open (Windows would refuse)", dst)
    os.replace(src, dst)


def test_paused_clip_lets_go_of_its_file(qapp, tmp_path):
    path = make_clip(tmp_path / "clip.mp4", n=10, colour=lambda i: (255, 0, 0))
    lib = MediaLibrary()
    src = lib.get(path)
    shown = src.frame(0.1)
    assert near(px(shown, 5, 5), (255, 0, 0)) and src.is_open
    src.frame(0.1, live=True)                # playing: read-ahead holds the file
    assert lib.release_idle(0) == 0 and src.is_open
    src.stop_live()
    assert lib.release_idle(0) == 1 and not src.is_open
    # The paused frame is kept: showing it again doesn't reopen the file.
    assert src.frame(0.1).cacheKey() == shown.cacheKey() and not src.is_open
    # So an editor can save over the clip, and the app picks up the new version.
    new = make_clip(tmp_path / "new.mp4", n=10, colour=lambda i: (0, 0, 255))
    retry_while_locked(lambda: replace_like_windows(new, path))
    t = time.time() + 2
    os.utime(path, (t, t))
    again = lib.get(path)
    assert again is not src and near(px(again.frame(0.1), 5, 5), (0, 0, 255))
    # A different frame reopens the file quietly.
    assert near(px(again.frame(0.5), 5, 5), (0, 0, 255)) and again.is_open
    lib.clear()


def test_window_lets_go_of_clips_when_paused(qapp, window, tmp_path):
    path = make_clip(tmp_path / "clip.mp4", n=30, colour=lambda i: (255, 0, 0))
    window.comp.place(path, 1)
    src = window.library.get(path)
    assert near(px(window._design, 480, 190), (255, 0, 0))
    assert wait_for(qapp, lambda: not src.is_open, timeout=4)   # about a second after last use
    window.play()
    pump(qapp, 1.6)
    assert src.is_open                                          # never while playing
    window.pause()
    assert wait_for(qapp, lambda: not src.is_open, timeout=4)
    new = make_clip(tmp_path / "new.mp4", n=30, colour=lambda i: (0, 0, 255))
    retry_while_locked(lambda: replace_like_windows(new, path))
    t = time.time() + 2
    os.utime(path, (t, t))
    assert wait_for(qapp, lambda: near(px(window._design, 480, 190), (0, 0, 255)), timeout=5)


# ------------------------------------------------------------------- window
def test_transport_shows_only_with_video(qapp, window, tmp_path):
    still = solid(tmp_path / "s.png", 40, 40, (0, 255, 0))
    window.comp.place(still, 0)
    assert not window.has_video and window.transport.isHidden()
    clip = make_clip(tmp_path / "c.mp4", n=45)
    window.comp.place(clip, 1)
    assert window.has_video and not window.transport.isHidden()
    assert window._length == pytest.approx(1.5)
    assert "MP4 0:01.50 at 30 fps" in window.out_label.text()
    window.comp.remove(window.comp.top_index(1))
    assert not window.has_video and window.transport.isHidden() and window.playhead == 0.0


def test_play_pause_scrub_and_shortcuts(qapp, window, tmp_path):
    window.comp.place(make_clip(tmp_path / "c.mp4", n=60), 1)
    centre = (480, 190)
    window.seek(0.5)
    pump(qapp, 0.05)
    assert frame_no(px(window._design, *centre)) == 15 and window.transport.slider.value() == 15
    window.act_play.trigger()  # Space
    assert window._playing
    assert wait_for(qapp, lambda: window.playhead > 0.9, timeout=3)
    assert window.transport.play_btn.text().endswith("Pause")
    window.act_play.trigger()
    assert not window._playing
    paused_at = window.playhead
    pump(qapp, 0.2)
    assert window.playhead == paused_at
    # Paused: the editor shows the exact frame at the playhead.
    assert abs(frame_no(px(window._design, *centre)) - int(paused_at * 30 + 1e-6) % 60) <= 0
    window.act_start.trigger()  # Home
    pump(qapp, 0.05)
    assert window.playhead == 0.0 and frame_no(px(window._design, *centre)) == 0
    # Scrubbing the bar moves the picture.
    window.transport.slider.setValue(42)
    pump(qapp, 0.05)
    assert window.playhead == pytest.approx(1.4) and frame_no(px(window._design, *centre)) == 42


def test_playing_updates_the_3d_preview(qapp, window, tmp_path):
    window.comp.place(make_clip(tmp_path / "c.mp4", n=60), 1)
    window.play()
    assert wait_for(qapp, lambda: window.playhead > 0.6, timeout=3)
    assert window.mockup.view._composite.cacheKey() == window._design.cacheKey()
    window.pause()


def test_export_mp4_frames_length_and_loops(qapp, window, tmp_path, no_dialogs):
    window.comp.place(make_clip(tmp_path / "short.mp4", n=30), 0)              # 1 s, loops
    window.comp.place(make_clip(tmp_path / "long.mp4", n=48, fps=24,
                                colour=lambda i: (0, 0, 255)), 1)             # 2 s
    out = str(tmp_path / "out.mp4")
    assert window.write_video(out, "25")
    info = read_back(out)
    assert (info["w"], info["h"], info["frames"]) == (960, 384, 50)  # 2 s at 25 fps
    assert info["rate"] == 25 and info["colorspace"] == 1
    src = video.VideoSource(out, 4096, None)
    assert frame_no(px(src.frame(0.4), 90, 190)) == 12             # short clip at 0.4 s
    assert frame_no(px(src.frame(1.4), 90, 190)) == 12             # ... and again after looping
    assert near(px(src.frame(1.0), 480, 190), (0, 0, 255), tol=6)
    src.close()
    assert not os.path.exists(out + ".part")
    assert not no_dialogs


def test_export_applies_mirrored_faces_to_every_frame(qapp, tmp_path, no_dialogs):
    from booth.mainwindow import MainWindow
    lay = BoothLayout("Mirrored", 960, 384, (Face("Left side", 0, 192, -90), Face("Front", 192, 576, 0),
                                            Face("Right side", 768, 192, 90, mirror=True)),
                      cabinet_w=192, cabinet_h=192)
    win = MainWindow([lay], [], None, settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    win.comp.place(make_clip(tmp_path / "h.mp4", n=10, paint=halves), 2)
    out = str(tmp_path / "out.mp4")
    assert win.write_video(out, "30")
    assert near(px(win._design, 775, 10), (255, 255, 255))  # the editor shows it the right way round
    src = video.VideoSource(out, 4096, None)
    for t in (0.0, 0.2):
        img = src.frame(t)
        assert near(px(img, 775, 10), (0, 0, 0), tol=8) and near(px(img, 950, 10), (255, 255, 255), tol=8)
    src.close()
    win.close()


def test_cancelled_export_leaves_no_file(qapp, window, tmp_path, no_dialogs):
    window.comp.place(make_clip(tmp_path / "c.mp4", n=30), 1)
    out = str(tmp_path / "out.mp4")
    assert not window.write_video(out, "30", progress=lambda done, total, frame: done < 5)
    assert not os.path.exists(out) and not os.path.exists(out + ".part")
    # An earlier export with the same name survives a cancelled one untouched.
    with open(out, "wb") as fh:
        fh.write(b"earlier export")
    assert not window.write_video(out, "30", progress=lambda done, total, frame: done < 5)
    with open(out, "rb") as fh:
        assert fh.read() == b"earlier export"
    assert not os.path.exists(out + ".part")


def test_odd_sized_layout_explains_instead_of_crashing(qapp, tmp_path, no_dialogs):
    from booth.mainwindow import MainWindow
    lay = BoothLayout("Odd", 961, 384, (Face("Front", 0, 961, 0),), cabinet_w=0, cabinet_h=0)
    win = MainWindow([lay], [], None, settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    win.comp.place(make_clip(tmp_path / "c.mp4", n=5), 0)
    out = str(tmp_path / "out.mp4")
    assert not win.write_video(out, "30")
    assert any("even width and height" in text for kind, text in no_dialogs if kind == "critical")
    assert not os.path.exists(out) and not os.path.exists(out + ".part")
    win.close()


def test_export_button_offers_mp4_for_video(qapp, window, tmp_path, monkeypatch, no_dialogs):
    from PySide6.QtWidgets import QFileDialog
    window.comp.place(make_clip(tmp_path / "c.mp4", n=15), 1)
    asked = {}

    def fake_save(_parent, _title, default, filters):
        asked.update(default=default, filters=filters)
        return str(tmp_path / "chosen"), "MP4 video (*.mp4)"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", staticmethod(fake_save))
    window.export_image()
    assert asked["default"].endswith(".mp4") and asked["filters"].startswith("MP4 video")
    assert os.path.exists(tmp_path / "chosen.mp4")
    assert read_back(str(tmp_path / "chosen.mp4"))["frames"] == 15


def test_switching_layout_stops_playback(qapp, tmp_path, no_dialogs):
    from booth.mainwindow import MainWindow
    win = MainWindow(builtin_layouts(), [], None,
                     settings=QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat))
    win.comp.place(make_clip(tmp_path / "c.mp4", n=30), 0)
    win.play()
    pump(qapp, 0.1)
    win._on_layout_chosen(1)
    assert not win._playing and not win.has_video and win.transport.isHidden()
    win.close()


def test_video_spans_and_wraps_like_images(qapp, tmp_path):
    lay = column_layout()
    lib = MediaLibrary(box=QSize(lay.width, lay.height))
    comp = Composition(lay, is_opaque=lib.is_opaque)
    clip = make_clip(tmp_path / "c.mp4", n=30, paint=halves)
    comp.place(clip, (3, 0))  # side 4 + side 1, across the seam
    r = Compositor(lib)
    img = r.render(comp, 0.5)
    # Left half of the clip lands on side 4 (x 960..1279), right half on side 1 (x 0..319).
    assert near(px(img, 1000, 400), (255, 255, 255)) and near(px(img, 200, 400), (0, 0, 0))
    lib.clear()


# --------------------------------------------------------------- bucket/drop
def test_bucket_shows_video_thumbnails(qapp, window, tmp_path):
    make_clip(tmp_path / "clip.mp4", n=45)
    solid(tmp_path / "still.png", 40, 80, (0, 255, 0))
    window.bucket.set_folder(str(tmp_path))
    assert "1 image" in window.bucket.count_label.text() and "1 video" in window.bucket.count_label.text()
    item = next(window.bucket.list.item(i) for i in range(window.bucket.list.count())
                if window.bucket.list.item(i).text() == "clip.mp4")
    assert wait_for(qapp, lambda: "0:02 · 30 fps" in item.toolTip(), timeout=5), item.toolTip()
    sizes = {window.bucket.list.item(i).icon().availableSizes()[0].toTuple()
             for i in range(window.bucket.list.count()) if window.bucket.list.item(i).icon().availableSizes()}
    assert sizes == {(256, 256)}  # every thumbnail the same shape, so none get cropped


def test_drop_video_file_into_zone(qapp, window, tmp_path):
    clip = make_clip(tmp_path / "clip.mp4", n=30)
    c = window.canvas
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(clip)])
    pos = QPointF(c._zone_rect(1).center())
    qapp.sendEvent(c, QDragEnterEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    move = QDragMoveEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    qapp.sendEvent(c, move)
    assert move.isAccepted()
    qapp.sendEvent(c, QDropEvent(pos, Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier))
    pump(qapp, 0.05)
    pl = window.comp.top(1)
    assert pl is not None and os.path.basename(pl.path) == "clip.mp4"
    assert "Video" in c._placement_tags(pl) and window.has_video
    menu = [a.text() for a in c.build_context_menu(1).actions()]
    assert "Replace video… (keeps fit and flip)" in menu
