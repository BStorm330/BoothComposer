"""Video: frames for the editor and export, and H.264 MP4 writing.

Uses PyAV (FFmpeg). Without PyAV the app still runs, with stills only.

Two ways to get a frame from a ``VideoSource``:

* exact (export, scrubbing, a paused editor): the frame on screen at time
  ``t``. Reads forward from the current position, seeking only for big jumps.
* live (playing): a background thread decodes a little ahead of the playhead
  and the editor takes whatever is ready, so playback never stalls the window.
  If the computer can't keep up, the preview skips frames; export never does.

Clips loop: at composition time ``t`` a clip shows its frame at ``t % length``.
"""
from __future__ import annotations

import math
import os
import sys
import threading
import time
from fractions import Fraction

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPolygonF, QTransform

from . import media as _media
from .media import MediaError, MediaSource

try:
    import av
    from av.video.reformatter import ColorRange, Colorspace, Interpolation
    AVAILABLE = True
    IMPORT_ERROR = ""
except Exception as exc:  # pragma: no cover - only when PyAV is missing
    av = None
    AVAILABLE = False
    IMPORT_ERROR = f"{type(exc).__name__}: {exc}"

EXTENSIONS = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".wmv", ".mpg", ".mpeg", ".mts", ".m2ts"}

# Output frame rates offered for export (label, exact rate).
FRAME_RATES: list[tuple[str, Fraction]] = [
    ("24", Fraction(24)), ("25", Fraction(25)), ("29.97", Fraction(30000, 1001)), ("30", Fraction(30)),
    ("50", Fraction(50)), ("59.94", Fraction(60000, 1001)), ("60", Fraction(60)),
]
DEFAULT_FPS = "30"

EPS = 0.001          # seconds: absorbs rounding when frame times line up exactly
SEEK_GAP = 2.0       # read forward up to this far instead of seeking
LIVE_AHEAD = 0.5     # seconds decoded ahead of the playhead while playing
LIVE_BUDGET = 160 * 1024 * 1024  # bytes of read-ahead frames per clip, at most
RELEASE_AFTER = 1.0  # seconds unused before a paused clip's file is closed


def fps_value(label: str) -> Fraction:
    return dict(FRAME_RATES).get(label, Fraction(30))


def format_time(seconds: float) -> str:
    """0:07.50 — minutes, seconds and hundredths."""
    seconds = max(0.0, seconds)
    cs = int(round(seconds * 100))
    m, cs = divmod(cs, 6000)
    s, cs = divmod(cs, 100)
    return f"{m}:{s:02d}.{cs:02d}"


def format_length(seconds: float) -> str:
    """0:12 for the bucket badge (rounded up, so a 0.4 s clip isn't 0:00)."""
    s = max(1, math.ceil(seconds - 1e-6))
    m, s = divmod(s, 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def version_text() -> str:
    if not AVAILABLE:
        return f"video unavailable ({IMPORT_ERROR})"
    ff = getattr(av, "ffmpeg_version_info", "") or ""
    return f"PyAV {av.__version__}" + (f", FFmpeg {ff}" if ff else "")


# ----------------------------------------------------------------- file access
def _long_path(path: str) -> str:
    path = os.path.abspath(path)
    if len(path) < 240 or path.startswith("\\\\?\\"):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def open_shared(path: str):
    """Open a file for reading with every Windows sharing flag.

    That lets other programs write to or delete the file while it's open.
    Windows still refuses to *replace* an open file by renaming another one
    over it (how many editors save), so clips are also closed whenever they
    aren't being read: see ``VideoSource.release_if_idle``.
    """
    if sys.platform != "win32":
        return open(path, "rb")
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    create = k32.CreateFileW
    create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                       wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    create.restype = wintypes.HANDLE
    generic_read, share_all, open_existing, normal = 0x80000000, 0x1 | 0x2 | 0x4, 3, 0x80
    handle = create(_long_path(path), generic_read, share_all, None, open_existing, normal, None)
    if handle is None or handle == wintypes.HANDLE(-1).value:
        err = ctypes.get_last_error()
        raise OSError(err, ctypes.FormatError(err).strip(), path)
    try:
        fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | getattr(os, "O_BINARY", 0))
    except Exception:
        k32.CloseHandle(wintypes.HANDLE(handle))
        raise
    return os.fdopen(fd, "rb")


class _Reader:
    """Decodes one video file in order. Not thread-safe: one owner at a time."""

    def __init__(self, path: str):
        if not AVAILABLE:
            raise MediaError(f"{os.path.basename(path)}: video support isn't installed ({IMPORT_ERROR})")
        self._fh = open_shared(path)
        self.container = None
        try:
            self.container = av.open(self._fh, "r")
            streams = self.container.streams.video
            if not streams:
                raise MediaError(f"{os.path.basename(path)}: no video track")
            self.stream = streams[0]
            self.stream.thread_type = "AUTO"
        except MediaError:
            self.close()
            raise
        except Exception as exc:
            self.close()
            raise MediaError(f"{os.path.basename(path)}: can't read video ({exc})") from exc
        tb = self.stream.time_base
        self.tb = float(tb) if tb else 1 / 90000
        self._frames = None

    def seek(self, pts_seconds: float) -> None:
        target = max(0, int(round(pts_seconds / self.tb)))
        self.container.seek(target, stream=self.stream, backward=True, any_frame=False)
        self._frames = None

    def read(self):
        """Next decoded frame, or None at the end of the file."""
        errors = 0
        while True:
            if self._frames is None:
                self._frames = self.container.decode(self.stream)
            try:
                return next(self._frames)
            except StopIteration:
                return None
            except av.error.FFmpegError:
                # A damaged packet: skip it rather than give up on the clip.
                errors += 1
                self._frames = None
                if errors > 50:
                    return None

    def close(self) -> None:
        try:
            if self.container is not None:
                self.container.close()
        except Exception:
            pass
        try:
            self._fh.close()
        except Exception:
            pass


# ---------------------------------------------------------------- colour maths
def _matrix(frame):
    """YUV->RGB matrix for a frame. Untagged video uses what players assume:
    BT.709 for HD (720 lines or more), BT.601 below that."""
    cs = int(frame.colorspace or 2)
    known = {1: Colorspace.ITU709, 4: Colorspace.FCC, 5: Colorspace.ITU601, 6: Colorspace.ITU601,
             7: Colorspace.SMPTE240M, 9: Colorspace.BT2020, 10: Colorspace.BT2020}
    if cs in known:
        return known[cs]
    return Colorspace.ITU709 if frame.height >= 720 else Colorspace.ITU601


def _range(frame):
    r = int(frame.color_range or 0)
    if r == 2 or frame.format.name.startswith("yuvj"):
        return ColorRange.JPEG
    return ColorRange.MPEG


def _has_alpha(fmt) -> bool:
    try:
        return any(getattr(c, "is_alpha", False) for c in fmt.components)
    except Exception:
        return "a" in fmt.name.replace("yuv", "").replace("gray", "")


def work_size(w: int, h: int, box: QSize | None, limit: int) -> QSize:
    """Size frames are decoded at.

    Big enough that no zone of a ``box``-sized layout ever needs more pixels
    than the frame has (at least the layout's width *and* height), never
    larger than the source, and capped at ``limit`` on the long side.
    """
    s = 1.0
    if box is not None and box.width() > 0 and box.height() > 0:
        s = min(1.0, max(box.width() / w, box.height() / h))
    if limit:
        s = min(s, limit / max(w, h))
    return QSize(max(1, round(w * s)), max(1, round(h * s)))


def _qimage_from(frame, alpha: bool) -> QImage:
    plane = frame.planes[0]
    data = bytes(plane)
    img = QImage(data, frame.width, frame.height, plane.line_size,
                 QImage.Format_ARGB32 if alpha else QImage.Format_ARGB32_Premultiplied).copy()
    if alpha:
        img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    img.setDevicePixelRatio(1.0)
    return img


# --------------------------------------------------------------------- source
class VideoSource(MediaSource):
    is_video = True

    def __init__(self, path: str, decode_limit: int = 2048, box: QSize | None = None):
        super().__init__(path)
        self._lock = threading.RLock()
        self._reader: _Reader | None = _Reader(path)
        self._live: _Live | None = None
        self._last_live: QImage | None = None
        self._held: tuple[float, float, QImage] | None = None  # last frame, kept when the file is closed
        self._last_used = time.monotonic()
        try:
            self._probe(decode_limit, box)
        except Exception:
            self._reader.close()
            raise

    def _probe(self, decode_limit: int, box: QSize | None) -> None:
        r = self._reader
        st = r.stream
        rate = st.average_rate or st.guessed_rate or st.base_rate
        fps = float(rate) if rate else 0.0
        self.fps = fps if 1.0 <= fps <= 1000.0 else 30.0
        self._last_t = None
        first = r.read()
        if first is None:
            raise MediaError(f"{os.path.basename(self.path)}: the video has no frames")
        self._origin = float(first.time) if first.time is not None else 0.0
        self._last_t = 0.0
        rot = getattr(first, "rotation", 0) or 0
        # PyAV gives the display rotation counter-clockwise; Qt turns clockwise.
        self.rotation = int(round(-float(rot) / 90.0)) * 90 % 360
        w, h = first.width, first.height
        sar = st.sample_aspect_ratio or st.codec_context.sample_aspect_ratio
        if sar and float(sar) > 0 and abs(float(sar) - 1) > 1e-3:
            w = max(1, round(w * float(sar)))  # anamorphic: show square pixels
        if self.rotation in (90, 270):
            w, h = h, w
        self.original_size = QSize(w, h)
        self._size = work_size(w, h, box, decode_limit)
        self._decode_size = self._size.transposed() if self.rotation in (90, 270) else QSize(self._size)
        self.opaque = not _has_alpha(first.format)
        self.pixel_format = first.format.name

        d = 0.0
        if st.duration:
            d = float(st.duration * st.time_base)
        elif r.container.duration:
            d = r.container.duration / 1_000_000
        elif st.frames:
            d = st.frames / self.fps
        self._duration = d if d > 0 else 1.0 / self.fps
        self.frame_count = int(st.frames) if st.frames else max(1, round(self._duration * self.fps))

        self._cur = (0.0, first)
        self._cur_img: tuple[object, QImage] | None = None
        self._eof = False
        self._nxt = self._read_timed()

    # ------------------------------------------------------------ properties
    @property
    def duration(self) -> float:
        return self._duration

    @property
    def nbytes(self) -> int:
        per = self._size.width() * self._size.height() * 4
        live = self._live.max_frames if self._live is not None else 0
        return per * (2 + live)

    def size(self) -> QSize:
        return QSize(self._size)

    def clip_time(self, t: float) -> float:
        return t % self._duration if self._duration > 0 else 0.0

    # --------------------------------------------------------------- frames
    def frame(self, t: float = 0.0, live: bool = False) -> QImage:
        self._last_used = time.monotonic()
        if live:
            img = self._live_frame(t)
            if img is not None:
                return img
        with self._lock:
            return self._exact(self.clip_time(t))

    def _time(self, frame) -> float:
        """Seconds from the clip's first frame."""
        if frame.time is not None:
            t = float(frame.time) - self._origin
        elif self._last_t is not None:
            t = self._last_t + 1.0 / self.fps
        else:
            t = 0.0
        self._last_t = t
        return t

    def _read_timed(self, reader: _Reader | None = None):
        f = (reader or self._reader).read()
        if f is None:
            if reader is None:
                self._eof = True
            return None
        return (self._time(f), f)

    def _seek(self, reader: _Reader, tc: float):
        """Position ``reader`` so its next frame is at or just before ``tc``.
        Returns the first frame after the seek as (time, frame), or None."""
        back = 0.0
        for _attempt in range(4):
            try:
                reader.seek(max(0.0, tc - back) + self._origin)
            except Exception:
                break
            self._last_t = None
            first = reader.read()
            if first is None:
                return None
            ft = self._time(first)
            if ft <= tc + EPS or tc - back <= 0.0:
                return (ft, first)
            back = 1.0 if back == 0 else back * 2  # landed after the target: back off
        # Unseekable stream: start again from the top and read forward.
        try:
            reader.seek(self._origin)
        except Exception:
            pass
        self._last_t = None
        f = reader.read()
        return (self._time(f), f) if f is not None else None

    def _exact(self, tc: float) -> QImage:
        if self._reader is None:  # file closed while idle
            held = self._held
            if held is not None and held[0] <= tc + EPS and tc + EPS < held[1]:
                return held[2]  # same frame as before: no need to reopen the file
            self._reader = _Reader(self.path)
            self._cur, self._nxt, self._eof = None, None, False
        self._held = None
        cur, nxt = self._cur, self._nxt
        in_cur = cur is not None and cur[0] <= tc + EPS and (
            (nxt is None and self._eof) or (nxt is not None and tc + EPS < nxt[0]))
        if not in_cur:
            if cur is None or tc + EPS < cur[0] or tc > cur[0] + SEEK_GAP:
                self._eof = False
                cur = self._seek(self._reader, tc)
                nxt = self._read_timed() if cur is not None else None
                if cur is None:
                    self._eof = True
            while nxt is not None and nxt[0] <= tc + EPS:
                cur, nxt = nxt, self._read_timed()
            self._cur, self._nxt = cur, nxt
        if cur is None:
            return QImage()
        if self._cur_img is None or self._cur_img[0] is not cur[1]:
            self._cur_img = (cur[1], self.convert(cur[1]))
        return self._cur_img[1]

    def convert(self, frame) -> QImage:
        """Decoded frame -> premultiplied ARGB QImage at the working size,
        upright, with the correct YUV matrix and range."""
        kw = dict(width=self._decode_size.width(), height=self._decode_size.height(), format="bgra",
                  interpolation=Interpolation.BICUBIC | Interpolation.ACCURATE_RND)
        if not frame.format.is_rgb:
            m = _matrix(frame)
            kw.update(src_colorspace=m, dst_colorspace=m, src_color_range=_range(frame),
                      dst_color_range=ColorRange.JPEG)
        out = frame.reformat(**kw)
        img = _qimage_from(out, alpha=not self.opaque)
        if self.rotation:
            img = img.transformed(QTransform().rotate(self.rotation))
        return img

    # ------------------------------------------------------------------ live
    def _live_frame(self, t: float) -> QImage | None:
        if self._live is None:
            if self._last_live is None:
                with self._lock:  # one exact frame to show until read-ahead delivers
                    self._last_live = self._exact(self.clip_time(t))
            self._live = _Live(self, t)
        img = self._live.get(t)
        if img is None:
            # Read-ahead is still catching up (just started, jumped back to the
            # start of the loop, or the computer is too slow): keep showing the
            # last frame. Never decode here: that would freeze the window.
            return self._last_live
        self._last_live = img
        return img

    def stop_live(self) -> None:
        live, self._live = self._live, None
        self._last_live = None
        if live is not None:
            live.stop()

    @property
    def is_open(self) -> bool:
        return self._reader is not None or self._live is not None

    def release_if_idle(self, idle: float = RELEASE_AFTER) -> bool:
        """Close the file if nothing has asked for a frame for ``idle`` seconds
        (never while playing). The frame on screen is kept, so a paused editor
        doesn't reopen the file until it needs a different frame. On Windows
        this is what lets an editor save over the clip."""
        if self._live is not None:
            return False
        with self._lock:
            if self._reader is None or time.monotonic() - self._last_used < idle:
                return False
            cur, nxt = self._cur, self._nxt
            if cur is not None and self._cur_img is not None and self._cur_img[0] is cur[1]:
                end = nxt[0] if nxt is not None else (math.inf if self._eof else cur[0] + 1.0 / self.fps)
                self._held = (cur[0], end, self._cur_img[1])
            self._reader.close()
            self._reader = None
            self._cur = self._nxt = None
            self._cur_img = None
            return True

    def close(self) -> None:
        self.stop_live()
        with self._lock:
            if self._reader is not None:
                self._reader.close()
                self._reader = None
            self._cur = self._nxt = None
            self._cur_img = None
            self._held = None


class _Live:
    """Background read-ahead for one clip while the editor is playing."""

    def __init__(self, src: VideoSource, t: float):
        self.src = src
        per = max(1, src.size().width() * src.size().height() * 4)
        self.max_frames = max(3, min(int(src.fps * LIVE_AHEAD) + 2, LIVE_BUDGET // per))
        self.cond = threading.Condition()
        self.want = t
        self.buf: list[tuple[float, QImage]] = []
        self.stopping = False
        self.thread = threading.Thread(target=self._run, name="video-read-ahead", daemon=True)
        self.thread.start()

    def get(self, t: float) -> QImage | None:
        with self.cond:
            self.want = t
            self.cond.notify_all()
            best, i_best = None, -1
            for i, (vt, img) in enumerate(self.buf):
                if vt <= t + EPS:
                    best, i_best = img, i
                else:
                    break
            if i_best > 0:
                del self.buf[:i_best]  # frames the playhead has passed
            return best

    def stop(self) -> None:
        with self.cond:
            self.stopping = True
            self.cond.notify_all()
        self.thread.join(timeout=2.0)

    def _run(self) -> None:
        src = self.src
        try:
            reader = _Reader(src.path)  # its own file handle and decoder
        except Exception:
            return
        length = src.duration
        step = 1.0 / src.fps
        loop = None
        oldest = newest = None  # virtual times of the frames decoded since the last seek
        last_t = None
        empty_restarts = 0
        try:
            while True:
                with self.cond:
                    if self.stopping:
                        return
                    want = self.want
                    if loop is not None and newest is not None:
                        behind = want + EPS < oldest      # playhead went back (loop restart, scrub)
                        too_far = want > newest + 1.0     # can't keep up: jump ahead
                        if behind or too_far:
                            loop = None
                        elif len(self.buf) >= self.max_frames or newest >= want + LIVE_AHEAD:
                            self.cond.wait(0.05)
                            continue
                if loop is None:
                    loop = int(want // length) if length > 0 else 0
                    with src._lock:
                        saved = src._last_t
                        got = src._seek(reader, want - loop * length)
                        src._last_t = saved
                    with self.cond:
                        self.buf.clear()
                    oldest = newest = None
                    last_t = None
                    pending = got
                else:
                    f = reader.read()
                    if f is not None:
                        if f.time is not None:
                            tc = float(f.time) - src._origin
                        else:
                            tc = (last_t + step) if last_t is not None else 0.0
                        pending = (tc, f)
                    else:
                        pending = None
                if pending is None or pending[0] >= length - EPS:
                    # End of the clip: it loops, so carry on from the top.
                    loop += 1
                    try:
                        reader.seek(src._origin)
                    except Exception:
                        return
                    last_t = None
                    if newest is None:
                        empty_restarts += 1
                        if empty_restarts > 2:  # nothing decodable at all
                            return
                    continue
                tc, f = pending
                empty_restarts = 0
                last_t = tc
                vt = loop * length + tc
                if oldest is None:
                    oldest = vt
                newest = vt
                with self.cond:
                    newest_ready = self.buf[-1][0] if self.buf else -1e9
                if vt + step < want - EPS and newest_ready > vt - 0.1:
                    # Late (the computer can't keep up): skip converting most
                    # frames to catch up, but still show one every 0.1 s.
                    continue
                img = src.convert(f)
                with self.cond:
                    self.buf.append((vt, img))
        finally:
            reader.close()


# ------------------------------------------------------------------ thumbnails
def thumbnail(path: str, max_side: int) -> tuple[QImage, str]:
    """A frame from early in the clip, with a play mark and length badge."""
    src = VideoSource(path, decode_limit=max_side)
    try:
        t = min(1.0, src.duration / 2)
        img = QImage(src.frame(t))
        info = f"{src.original_size.width()}×{src.original_size.height()} · " \
               f"{format_length(src.duration)} · {src.fps:.3g} fps"
        length = src.duration
    finally:
        src.close()
    img = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing)
    side = max(12, min(img.width(), img.height()) // 4)
    c = QPointF(img.width() / 2, img.height() / 2)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(0, 0, 0, 120))
    p.drawEllipse(c, side * 0.75, side * 0.75)
    p.setBrush(QColor(255, 255, 255, 230))
    tri = QPolygonF([QPointF(c.x() - side * 0.25, c.y() - side * 0.38),
                     QPointF(c.x() - side * 0.25, c.y() + side * 0.38),
                     QPointF(c.x() + side * 0.42, c.y())])
    p.drawPolygon(tri)
    f = QFont()
    f.setBold(True)
    f.setPixelSize(max(10, min(img.width(), img.height()) // 6))
    p.setFont(f)
    text = format_length(length)
    tw = p.fontMetrics().horizontalAdvance(text) + 10
    th = p.fontMetrics().height() + 2
    box = QRectF(img.width() - tw - 4, img.height() - th - 4, tw, th)
    p.setBrush(QColor(0, 0, 0, 170))
    p.drawRoundedRect(box, 4, 4)
    p.setPen(QColor(255, 255, 255))
    p.drawText(box, Qt.AlignCenter, text)
    p.end()
    return img, info


# ---------------------------------------------------------------------- writer
class Mp4Writer:
    """Writes QImages (RGB32) to an H.264 MP4: BT.709, limited range, 4:2:0,
    the format almost every LED player and media server reads."""

    def __init__(self, path: str, width: int, height: int, fps: Fraction,
                 crf: int = 16, preset: str = "veryfast"):
        if not AVAILABLE:
            raise MediaError(f"Video support isn't installed ({IMPORT_ERROR})")
        if width % 2 or height % 2:
            raise MediaError(f"H.264 needs an even width and height; this layout is {width}×{height}.")
        self.path = path
        self.width, self.height = width, height
        self.fps = Fraction(fps)
        self._n = 0
        self._container = av.open(path, "w", format="mp4", options={"movflags": "+faststart"})
        try:
            s = self._container.add_stream("libx264", rate=self.fps)
            s.width, s.height, s.pix_fmt = width, height, "yuv420p"
            cc = s.codec_context
            cc.gop_size = max(1, round(float(self.fps)) * 2)
            cc.options = {"crf": str(crf), "preset": preset, "profile": "high"}
            cc.colorspace, cc.color_range, cc.color_primaries, cc.color_trc = 1, 1, 1, 1
            self._stream = s
        except Exception:
            self.abort()
            raise

    @property
    def frames_written(self) -> int:
        return self._n

    def write(self, img: QImage) -> None:
        if img.size() != QSize(self.width, self.height):
            img = img.scaled(self.width, self.height, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        if img.format() != QImage.Format_RGB32:
            img = img.convertToFormat(QImage.Format_RGB32)  # B,G,R,255 in memory = "bgra"
        frame = av.VideoFrame(self.width, self.height, "bgra")
        plane = frame.planes[0]
        row = self.width * 4
        src = bytes(img.constBits())
        bpl = img.bytesPerLine()
        if plane.line_size == row and bpl == row:
            plane.update(src[: row * self.height])
        else:
            mv = memoryview(plane)
            for y in range(self.height):
                mv[y * plane.line_size: y * plane.line_size + row] = src[y * bpl: y * bpl + row]
        yuv = frame.reformat(format="yuv420p", src_colorspace=Colorspace.ITU709,
                             dst_colorspace=Colorspace.ITU709, src_color_range=ColorRange.JPEG,
                             dst_color_range=ColorRange.MPEG,
                             interpolation=Interpolation.BICUBIC | Interpolation.ACCURATE_RND)
        yuv.pts = self._n
        yuv.time_base = self._stream.codec_context.time_base
        self._n += 1
        for pkt in self._stream.encode(yuv):
            self._container.mux(pkt)

    def write_rgb(self, rgb) -> None:
        """Write one frame from an RGB numpy array (height x width x 3, uint8)."""
        frame = av.VideoFrame.from_ndarray(rgb, format="rgb24")
        yuv = frame.reformat(format="yuv420p", src_colorspace=Colorspace.ITU709,
                             dst_colorspace=Colorspace.ITU709, src_color_range=ColorRange.JPEG,
                             dst_color_range=ColorRange.MPEG,
                             interpolation=Interpolation.BICUBIC | Interpolation.ACCURATE_RND)
        yuv.pts = self._n
        yuv.time_base = self._stream.codec_context.time_base
        self._n += 1
        for pkt in self._stream.encode(yuv):
            self._container.mux(pkt)

    def close(self) -> None:
        """Finish the file."""
        for pkt in self._stream.encode(None):
            self._container.mux(pkt)
        self._container.close()

    def abort(self) -> None:
        """Stop and delete the partial file."""
        try:
            self._container.close()
        except Exception:
            pass
        try:
            os.remove(self.path)
        except OSError:
            pass


if AVAILABLE:
    _media.VIDEO_EXTENSIONS.update(EXTENSIONS)
