"""Normalize images for the LED player (the first batch tool).

Ported from image_formatter.py 1.0.0. The rules are the same, with fixes:

* Real bit depth is read from the file. A 48-bit PNG used to pass as
  "unchanged"; it is now converted to 24-bit.
* 16-bit greyscale (TIFF, etc.) is scaled to 8 bits instead of clipping to white.
* Colour profiles (Display P3 phone photos, Adobe RGB, CMYK) are converted to
  sRGB, because LED players ignore profiles.
* Transparency that is fully opaque is dropped, so such PNGs stay PNG.
* Grey + alpha PNGs count as having alpha (the spec says PNG has no alpha).
* The face check shrinks before turning (much less time and memory).
* Re-running overwrites the previous output instead of piling up "(1)" copies.
* Downscaling rounds instead of truncating (4100x2161 -> 4096x2159, not 2158).

The player accepts:
    BMP  - 8, 16, 24, 32 bit
    PNG  - 8, 16, 24 bit, no alpha
    JPEG - RGB only
    at most 4096 x 2160, 32 bits per pixel

Originals are never modified. Everything goes to an output folder, including
copies of files that were already fine.
"""
from __future__ import annotations

import io
import os
import shutil
import struct
from dataclasses import dataclass, field
from pathlib import Path

from PIL import Image, ImageCms, ImageOps, UnidentifiedImageError

from .facedetect import RotationDetector, turn

HEIF_OK = False
try:  # iPhone / Android HEIC, HEIF and AVIF
    import pillow_heif
    pillow_heif.register_heif_opener()
    HEIF_OK = True
    if hasattr(pillow_heif, "register_avif_opener"):
        try:
            pillow_heif.register_avif_opener()
        except Exception:
            pass
except Exception:
    pass

Image.MAX_IMAGE_PIXELS = None  # big photos are expected here

INPUT_EXTENSIONS = {
    ".bmp", ".dib", ".png", ".jpg", ".jpeg", ".jpe", ".jfif", ".tif", ".tiff", ".gif", ".webp",
    ".heic", ".heif", ".avif", ".ppm", ".pgm", ".pbm", ".pnm", ".ico", ".tga", ".jp2", ".j2k",
}
MAX_WIDTH, MAX_HEIGHT, MAX_BPP = 4096, 2160, 32
OUTPUT_SUBFOLDER = "output"

BLACK_PIXEL_THRESHOLD = 12       # 0-255: at or below counts as black
BLACK_ROW_RATIO = 0.995          # a row/column must be this black to be trimmed
MIN_CROP_AREA_REDUCTION = 0.005  # only suggest crops that remove > 0.5% of the area

PHOTOGRAPHIC = {"HEIF", "HEIC", "AVIF", "WEBP", "JPEG", "JPEG2000", "TIFF", "TIF", "MPO"}
MODE_BITS = {"1": 1, "L": 8, "P": 8, "LA": 16, "PA": 16, "RGB": 24, "RGBA": 32, "CMYK": 32}
_SRGB = ImageCms.createProfile("sRGB")


@dataclass
class Options:
    convert_formats: bool = True
    to_srgb: bool = True
    bake_exif: bool = True
    detect_rotation: bool = True
    detect_crop: bool = True
    downscale: bool = True
    jpeg_quality: int = 95


# ----------------------------------------------------------------- the files
def gather(folder: str | Path) -> list[Path]:
    """Images directly in ``folder`` (not subfolders), sorted by name."""
    root = Path(folder)
    if not root.is_dir():
        return []
    files = [p for p in root.iterdir()
             if p.is_file() and not p.name.startswith(".") and p.suffix.lower() in INPUT_EXTENSIONS]
    return sorted(files, key=lambda p: p.name.lower())


def shared_stems(files: list[Path]) -> set[str]:
    """Names used by more than one file (photo.heic + photo.jpg): their
    outputs get the source type added so they can't overwrite each other."""
    seen: dict[str, int] = {}
    for p in files:
        seen[p.stem.lower()] = seen.get(p.stem.lower(), 0) + 1
    return {s for s, n in seen.items() if n > 1}


def output_path(src: Path, ext: str, out_dir: Path, shared: set[str]) -> Path:
    stem = src.stem
    if stem.lower() in shared:
        stem = f"{stem} ({src.suffix.lstrip('.').lower()})"
    return out_dir / f"{stem}{ext}"


def file_depth(path: Path, img: Image.Image) -> tuple[int, bool]:
    """(bits per pixel as stored in the file, has an alpha channel).

    Pillow opens 16-bit-per-channel PNGs as ordinary 8-bit RGB, so the mode
    alone can't tell a 48-bit file from a 24-bit one: read the header."""
    fmt = (img.format or "").upper()
    mode_alpha = img.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in img.info
    try:
        if fmt == "PNG":
            with open(path, "rb") as fh:
                head = fh.read(26)
            depth, ctype = head[24], head[25]
            channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}.get(ctype, 3)
            return depth * channels, ctype in (4, 6) or "transparency" in img.info
        if fmt == "BMP":
            with open(path, "rb") as fh:
                head = fh.read(30)
            (hsize,) = struct.unpack_from("<I", head, 14)
            (bits,) = struct.unpack_from("<H", head, 24 if hsize == 12 else 28)
            return bits, img.mode == "RGBA"
        if fmt == "TIFF":
            bps = img.tag_v2.get(258, 8)
            bps = sum(bps) if isinstance(bps, tuple) else int(bps) * int(img.tag_v2.get(277, len(img.getbands())))
            return int(bps), mode_alpha
    except Exception:
        pass
    per_mode = {"1": 1, "L": 8, "P": 8, "LA": 16, "PA": 16, "I;16": 16, "I;16B": 16, "I;16L": 16,
                "RGB": 24, "YCbCr": 24, "RGBA": 32, "CMYK": 32, "I": 32, "F": 32}
    return per_mode.get(img.mode, 32), mode_alpha


def is_supported(fmt: str, mode: str, bits: int, alpha: bool) -> bool:
    if fmt == "BMP":
        return bits in (8, 16, 24, 32)
    if fmt == "PNG":
        return not alpha and bits in (8, 16, 24)
    if fmt == "JPEG":
        return mode == "RGB"
    return False


def choose_target(fmt: str, mode: str, alpha: bool) -> tuple[str, str, str]:
    """(Pillow format, extension, mode) for a file the player can't take."""
    if alpha:
        return "BMP", ".bmp", "RGBA"   # 32-bit BMP keeps transparency (PNG may not have alpha)
    if mode == "CMYK" or fmt in PHOTOGRAPHIC:
        return "JPEG", ".jpg", "RGB"   # photos: small and fast
    return "PNG", ".png", "RGB"         # graphics, palettes, 1-bit, deep PNGs: lossless


def describe(fmt: str, mode: str, bits: int, alpha: bool) -> str:
    """How a source file is named in the log: "PNG 48-bit", "CMYK JPEG"…"""
    if fmt == "JPEG":
        name = {"CMYK": "CMYK JPEG", "L": "greyscale JPEG", "1": "black-and-white JPEG"}.get(mode, "JPEG")
    elif fmt in ("PNG", "BMP", "TIFF"):
        odd = bits > 24 + (8 if alpha else 0) or bits < 8 or (fmt == "TIFF" and bits == 16)
        name = f"{fmt} {bits}-bit" if odd else fmt
    else:
        name = {"HEIF": "HEIC/HEIF", "MPO": "multi-picture JPEG", "JPEG2000": "JPEG 2000"}.get(fmt, fmt or "?")
    return f"{name}{' with transparency' if alpha else ''}"


# ---------------------------------------------------------------- the steps
def to_8bit(img: Image.Image) -> Image.Image:
    """16-bit / 32-bit greyscale -> 8-bit greyscale, scaled (Pillow's convert clips)."""
    if not (img.mode.startswith("I") or img.mode == "F"):
        return img
    import numpy as np
    arr = np.asarray(img)
    if img.mode == "F":
        arr = arr * 255.0 if float(arr.max(initial=0)) <= 1.0 else arr
        out = np.clip(np.rint(arr), 0, 255).astype(np.uint8)
    else:
        arr = arr.astype(np.int64)
        big = int(arr.max(initial=0)) > 255 or img.mode.startswith("I;16")
        out = np.clip((arr + 128) // 257 if big else arr, 0, 255).astype(np.uint8)
    res = Image.fromarray(out, "L")
    res.info = dict(img.info)
    return res


def bake_exif_rotation(img: Image.Image) -> tuple[Image.Image, bool]:
    try:
        orientation = img.getexif().get(274)
    except Exception:
        orientation = None
    if not orientation or orientation == 1:
        return img, False
    try:
        fixed = ImageOps.exif_transpose(img)
    except Exception:
        return img, False
    fixed.info.setdefault("icc_profile", img.info.get("icc_profile"))
    return fixed, True


def to_srgb(img: Image.Image) -> tuple[Image.Image, str | None]:
    """Convert to sRGB using the embedded profile. Returns (image, profile
    name) when converted, (image, None) when there's nothing to do."""
    icc = img.info.get("icc_profile")
    if not icc:
        return img, None
    try:
        src = ImageCms.ImageCmsProfile(io.BytesIO(icc))
        desc = (ImageCms.getProfileDescription(src) or "").strip() or "embedded profile"
    except Exception:
        return img, None
    if "srgb" in desc.lower().replace(" ", ""):
        return img, None
    work, alpha = img, None
    if work.mode in ("P", "PA"):
        work = work.convert("RGBA" if "transparency" in work.info or work.mode == "PA" else "RGB")
    if work.mode == "LA":
        alpha, work = work.getchannel("A"), work.convert("L")
    if work.mode == "1":
        work = work.convert("L")
    try:
        out_mode = "RGBA" if work.mode == "RGBA" else "RGB"
        out = ImageCms.profileToProfile(work, src, _SRGB,
                                        renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
                                        outputMode=out_mode, flags=ImageCms.Flags.BLACKPOINTCOMPENSATION)
    except Exception:
        return img, None
    if alpha is not None:
        out = out.convert("RGBA")
        out.putalpha(alpha)
    out.info = {k: v for k, v in img.info.items() if k != "icc_profile"}
    return out, desc


def drop_opaque_alpha(img: Image.Image) -> tuple[Image.Image, bool]:
    if img.mode in ("RGBA", "LA") and img.getchannel("A").getextrema() == (255, 255):
        return img.convert("RGB" if img.mode == "RGBA" else "L"), True
    return img, False


def detect_black_border_crop(img: Image.Image) -> tuple[int, int, int, int] | None:
    """(left, top, right, bottom) to keep after trimming solid black bars, or None."""
    import numpy as np
    if img.width < 8 or img.height < 8:
        return None
    scale = min(1.0, 1024 / max(img.width, img.height))
    preview = img if scale >= 1.0 else img.resize(
        (max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.BILINEAR)
    arr = np.asarray(preview.convert("L"), dtype=np.uint8)
    black = arr <= BLACK_PIXEL_THRESHOLD
    h, w = arr.shape
    rows, cols = black.mean(axis=1), black.mean(axis=0)
    top = 0
    while top < h and rows[top] >= BLACK_ROW_RATIO:
        top += 1
    bottom = h
    while bottom > top and rows[bottom - 1] >= BLACK_ROW_RATIO:
        bottom -= 1
    left = 0
    while left < w and cols[left] >= BLACK_ROW_RATIO:
        left += 1
    right = w
    while right > left and cols[right - 1] >= BLACK_ROW_RATIO:
        right -= 1
    if right - left < 4 or bottom - top < 4:
        return None                    # all black: leave it
    if (top, left, right, bottom) == (0, 0, w, h):
        return None
    inv = 1.0 / scale
    L = max(0, min(int(round(left * inv)), img.width))
    T = max(0, min(int(round(top * inv)), img.height))
    R = max(L + 1, min(int(round(right * inv)), img.width))
    B = max(T + 1, min(int(round(bottom * inv)), img.height))
    area = img.width * img.height
    if area - (R - L) * (B - T) < area * MIN_CROP_AREA_REDUCTION:
        return None
    return (L, T, R, B)


def rotate_box(box, deg: int | None, size: tuple[int, int]):
    """Where a crop box lands after turning the image ``deg`` clockwise."""
    if box is None or not deg:
        return box
    L, T, R, B = box
    W, H = size
    if deg == 90:
        return (H - B, L, H - T, R)
    if deg == 180:
        return (W - R, H - B, W - L, H - T)
    if deg == 270:
        return (T, W - R, B, W - L)
    return box


def fit_size(w: int, h: int) -> tuple[int, int]:
    scale = min(MAX_WIDTH / w, MAX_HEIGHT / h, 1.0)
    if scale >= 1.0:
        return w, h
    return (max(1, min(MAX_WIDTH, round(w * scale))), max(1, min(MAX_HEIGHT, round(h * scale))))


def maybe_downscale(img: Image.Image) -> tuple[Image.Image, bool]:
    size = fit_size(*img.size)
    if size == img.size:
        return img, False
    if img.mode in ("P", "1"):
        img = img.convert("RGBA" if "transparency" in img.info else ("L" if img.mode == "1" else "RGB"))
    return img.resize(size, Image.LANCZOS), True


# ------------------------------------------------------------- the pipeline
@dataclass
class Prepared:
    """A file loaded and given its automatic fixes, ready to analyse or write."""
    path: Path
    fmt: str = ""
    bits: int = 0
    alpha: bool = False
    image: Image.Image | None = None
    notes: list[str] = field(default_factory=list)
    changed: bool = False
    target: tuple[str, str, str] | None = None   # (format, extension, mode) when converting
    error: str | None = None


@dataclass
class Suggestion:
    """What the face and border checks found, for the review grid."""
    path: Path
    size: tuple[int, int]
    rotation: int | None = None   # clockwise degrees
    faces: int = 0
    crop: tuple | None = None          # box in the unrotated image
    crop_rotated: tuple | None = None  # the same box after the rotation
    thumb: Image.Image | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class FileResult:
    path: Path
    out: Path | None = None
    actions: list[str] = field(default_factory=list)
    changed: bool = False
    error: str | None = None


def prepare(path: Path, opts: Options) -> Prepared:
    prep = Prepared(path=Path(path))
    try:
        img = Image.open(path)
        img.load()
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as exc:
        hint = ""
        if Path(path).suffix.lower() in {".heic", ".heif", ".avif"} and not HEIF_OK:
            hint = " (HEIC/HEIF/AVIF support is missing)"
        prep.error = f"Could not open: {exc}{hint}"
        return prep
    prep.fmt = (img.format or "").upper()
    prep.bits, prep.alpha = file_depth(path, img)
    source_mode = img.mode
    if getattr(img, "n_frames", 1) > 1 and prep.fmt in ("GIF", "WEBP", "PNG", "TIFF"):
        prep.notes.append("Animated or multi-page: first frame only")
    work = to_8bit(img)

    if opts.bake_exif:
        work, did = bake_exif_rotation(work)
        if did:
            prep.notes.append("Applied EXIF rotation")
            prep.changed = True

    if opts.to_srgb:
        work, profile = to_srgb(work)
        if profile:
            prep.notes.append(f"Colours converted from {profile} to sRGB")
            prep.changed = True

    alpha = prep.alpha
    if alpha:
        work, dropped = drop_opaque_alpha(work)
        if dropped:
            alpha = False
            prep.notes.append("Dropped transparency (every pixel was opaque)")
            prep.changed = True

    if opts.convert_formats:
        # A file that is copied as-is keeps its real bit depth; one that is
        # re-saved anyway gets the depth of the image as it is now.
        bits = MODE_BITS.get(work.mode, 32) if prep.changed else prep.bits
        if not is_supported(prep.fmt, work.mode, bits, alpha):
            fmt, ext, mode = choose_target(prep.fmt, work.mode, alpha)
            if work.mode != mode:
                work = work.convert(mode)
            prep.target = (fmt, ext, mode)
            label = {"BMP": "32-bit BMP", "PNG": "PNG 24-bit",
                     "JPEG": "RGB JPEG" if prep.fmt == "JPEG" else "JPEG"}[fmt]
            prep.notes.append(f"Converted {describe(prep.fmt, source_mode, prep.bits, prep.alpha)} → {label}")
            prep.changed = True
        elif prep.changed and prep.bits > MAX_BPP:
            prep.notes.append(f"Saved at {MODE_BITS[work.mode]}-bit (was {prep.bits}-bit)")
    elif opts.downscale and prep.bits > MAX_BPP:
        prep.notes.append(f"Reduced {prep.bits}-bit to 8 bits per channel")
        prep.changed = True

    prep.image = work
    return prep


def analyse(prep: Prepared, opts: Options, detector: RotationDetector | None) -> Suggestion:
    img = prep.image
    sug = Suggestion(path=prep.path, size=img.size, notes=list(prep.notes))
    if opts.detect_rotation and detector is not None:
        try:
            sug.rotation, sug.faces = detector.detect(img)
        except Exception:
            sug.rotation, sug.faces = None, 0
    if opts.detect_crop:
        try:
            sug.crop = detect_black_border_crop(img)
        except Exception:
            sug.crop = None
        sug.crop_rotated = rotate_box(sug.crop, sug.rotation, img.size)
    return sug


def needs_review(sug: Suggestion) -> bool:
    return bool(sug.rotation or sug.crop)


def thumbnail(img: Image.Image, side: int = 256) -> Image.Image:
    t = img.convert("RGBA" if "A" in img.mode or img.mode == "P" else "RGB")
    t.thumbnail((side, side), Image.BILINEAR)
    if t.mode == "RGBA":  # show transparency over black, as an LED would
        bg = Image.new("RGB", t.size, (0, 0, 0))
        bg.paste(t, mask=t.getchannel("A"))
        t = bg
    return t


def _replace(tmp: Path, out: Path, timeout: float = 3.0) -> None:
    """Move the finished file into place. On Windows this fails while any
    program has ``out`` open, including a virus scanner glancing at a file
    that was just written, so retry briefly before giving up."""
    import time
    deadline = time.monotonic() + timeout
    while True:
        try:
            os.replace(tmp, out)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise PermissionError(f"{out.name} is open in another program") from None
            time.sleep(0.1)


def _save(img: Image.Image, fmt: str, out: Path, quality: int) -> None:
    tmp = out.with_name(out.name + ".part")
    kw = {}
    if fmt == "JPEG":
        if img.mode != "RGB":
            img = img.convert("RGB")
        kw["quality"] = quality
    elif fmt == "PNG":
        kw["compress_level"] = 6
    try:
        img.save(tmp, fmt, **kw)
        _replace(tmp, out)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def finalize(prep: Prepared, opts: Options, out_dir: Path, shared: set[str],
             rotation: int | None = None, crop: tuple | None = None, approved: bool = True) -> FileResult:
    """Apply the approved rotation and crop, downscale, and write the file.
    ``crop`` must be in the coordinates of the image *after* ``rotation``."""
    res = FileResult(path=prep.path)
    if prep.error:
        res.error = prep.error
        return res
    img = prep.image
    res.actions = list(prep.notes)
    changed = prep.changed
    tag = " (approved)" if approved else ""
    if rotation:
        img = turn(img, rotation)
        res.actions.append(f"Rotated {rotation}° clockwise{tag}")
        changed = True
    if crop:
        before = img.size
        img = img.crop(crop)
        res.actions.append(f"Cropped black borders {before[0]}×{before[1]} → {img.size[0]}×{img.size[1]}{tag}")
        changed = True
    if opts.downscale:
        img, did = maybe_downscale(img)
        if did:
            res.actions.append(f"Downscaled to {img.size[0]}×{img.size[1]}")
            changed = True
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        if changed:
            if prep.target:
                fmt, ext = prep.target[0], prep.target[1]
            else:
                fmt = prep.fmt if prep.fmt in Image.SAVE else "PNG"
                ext = {"JPEG": ".jpg", "PNG": ".png", "BMP": ".bmp"}.get(fmt, prep.path.suffix.lower())
            res.out = output_path(prep.path, ext, out_dir, shared)
            _save(img, fmt, res.out, opts.jpeg_quality)
        else:
            res.out = output_path(prep.path, prep.path.suffix, out_dir, shared)
            shutil.copy2(prep.path, res.out)
            res.actions = res.actions or ["Unchanged (copied)"]
    except Exception as exc:
        res.error = f"Couldn't write: {exc}"
    res.changed = changed
    return res


def process(path: Path, opts: Options, out_dir: Path, shared: set[str],
            detector: RotationDetector | None = None, accept=lambda sug: (True, True)) -> FileResult:
    """One file start to finish (no GUI). ``accept(sug)`` -> (rotate?, crop?)."""
    prep = prepare(path, opts)
    if prep.error:
        return FileResult(path=Path(path), error=prep.error)
    sug = analyse(prep, opts, detector)
    rot_ok, crop_ok = accept(sug) if needs_review(sug) else (False, False)
    rotation = sug.rotation if rot_ok else None
    box = (sug.crop_rotated if rotation else sug.crop) if crop_ok else None
    return finalize(prep, opts, out_dir, shared, rotation, box)
