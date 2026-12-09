"""Photo carousel for the LED objects (batch tool).

Takes a folder of photos and moves them round an object's sides (zones):

* video: one MP4 that loops. Each photo starts on side 1, slides (or fades) to
  side 2, 3, 4 and then off; a new photo follows it on side 1.
* walk: the same steps as separate images, for the player's own slideshow.
  Image k shows photo k on side 1, photo k-1 on side 2 and so on, so every
  photo visits every side once.
* deal: one photo per side, each photo used once (40 photos on a column make
  10 images).

Photos are stretched to fill each side exactly (no cropping). The column is a
closed shape, so a photo sliding off side 4 meets side 1. Layouts with top and
bottom rows (the corner halves) can be walked several ways (PATHS): row by row
with everything moving left to right (the default: bottom row, then top), both
rows at once, up each side, or a snake.
"""
from __future__ import annotations

import math
import os
import random
import re
import shutil
import tempfile
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image

from . import normalize as N
from .layout import BoothLayout

MODES = {
    "video": "Video: photos move from side to side",
    "walk": "Images: photos move from side to side",
    "deal": "Images: each photo on one side only",
}
ORDERS = {"shuffle": "Shuffle", "name": "File name", "date": "Date taken"}
TRANSITIONS = {"slide": "Slide", "crossfade": "Crossfade"}
# How photos travel on layouts with more than one row (one-row layouts just go side to side).
PATHS = {
    "rows_bottom": "Bottom row, then top row",
    "rows_top": "Top row, then bottom row",
    "together": "Both rows at once",
    "opposite": "Both rows at once, opposite ways",
    "columns": "Up each side in turn",
    "snake": "Snake: along the top, back along the bottom",
}
FLIP = {"right": "left", "left": "right", "up": "down", "down": "up"}
OUTPUT_SUBFOLDER = "carousel"
JPEG_QUALITY = 92
PREVIEW_EVERY = 0.25  # seconds between preview pictures sent to the page


@dataclass
class Options:
    mode: str = "video"
    order: str = "shuffle"
    reverse: bool = False      # walk the sides the other way (side 4 -> 1 on the column)
    path: str = "rows_bottom"  # see PATHS; only used by layouts with more than one row
    transition: str = "slide"
    hold: float = 3.0          # seconds each step stays still (video)
    transition_time: float = 0.7
    fps: int = 30
    seed: int | None = None    # shuffle seed; None = a new order every run


@dataclass(frozen=True)
class Slot:
    """One place on the walk: a zone, its size, where it lands in the file and
    which way pictures move through it."""
    zone: int
    width: int
    height: int
    pieces: tuple[tuple[int, int, int, int, int], ...]  # raster x, y, w, h and x offset inside the zone
    move: str  # "right", "left", "down" or "up"


@dataclass
class Result:
    outputs: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    stopped: bool = False


class CarouselError(Exception):
    pass


# ----------------------------------------------------------------- the walk
def rows(layout: BoothLayout) -> list[list[int]]:
    """Zone indices row by row, top to bottom, each row left to right."""
    ys = sorted({z.y for z in layout.zones})
    return [sorted((i for i, z in enumerate(layout.zones) if z.y == y), key=lambda i: layout.zones[i].x)
            for y in ys]


def has_rows(layout: BoothLayout) -> bool:
    return len(rows(layout)) > 1


def walk(layout: BoothLayout, path: str = "rows_bottom", reverse: bool = False) -> list[list[Slot]]:
    """Lanes of slots in the order photos travel. Usually one lane; "together"
    and "opposite" have one lane per row, all moving at once. ``reverse`` sends
    photos along the same route backwards."""
    rws = rows(layout)
    if len(rws) == 1 or path not in PATHS or path == "snake":
        order = [zi for r, row in enumerate(rws) for zi in (row if r % 2 == 0 else row[::-1])]
        return [_neighbour_slots(layout, order[::-1] if reverse else order, reverse)]
    if path in ("rows_bottom", "rows_top"):     # everything moves left to right, row after row
        lanes = [[(zi, "right") for row in (rws[::-1] if path == "rows_bottom" else rws) for zi in row]]
    elif path == "columns":                     # up each side, then up the next
        xs = sorted({layout.zones[i].x for row in rws for i in row})
        lanes = [[(i, "up") for x in xs
                  for i in sorted((i for i, z in enumerate(layout.zones) if z.x == x),
                                  key=lambda i: -layout.zones[i].y)]]
    else:                                       # every row at once
        lanes = []
        for r, row in enumerate(rws):
            move = "left" if path == "opposite" and r % 2 else "right"
            lanes.append([(zi, move) for zi in (row if move == "right" else row[::-1])])
    if reverse:
        lanes = [[(zi, FLIP[m]) for zi, m in lane[::-1]] for lane in lanes]
    return [[_slot(layout, zi, m) for zi, m in lane] for lane in lanes]


def slots(layout: BoothLayout, reverse: bool = False, path: str = "rows_bottom") -> list[Slot]:
    """All slots, lane after lane."""
    return [s for lane in walk(layout, path, reverse) for s in lane]


def walk_order(layout: BoothLayout, reverse: bool = False, path: str = "rows_bottom") -> list[int]:
    return [s.zone for s in slots(layout, reverse, path)]


def direction_labels(layout: BoothLayout, path: str = "rows_bottom") -> tuple[str, str]:
    """Names for the two directions (forward, reverse)."""
    lanes = walk(layout, path)
    if len(lanes) > 1:
        return (("Top row left to right", "Top row right to left") if path == "opposite"
                else ("Left to right", "Right to left"))
    names = [layout.zones[s.zone].name for s in lanes[0]]
    return f"{names[0]} → {names[-1]}", f"{names[-1]} → {names[0]}"


def _slot(layout: BoothLayout, zi: int, move: str) -> Slot:
    z = layout.zones[zi]
    pieces = tuple((r.x(), r.y(), r.width(), r.height(), off) for r, off in layout.piece_map(z.rect))
    return Slot(zi, z.width, z.height, pieces, move)


def _centre(layout: BoothLayout, i: int) -> tuple[float, float]:
    z = layout.zones[i]
    return z.x + z.width / 2, z.y + z.height / 2


def _neighbour_slots(layout: BoothLayout, path: list[int], reverse: bool) -> list[Slot]:
    """Pictures move from each zone towards the next (the column wraps round)."""
    out = []
    for j, zi in enumerate(path):
        cx, cy = _centre(layout, zi)
        if len(path) == 1:
            dx, dy = 1.0, 0.0
        elif j > 0 or layout.closed:
            px, py = _centre(layout, path[j - 1])  # path[-1] for the first slot of a closed shape
            if layout.closed:  # nearest copy of the previous zone, across the seam if need be;
                # on a tie (two zones round a column) keep to the walking direction
                px = min((px + s for s in (-layout.width, 0, layout.width)),
                         key=lambda x: (round(abs(cx - x), 3), (cx - x < 0) != reverse))
            dx, dy = cx - px, cy - py
        else:  # first slot of an open shape: pictures enter moving towards the next slot
            nx, ny = _centre(layout, path[1])
            dx, dy = nx - cx, ny - cy
        move = ("right" if dx >= 0 else "left") if abs(dx) >= abs(dy) else ("down" if dy > 0 else "up")
        out.append(_slot(layout, zi, move))
    return out


def side_word(layout: BoothLayout) -> str:
    per_face = len(layout.zones) == len(layout.faces) and all(z.face == i for i, z in enumerate(layout.zones))
    return "sides" if per_face else "zones"


def needs(layout: BoothLayout, opts: Options) -> int:
    """Fewest photos that make sense: walking needs one per side so no photo
    shows twice at once."""
    return 1 if opts.mode == "deal" else len(layout.zones)


def lanes_of(layout: BoothLayout, opts: Options) -> int:
    return len(walk(layout, opts.path, opts.reverse))


def steps(photos: int, lanes: int = 1) -> int:
    """Steps before the walk repeats. Each step brings one new photo per lane."""
    return photos // math.gcd(photos, lanes)


def plan_counts(photos: int, layout: BoothLayout, opts: Options) -> tuple[int, float]:
    """(images or video frames, video seconds)."""
    n = len(layout.zones)
    if opts.mode == "deal":
        return math.ceil(photos / n), 0.0
    k = steps(photos, lanes_of(layout, opts))
    if opts.mode == "walk":
        return k, 0.0
    hold, trans = _frames(opts)
    return k * (hold + trans), k * (hold + trans) / opts.fps


def describe(photos: int, layout: BoothLayout, opts: Options) -> str:
    """One line for the page: what a run will make."""
    n, word = len(layout.zones), side_word(layout)
    if photos < needs(layout, opts):
        return f"Needs at least {needs(layout, opts)} photos for {layout.name} (one per {word[:-1]})."
    count, seconds = plan_counts(photos, layout, opts)
    if opts.mode == "deal":
        extra = " The last image reuses photos from the start." if photos % n else ""
        return f"{photos} photos → {count} image{'s' if count != 1 else ''}, one photo per {word[:-1]}.{extra}"
    lanes = lanes_of(layout, opts)
    how = (f"each photo visits all {n} {word}" if lanes == 1 else
           f"{lanes} photos move at once, one per row")
    if opts.mode == "walk":
        return f"{photos} photos → {count} images; {how}."
    m, s = divmod(round(seconds), 60)
    return (f"{photos} photos → one {m}:{s:02d} video that loops; {how} "
            f"({opts.hold:g} s still + {opts.transition_time:g} s {TRANSITIONS[opts.transition].lower()}).")


def _frames(opts: Options) -> tuple[int, int]:
    return max(1, round(opts.hold * opts.fps)), max(1, round(opts.transition_time * opts.fps))


def photo_at(step: int, slot: int, photos: int, lane: int = 0, lanes: int = 1) -> int:
    """Walking: the photo on ``slot`` of ``lane`` at ``step``. Step k starts photo
    k on the first slot (photos k*lanes ... k*lanes+lanes-1 with several lanes)."""
    return (lanes * (step - slot) + lane) % photos


def dealt(image: int, slot: int, photos: int, slots_: int) -> int:
    return (image * slots_ + slot) % photos


# ----------------------------------------------------------------- photos
def _natural(p: Path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def date_taken(path: Path) -> float:
    """When the photo was taken (EXIF), else when the file was last changed."""
    try:
        with Image.open(path) as img:
            exif = img.getexif()
            text = exif.get_ifd(0x8769).get(0x9003) or exif.get(0x0132)
        if text:
            return datetime.strptime(str(text).strip("\x00 ")[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        pass
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0


def order_photos(files: list[Path], order: str, seed: int | None = None) -> list[Path]:
    files = sorted(files, key=_natural)
    if order == "date":
        return sorted(files, key=lambda p: (date_taken(p), _natural(p)))
    if order == "shuffle":
        random.Random(seed).shuffle(files)
    return files


def load_photo(path: Path, sizes: set[tuple[int, int]]) -> dict[tuple[int, int], np.ndarray]:
    """The photo upright, in sRGB, stretched to each size (width, height)."""
    biggest = max(max(w, h) for w, h in sizes)
    with Image.open(path) as img:
        if img.format == "JPEG":
            img.draft(img.mode, (biggest, biggest))  # decode at a reduced size: much quicker
        img.load()
        img, _ = N.bake_exif_rotation(img)
        img, _ = N.to_srgb(img)
        img = N.to_8bit(img)
        if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            img = Image.new("RGB", rgba.size)
            img.paste(rgba, mask=rgba.getchannel("A"))  # transparent parts show black, like the LEDs
        else:
            img = img.convert("RGB")
        return {(w, h): np.asarray(img.resize((w, h), Image.LANCZOS, reducing_gap=3.0)) for w, h in sizes}


class Photos:
    """Loads photos a few steps ahead on background threads and keeps only
    the ones still in use."""

    def __init__(self, files: list[Path], sizes: set[tuple[int, int]], workers: int | None = None):
        self.files, self.sizes = files, sizes
        self.errors: dict[int, str] = {}
        self._pool = ThreadPoolExecutor(max_workers=workers or min(4, os.cpu_count() or 2),
                                        thread_name_prefix="carousel-load")
        self._futures: dict[int, object] = {}

    def want(self, indices) -> None:
        for i in indices:
            if i not in self._futures:
                self._futures[i] = self._pool.submit(self._load, i)

    def keep(self, indices) -> None:
        keep = set(indices)
        for i in [i for i in self._futures if i not in keep]:
            self._futures.pop(i).cancel()

    def get(self, i: int, size: tuple[int, int]) -> np.ndarray:
        self.want([i])
        return self._futures[i].result()[size]

    def close(self) -> None:
        self._pool.shutdown(wait=True, cancel_futures=True)

    def _load(self, i: int):
        try:
            return load_photo(self.files[i], self.sizes)
        except Exception as exc:
            self.errors[i] = f"{type(exc).__name__}: {exc}"
            return {(w, h): np.zeros((h, w, 3), np.uint8) for w, h in self.sizes}


# ----------------------------------------------------------------- pictures
class Canvas:
    """Puts one picture per slot into the layout's file, then applies the
    layout's hardware corrections (mirrored faces), like Compose's export."""

    def __init__(self, layout: BoothLayout, slots_: list[Slot]):
        self.layout, self.slots = layout, slots_
        self.mirrored = [(layout.faces[i].x, layout.faces[i].width) for i in layout.mirrored_faces]

    def compose(self, pictures: list[np.ndarray]) -> np.ndarray:
        out = np.zeros((self.layout.height, self.layout.width, 3), np.uint8)
        for slot, pic in zip(self.slots, pictures):
            zy = self.layout.zones[slot.zone].y
            for x, y, w, h, off in slot.pieces:
                out[y:y + h, x:x + w] = pic[y - zy:y - zy + h, off:off + w]
        for x, w in self.mirrored:
            out[:, x:x + w] = out[:, x:x + w][:, ::-1].copy()
        return out


def ease(t: float) -> float:
    return t * t * (3 - 2 * t)


def between(old: np.ndarray, new: np.ndarray, e: float, kind: str, move: str) -> np.ndarray:
    """One slot part way (``e`` 0..1) from ``old`` to ``new``. Slide: the new
    picture pushes the old one out in the direction pictures travel."""
    if kind == "crossfade":
        return (old * (1 - e) + new * e + 0.5).astype(np.uint8)
    h, w = old.shape[:2]
    if move in ("right", "left"):
        k = min(w, max(0, round(e * w)))
        if move == "right":   # new comes in at the left edge
            return np.concatenate([new[:, w - k:], old[:, :w - k]], axis=1)
        return np.concatenate([old[:, k:], new[:, :k]], axis=1)
    k = min(h, max(0, round(e * h)))
    if move == "down":
        return np.concatenate([new[h - k:], old[:h - k]], axis=0)
    return np.concatenate([old[k:], new[:k]], axis=0)


# ----------------------------------------------------------------- output
def safe_name(text: str) -> str:
    """A file name Windows accepts."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "-", text).strip(" .")
    return re.sub(r"\s+", " ", text) or "Layout"


def output_names(layout: BoothLayout, opts: Options) -> tuple[str, str]:
    """(folder or file name, prefix of numbered images)."""
    base = safe_name(layout.name)
    if opts.mode == "video":
        return f"{base} carousel.mp4", ""
    label = "carousel" if opts.mode == "walk" else "one per side"
    return f"{base} {label}", f"{base} {label}"


def old_outputs(folder: Path, prefix: str) -> list[Path]:
    if not folder.is_dir():
        return []
    pat = re.compile(re.escape(prefix) + r" \d+\.jpg", re.IGNORECASE)
    return sorted(p for p in folder.iterdir() if p.is_file() and pat.fullmatch(p.name))


def discard(path: Path) -> bool:
    """Move a file from an earlier run to the Recycle Bin (delete it if the
    bin isn't available). True if it went to the bin."""
    try:
        from PySide6.QtCore import QFile
        if QFile.moveToTrash(str(path)):
            return True
    except Exception:
        pass
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass  # open somewhere: replacing it below retries, then says so
    return False


def make(files: list[Path], layout: BoothLayout, opts: Options, out_dir: Path,
         progress=None, preview=None, cancel=None) -> Result:
    """Make the carousel for one layout. ``progress(fraction, text)`` and
    ``preview(rgb array)`` report back; ``cancel()`` returning True stops."""
    res = Result()
    progress = progress or (lambda f, t: None)
    cancel = cancel or (lambda: False)
    photos = order_photos(list(files), opts.order, opts.seed)
    if len(photos) < needs(layout, opts):
        raise CarouselError(describe(len(photos), layout, opts))
    lanes = walk(layout, opts.path, opts.reverse)
    sl = [s for lane in lanes for s in lane]
    places = [(l, j) for l, lane in enumerate(lanes) for j in range(len(lane))]  # lane and slot of each
    canvas = Canvas(layout, sl)
    loader = Photos(photos, {(s.width, s.height) for s in sl})
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    last_preview = [0.0]

    def show(rgb, force=False):
        now = time.monotonic()
        if preview and (force or now - last_preview[0] >= PREVIEW_EVERY):
            last_preview[0] = now
            preview(rgb)

    try:
        if opts.mode == "video":
            _make_video(photos, layout, opts, out_dir, sl, places, canvas, loader, res, progress, show, cancel)
        else:
            _make_images(photos, layout, opts, out_dir, sl, places, canvas, loader, res, progress, show, cancel)
    finally:
        loader.close()
    for i, err in sorted(loader.errors.items()):
        res.errors.append(f"{photos[i].name}: couldn't read it ({err}); shown black")
    order = {"shuffle": "shuffled", "name": "in file-name order", "date": "in the order they were taken"}
    route = "; ".join(" → ".join(layout.zones[s.zone].name for s in lane) for lane in lanes)
    how = "dealt onto" if opts.mode == "deal" else "moving"
    res.notes.insert(0, f"{len(photos)} photos {order[opts.order]}, {how} {layout.name}: {route}")
    return res


def _make_images(photos, layout, opts, out_dir, sl, places, canvas, loader, res, progress, show, cancel):
    P, n, L = len(photos), len(sl), len(places) and places[-1][0] + 1
    folder_name, prefix = output_names(layout, opts)
    final = out_dir / folder_name
    # A folder of its own for this run (a stopped run may still be tidying up its own).
    work = Path(tempfile.mkdtemp(prefix=folder_name + " ", suffix=".part", dir=out_dir))
    count = steps(P, L) if opts.mode == "walk" else math.ceil(P / n)
    digits = max(3, len(str(count)))
    if opts.mode == "walk":
        def which(k, i):
            lane, j = places[i]
            return photo_at(k, j, P, lane, L)
    else:
        def which(k, i):
            return dealt(k, i, P, n)
    try:
        for k in range(count):
            if cancel():
                res.stopped = True
                return
            loader.want(which(k + a, i) for a in range(3) for i in range(n))
            loader.keep({which(k + a, i) for a in range(3) for i in range(n)})
            rgb = canvas.compose([loader.get(which(k, i), (s.width, s.height)) for i, s in enumerate(sl)])
            out = work / f"{prefix} {k + 1:0{digits}d}.jpg"
            Image.fromarray(rgb).save(out, "JPEG", quality=JPEG_QUALITY, subsampling=0)
            show(rgb, force=k == 0)
            progress((k + 1) / count, f"Image {k + 1} of {count}")
        old = old_outputs(final, prefix)
        binned = sum(discard(p) for p in old)
        final.mkdir(parents=True, exist_ok=True)
        for f in sorted(work.iterdir()):
            N._replace(f, final / f.name)
            res.outputs.append(final / f.name)
        if old:
            res.notes.append(f"Moved the {len(old)} images from the last run to the Recycle Bin"
                             if binned == len(old) else f"Removed the {len(old)} images from the last run")
        res.notes.append(f"{count} images in “{final.name}”: load the folder as a slideshow on the player")
    finally:
        shutil.rmtree(work, ignore_errors=True)


def _make_video(photos, layout, opts, out_dir, sl, places, canvas, loader, res, progress, show, cancel):
    from . import video
    P, L = len(photos), places[-1][0] + 1

    def at(k):
        return [photo_at(k, j, P, lane, L) for lane, j in places]
    name, _ = output_names(layout, opts)
    final = out_dir / name
    tmp = out_dir / f"{name}.{uuid.uuid4().hex[:8]}.part"
    hold, trans = _frames(opts)
    count = steps(P, L)
    total = count * (hold + trans)
    writer = video.Mp4Writer(str(tmp), layout.width, layout.height, Fraction(opts.fps))
    written = 0
    try:
        for k in range(count):
            ahead = {i for a in range(3) for i in at(k + a)}
            loader.want(sorted(ahead))
            loader.keep(ahead)
            now = [loader.get(i, (s.width, s.height)) for i, s in zip(at(k), sl)]
            nxt = [loader.get(i, (s.width, s.height)) for i, s in zip(at(k + 1), sl)]
            still = canvas.compose(now)
            show(still, force=k == 0)
            for _ in range(hold):
                if cancel():
                    res.stopped = True
                    writer.abort()
                    return
                writer.write_rgb(still)
                written += 1
            for f in range(trans):
                if cancel():
                    res.stopped = True
                    writer.abort()
                    return
                e = ease((f + 1) / (trans + 1))
                rgb = canvas.compose([between(a, b, e, opts.transition, s.move)
                                      for a, b, s in zip(now, nxt, sl)])
                writer.write_rgb(rgb)
                written += 1
                show(rgb)
            progress(written / total, f"Step {k + 1} of {count}")
        writer.close()
        N._replace(tmp, final)
    except BaseException:
        writer.abort()
        raise
    res.outputs.append(final)
    m, s = divmod(round(total / opts.fps), 60)
    res.notes.append(f"“{final.name}”: {m}:{s:02d} at {opts.fps} fps, {layout.width}×{layout.height}; "
                     f"it loops seamlessly")

