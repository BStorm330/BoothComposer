"""Media sources.

Everything the compositor draws comes through a ``MediaSource`` that hands back a
frame for a given time. Stills ignore the time; ``video.VideoSource`` decodes
the frame at ``t`` seconds (looping). Video support needs PyAV; without it the
app runs with stills only.
"""
from __future__ import annotations

import os
from collections import OrderedDict

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QColorSpace, QImage, QImageReader

_CANDIDATE_IMAGE_EXTS = ("png", "jpg", "jpeg", "bmp", "gif", "tif", "tiff", "webp", "tga", "jfif")

# Filled in at the end of this module when PyAV is available.
VIDEO_EXTENSIONS: set[str] = set()

# Longest side an image is decoded at. The booth is 960 x 384, so 2048 px
# leaves plenty of detail for crops and spans while a 24 MP photo costs about
# 11 MB instead of 96 MB. MediaLibrary raises this for bigger layouts.
DEFAULT_DECODE_LIMIT = 2048
DEFAULT_CACHE_BUDGET = 512 * 1024 * 1024  # bytes of decoded pixels kept in memory

_SRGB = None


def _srgb() -> QColorSpace:
    global _SRGB
    if _SRGB is None:
        _SRGB = QColorSpace(QColorSpace.SRgb)
    return _SRGB


def _qt_image_formats() -> set[str]:
    return {f.data().decode("ascii", "ignore").lower() for f in QImageReader.supportedImageFormats()}


_IMAGE_EXTENSIONS: set[str] | None = None


def image_extensions() -> set[str]:
    global _IMAGE_EXTENSIONS
    if _IMAGE_EXTENSIONS is None:
        fmts = _qt_image_formats()
        exts = {"." + e for e in _CANDIDATE_IMAGE_EXTS if e in fmts}
        if "jpeg" in fmts or "jpg" in fmts:
            exts |= {".jpg", ".jpeg", ".jfif"}
        _IMAGE_EXTENSIONS = exts
    return _IMAGE_EXTENSIONS


def supported_extensions() -> set[str]:
    return image_extensions() | VIDEO_EXTENSIONS


def is_supported(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in supported_extensions()


def is_video_path(path: str) -> bool:
    return os.path.splitext(path)[1].lower() in VIDEO_EXTENSIONS


def file_dialog_filter() -> str:
    def pats(exts):
        return " ".join(f"*{e}" for e in sorted(exts))
    if not VIDEO_EXTENSIONS:
        return f"Images ({pats(image_extensions())});;All files (*)"
    return (f"Images and videos ({pats(supported_extensions())});;Images ({pats(image_extensions())});;"
            f"Videos ({pats(VIDEO_EXTENSIONS)});;All files (*)")


def normalize_image(img: QImage) -> QImage:
    """Make a decoded image safe to composite.

    * Device pixel ratio reset to 1. Qt reads "@2x" in a file name as a
      HiDPI hint and would otherwise draw the image at half size.
    * Converted to sRGB if the file carries another colour profile
      (Display P3 phone photos, Adobe RGB, ...). Untagged files are left as is.
    * 32-bit ARGB, so later painting and colour conversion are well defined.
    """
    img.setDevicePixelRatio(1.0)
    if img.format() not in (QImage.Format_ARGB32, QImage.Format_RGB32,
                            QImage.Format_ARGB32_Premultiplied):
        img = img.convertToFormat(QImage.Format_ARGB32 if img.hasAlphaChannel() else QImage.Format_RGB32)
    cs = img.colorSpace()
    if cs.isValid() and cs != _srgb():
        model = getattr(cs, "colorModel", None)
        is_rgb = model is None or model() == QColorSpace.ColorModel.Rgb
        if is_rgb:
            try:
                img.convertToColorSpace(_srgb())
            except Exception:  # unusual profile: keep the original pixels
                pass
    img.setDevicePixelRatio(1.0)
    return img


def is_opaque(img: QImage) -> bool:
    """True if every pixel is fully opaque (so nothing underneath can show)."""
    if not img.hasAlphaChannel():
        return True
    alpha = img.convertToFormat(QImage.Format_Alpha8)
    w, h, bpl = alpha.width(), alpha.height(), alpha.bytesPerLine()
    data = bytes(alpha.constBits())
    if bpl == w:
        return data.count(255) == len(data)
    return all(data[y * bpl: y * bpl + w].count(255) == w for y in range(h))


class MediaError(Exception):
    pass


class MediaSource:
    """Base class. Subclasses return a QImage for any time ``t`` (seconds)."""

    is_video = False
    opaque = False  # True only if no pixel of any frame is transparent

    def __init__(self, path: str):
        self.path = path

    @property
    def duration(self) -> float:
        return 0.0

    @property
    def nbytes(self) -> int:
        """Approximate memory held, for the cache budget."""
        return 0

    def size(self) -> QSize:
        raise NotImplementedError

    def frame(self, t: float = 0.0, live: bool = False) -> QImage:
        """The picture at ``t`` seconds. ``live`` (while playing): video may
        return the nearest ready frame instead of waiting for the exact one."""
        raise NotImplementedError

    def stop_live(self) -> None:
        """Playback stopped: release any read-ahead."""

    def release_if_idle(self, idle: float) -> bool:
        """Close files not used for ``idle`` seconds. Stills hold none."""
        return False

    def close(self) -> None:
        """Release files and memory. The source may be reopened later."""


class ImageSource(MediaSource):
    def __init__(self, path: str, decode_limit: int = DEFAULT_DECODE_LIMIT):
        super().__init__(path)
        reader = QImageReader(path)
        reader.setAutoTransform(True)  # honour EXIF rotation from phones/cameras
        sz = reader.size()
        self.original_size = QSize(sz)
        if decode_limit and sz.isValid() and max(sz.width(), sz.height()) > decode_limit:
            reader.setScaledSize(sz.scaled(decode_limit, decode_limit, Qt.KeepAspectRatio))
        img = reader.read()
        if img.isNull():
            raise MediaError(f"{os.path.basename(path)}: {reader.errorString()}")
        if decode_limit and max(img.width(), img.height()) > decode_limit:
            # Some formats ignore setScaledSize; enforce the limit anyway.
            img = img.scaled(decode_limit, decode_limit, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        img = normalize_image(img)
        self.opaque = is_opaque(img)
        self._image = img.convertToFormat(QImage.Format_ARGB32_Premultiplied)
        self._image.setDevicePixelRatio(1.0)

    @property
    def nbytes(self) -> int:
        return self._image.sizeInBytes()

    def size(self) -> QSize:
        return self._image.size()

    def frame(self, t: float = 0.0, live: bool = False) -> QImage:
        return self._image


def open_media(path: str, decode_limit: int = DEFAULT_DECODE_LIMIT,
               box: QSize | None = None) -> MediaSource:
    """Open an image or video. ``box`` is the layout size: video frames are
    decoded just big enough for any zone of it (see ``video.work_size``)."""
    ext = os.path.splitext(path)[1].lower()
    if ext in image_extensions():
        return ImageSource(path, decode_limit)
    if ext in VIDEO_EXTENSIONS:
        return _video.VideoSource(path, decode_limit, box)
    raise MediaError(f"{os.path.basename(path)}: unsupported file type")


def _key(path: str) -> str:
    return os.path.normcase(os.path.abspath(path))


def _stamp(path: str) -> tuple[float, int]:
    st = os.stat(path)
    return (st.st_mtime, st.st_size)


class MediaLibrary:
    """Cache of opened media, limited by decoded size rather than file count.

    Every ``get`` checks the file's modified time and size, so a file edited
    on disk is reloaded the next time anything renders.
    """

    def __init__(self, budget_bytes: int = DEFAULT_CACHE_BUDGET,
                 decode_limit: int = DEFAULT_DECODE_LIMIT, box: QSize | None = None):
        self._cache: OrderedDict[str, tuple[tuple[float, int], MediaSource]] = OrderedDict()
        self._errors: dict[str, str] = {}
        self.budget_bytes = budget_bytes
        self.decode_limit = decode_limit
        self.box = QSize(box) if box is not None else None

    def set_decode_limit(self, limit: int, box: QSize | None = None) -> None:
        if limit != self.decode_limit or (box is not None and box != self.box):
            self.decode_limit = limit
            if box is not None:
                self.box = QSize(box)
            self.clear()

    def clear(self) -> None:
        for _, src in self._cache.values():
            src.close()
        self._cache.clear()
        self._errors.clear()

    def stop_live(self) -> None:
        """Playback paused: stop every clip's read-ahead."""
        for _, src in self._cache.values():
            src.stop_live()

    def release_idle(self, idle: float) -> int:
        """Close the files of clips unused for ``idle`` seconds (0 = all that
        aren't playing). Returns how many were closed."""
        return sum(1 for _, src in self._cache.values() if src.release_if_idle(idle))

    @property
    def cached_bytes(self) -> int:
        return sum(src.nbytes for _, src in self._cache.values())

    def __len__(self) -> int:
        return len(self._cache)

    def get(self, path: str) -> MediaSource | None:
        key = _key(path)
        try:
            stamp = _stamp(path)
        except OSError:
            self._errors[key] = f"{os.path.basename(path)}: file not found"
            self._cache.pop(key, None)
            return None
        hit = self._cache.get(key)
        if hit and hit[0] == stamp:
            self._cache.move_to_end(key)
            return hit[1]
        if hit:
            hit[1].close()  # changed on disk: let go of the old file before reopening
        try:
            src = open_media(path, self.decode_limit, self.box)
        except (OSError, MediaError) as exc:
            self._errors[key] = str(exc)
            gone = self._cache.pop(key, None)
            if gone:
                gone[1].close()
            return None
        self._errors.pop(key, None)
        self._cache[key] = (stamp, src)
        self._cache.move_to_end(key)
        self._enforce_budget(keep=key)
        return src

    def _enforce_budget(self, keep: str) -> None:
        total = self.cached_bytes
        for k in list(self._cache.keys()):
            if total <= self.budget_bytes:
                break
            if k == keep:
                continue
            src = self._cache.pop(k)[1]
            total -= src.nbytes
            src.close()

    def is_opaque(self, path: str) -> bool:
        src = self.get(path)
        return bool(src is not None and src.opaque)

    def error(self, path: str) -> str | None:
        return self._errors.get(_key(path))


# Video support (needs PyAV). Imported last because video.py builds on the
# classes above; it adds its file types to VIDEO_EXTENSIONS when PyAV loads.
from . import video as _video  # noqa: E402
