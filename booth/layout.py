"""Layouts: how one output raster maps onto an LED object, and where images go.

Two separate ideas:

* **Faces** are the physical sides (booth front, a column side, one half of a
  corner). Each face is a full-height strip of the raster, records which way it
  points (for the 3D preview) and can be mirrored in the export (hardware fix).
* **Zones** are where you drop images. By default there's one zone per face,
  but a layout can define its own: two sides per zone, or top and bottom
  halves. Zones are rectangles on the *unwrapped surface*: x runs left to right
  around the object. On a closed object (a 4-sided column) a zone may run past
  the right edge of the file and continue at the left edge, e.g. sides 4+1.

An image can cover several zones when together they form a rectangle on that
surface (``span_options``). On a column that includes pairs across the 4→1 seam.

Extra layouts can be added without code: put a ``layouts.json`` next to the
app (or in %APPDATA%\\BoothComposer). See README.md for the format.
"""
from __future__ import annotations

import json
import math
import os
import sys
from dataclasses import dataclass, field
from functools import lru_cache

from PySide6.QtCore import QRect

LAYOUT_FILE_NAME = "layouts.json"


@dataclass(frozen=True)
class Face:
    name: str
    x: int
    width: int
    # Direction the LED surface faces, in degrees:
    # 0 = toward the audience (front), -90 = left, 90 = right, 180 = back.
    facing: float = 0.0
    # Hardware correction: flip this face left-right in the exported file only.
    # Use it when a physical panel is wired mirrored. Artwork and the 3D preview
    # stay as the audience should see them.
    mirror: bool = False


@dataclass(frozen=True)
class Zone:
    name: str
    x: int        # on the unwrapped surface; may run past the file's right edge on a closed object
    y: int
    width: int
    height: int
    row: str = ""    # e.g. "Top" in a split layout (used to word span labels)
    face: int = -1   # the face this zone sits on, or -1 if it covers more than one

    @property
    def rect(self) -> QRect:
        return QRect(self.x, self.y, self.width, self.height)


@dataclass(frozen=True)
class SpanOption:
    zones: tuple[int, ...]           # sorted zone indices
    order: tuple[int, ...]           # the same zones, left to right / top to bottom on the surface
    box: tuple[int, int, int, int]   # surface rectangle x, y, w, h

    @property
    def rect(self) -> QRect:
        return QRect(*self.box)


@dataclass(frozen=True)
class BoothLayout:
    name: str
    width: int
    height: int
    faces: tuple[Face, ...]
    zones: tuple[Zone, ...] = ()
    cabinet_w: int = 0  # cabinet size in pixels, for grid lines (0 = unknown)
    cabinet_h: int = 0
    closed: bool = False  # faces go all the way round (the last face meets the first)

    def __post_init__(self):
        if not self.zones:  # one full-height zone per face
            object.__setattr__(self, "zones", tuple(
                Zone(f.name, f.x, 0, f.width, self.height, "", i) for i, f in enumerate(self.faces)))

    # ------------------------------------------------------------ basics
    @property
    def zone_count(self) -> int:
        return len(self.zones)

    @property
    def all_zones(self) -> tuple[int, ...]:
        return tuple(range(len(self.zones)))

    @property
    def label(self) -> str:
        return f"{self.name} — {self.width}×{self.height}"

    @property
    def portrait(self) -> bool:
        return self.height > self.width

    @property
    def single_row(self) -> bool:
        """Every zone is full height (no top/bottom split)."""
        return all(z.y == 0 and z.height == self.height for z in self.zones)

    @property
    def zones_label(self) -> str:
        if self.single_row and all(z.x + z.width <= self.width for z in self.zones):
            return "zones " + " | ".join(str(z.width) for z in self.zones)
        return f"{self.zone_count} zones"

    @property
    def mirrored_faces(self) -> list[int]:
        return [i for i, f in enumerate(self.faces) if f.mirror]

    def face_rect(self, i: int) -> QRect:
        f = self.faces[i]
        return QRect(f.x, 0, f.width, self.height)

    # ------------------------------------------------- surface <-> raster
    def pieces(self, rect: QRect) -> list[QRect]:
        """Raster rectangles that a surface rectangle lands on (two if it wraps)."""
        if not self.closed:
            r = rect.intersected(QRect(0, 0, self.width, self.height))
            return [r] if not r.isEmpty() else []
        out = []
        x0, x1 = rect.left(), rect.left() + rect.width()
        k = math.floor(x0 / self.width)
        while k * self.width < x1:
            seg0, seg1 = max(x0, k * self.width), min(x1, (k + 1) * self.width)
            if seg1 > seg0:
                out.append(QRect(seg0 - k * self.width, rect.top(), seg1 - seg0, rect.height()))
            k += 1
        return out

    def piece_map(self, rect: QRect) -> list[tuple[QRect, int]]:
        """(raster rectangle, x offset inside ``rect``) for each piece of a surface rect."""
        out = []
        for r in self.pieces(rect):
            if not self.closed:
                out.append((r, r.left() - rect.left()))
                continue
            # find which wrap this piece came from
            k = math.floor(rect.left() / self.width)
            while True:
                sx = r.left() + k * self.width
                if rect.left() <= sx < rect.left() + rect.width():
                    out.append((r, sx - rect.left()))
                    break
                k += 1
        return out

    def zone_pieces(self, i: int) -> list[QRect]:
        return self.pieces(self.zones[i].rect)

    def zone_rect(self, i: int) -> QRect:
        """The zone's first raster piece (the whole zone unless it wraps)."""
        return self.zone_pieces(i)[0]

    def zone_at(self, x: float, y: float) -> int | None:
        for i in range(len(self.zones)):
            for r in self.zone_pieces(i):
                if r.left() <= x < r.left() + r.width() and r.top() <= y < r.top() + r.height():
                    return i
        return None

    def zone_at_x(self, x: float) -> int | None:  # single-row layouts
        x = min(max(x, 0), self.width - 1)
        return self.zone_at(x, 0)

    # ------------------------------------------------------------- spans
    def span_options(self, zone: int) -> list[SpanOption]:
        """Every group of zones containing ``zone`` that one image can cover,
        smallest first."""
        return [o for o in _span_table(self) if zone in o.zones]

    def is_valid_span(self, zones) -> bool:
        return _span_lookup(self).get(tuple(sorted(set(zones)))) is not None

    def surface_rect(self, zones) -> QRect:
        key = tuple(sorted(set(zones)))
        opt = _span_lookup(self).get(key)
        if opt is not None:
            return opt.rect
        r = QRect()
        for i in key:
            r = r.united(self.zones[i].rect)
        return r

    def seam_target(self, side: str, y: float) -> tuple[int, int] | None:
        """Wrap pads on a closed shape. "right" is just past the right edge of the
        file (the start, continuing round); "left" is just before the left edge.
        Returns (zone, shift) where shift places that zone on the surface next to
        the edge the pointer came from."""
        if not self.closed:
            return None
        sx = self.width + 0.5 if side == "right" else -0.5
        for i, z in enumerate(self.zones):
            for shift in (-self.width, 0, self.width):
                if z.x + shift <= sx < z.x + shift + z.width and z.y <= y < z.y + z.height:
                    return i, shift
        return None

    def sweep_span(self, anchor: int, current: int, shift: int = 0) -> tuple[int, ...]:
        """Zones an image covers when you Shift-drag from ``anchor`` to ``current``.

        The smallest group that forms one rectangle and holds both. ``shift``
        says where ``current`` sits on the surface (non-zero when the pointer
        reached it through a wrap pad, i.e. across the seam).
        """
        if anchor == current and shift == 0:
            return (anchor,)
        a = self.zones[anchor].rect
        c = self.zones[current].rect.translated(shift, 0)
        best = None
        shifts = (-self.width, 0, self.width) if self.closed else (0,)
        for opt in self.span_options(anchor):
            if current not in opt.zones:
                continue
            for k in shifts:
                box = opt.rect.translated(k, 0)
                if box.contains(a) and box.contains(c):
                    score = (box.width() * box.height(), len(opt.zones))
                    if best is None or score < best[0]:
                        best = (score, opt.zones)
                    break
        return best[1] if best else self.all_zones

    def span_rect(self, first: int, last: int) -> QRect:  # compatibility helper
        return self.surface_rect(range(first, last + 1))

    def span_order(self, zones) -> tuple[int, ...]:
        key = tuple(sorted(set(zones)))
        opt = _span_lookup(self).get(key)
        return opt.order if opt else key

    def span_label(self, zones, last: int | None = None) -> str:
        if isinstance(zones, int):
            zones = range(zones, (zones if last is None else last) + 1)
        key = tuple(sorted(set(zones)))
        n = self.zone_count
        if len(key) == n and n > 1:
            return "All zones (wrap)"
        if len(key) == 1:
            return f"{self.zones[key[0]].name} only"
        zs = [self.zones[i] for i in self.span_order(key)]
        rows = {z.row for z in zs}
        faces = {z.face for z in zs}
        if len(rows) == 1 and "" not in rows and -1 not in faces:
            return f"{zs[0].row}: " + " + ".join(self.faces[z.face].name for z in zs)
        if len(faces) == 1 and -1 not in faces:
            return f"{self.faces[zs[0].face].name}, full height"
        return " + ".join(z.name for z in zs)


def _rect_inside(inner: tuple, outer: tuple) -> bool:
    ix, iy, iw, ih = inner
    ox, oy, ow, oh = outer
    return ox <= ix and oy <= iy and ix + iw <= ox + ow and iy + ih <= oy + oh


def _overlap_area(a: tuple, b: tuple) -> int:
    w = min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0])
    h = min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0


@lru_cache(maxsize=64)
def _span_table(layout: BoothLayout) -> tuple[SpanOption, ...]:
    """All zone groups that tile a rectangle on the surface (wrapping on closed objects)."""
    W = layout.width
    shifts = (-W, 0, W) if layout.closed else (0,)
    tiles = [(i, (z.x + s, z.y, z.width, z.height)) for i, z in enumerate(layout.zones) for s in shifts]
    xs = sorted({t[1][0] for t in tiles} | {t[1][0] + t[1][2] for t in tiles})
    ys = sorted({t[1][1] for t in tiles} | {t[1][1] + t[1][3] for t in tiles})
    found: dict[tuple[int, ...], SpanOption] = {}
    for a, x0 in enumerate(xs):
        for x1 in xs[a + 1:]:
            if x1 - x0 > W:
                break
            for b, y0 in enumerate(ys):
                for y1 in ys[b + 1:]:
                    box = (x0, y0, x1 - x0, y1 - y0)
                    inside, broken = [], False
                    for i, t in tiles:
                        ov = _overlap_area(t, box)
                        if not ov:
                            continue
                        if not _rect_inside(t, box):
                            broken = True
                            break
                        inside.append((i, t))
                    if broken or not inside:
                        continue
                    ids = [i for i, _ in inside]
                    if len(set(ids)) != len(ids):
                        continue
                    if sum(t[2] * t[3] for _, t in inside) != box[2] * box[3]:
                        continue
                    key = tuple(sorted(ids))
                    # canonical position: start inside the file (0 <= x < W), leftmost
                    if key in found:
                        old = found[key].box[0]
                        better = (0 <= x0 < W) and (not (0 <= old < W) or x0 < old)
                        if not better:
                            continue
                    order = tuple(i for i, t in sorted(inside, key=lambda it: (it[1][1], it[1][0])))
                    found[key] = SpanOption(key, order, box)
    return tuple(sorted(found.values(), key=lambda o: (len(o.zones), o.box[1], o.box[0])))


@lru_cache(maxsize=64)
def _span_lookup(layout: BoothLayout) -> dict:
    return {o.zones: o for o in _span_table(layout)}


# ------------------------------------------------------------------ built-ins
def _faces(names, widths, facings) -> tuple[Face, ...]:
    out, x = [], 0
    for n, w, f in zip(names, widths, facings):
        out.append(Face(n, x, w, float(f)))
        x += w
    return tuple(out)


def default_layout() -> BoothLayout:
    """The 5-cabinet DJ booth: 1 cabinet per side, 3 across the front."""
    return BoothLayout(
        name="DJ Booth", width=960, height=384,
        faces=_faces(("Left side", "Front", "Right side"), (192, 576, 192), (-90, 0, 90)),
        # Assumes square 192 px cabinets (5 wide x 2 tall). Only used for the
        # optional grid lines; change it in layouts.json if that's wrong.
        cabinet_w=192, cabinet_h=192)


COLUMN_FACES = _faces(("Side 1", "Side 2", "Side 3", "Side 4"), (320,) * 4, (0, 90, 180, -90))
CORNER_FACES = _faces(("Side 1", "Side 2"), (320, 320), (-45, 45))  # outside corner, edge towards you


def column_layout() -> BoothLayout:
    return BoothLayout("Column (4 sides)", 1280, 960, COLUMN_FACES, cabinet_w=320, cabinet_h=320,
                       closed=True)


def column_pairs_layout(offset: int) -> BoothLayout:
    """Two images, each across two neighbouring sides. offset 0: 1+2 / 3+4; 1: 2+3 / 4+1."""
    zones = []
    for k in range(2):
        a = (2 * k + offset) % 4
        b = (a + 1) % 4
        zones.append(Zone(f"Sides {a + 1}+{b + 1}", COLUMN_FACES[a].x, 0, 640, 960))
    name = "Column, sides 1+2 / 3+4" if offset == 0 else "Column, sides 2+3 / 4+1"
    return BoothLayout(name, 1280, 960, COLUMN_FACES, tuple(zones), 320, 320, closed=True)


def corner_layout() -> BoothLayout:
    return BoothLayout("Corner (2 sides)", 640, 1920, CORNER_FACES, cabinet_w=320, cabinet_h=320)


def corner_halves_layout() -> BoothLayout:
    zones = []
    for row, y in (("Top", 0), ("Bottom", 960)):
        for i, f in enumerate(CORNER_FACES):
            zones.append(Zone(f"{f.name} {row.lower()}", f.x, y, f.width, 960, row, i))
    return BoothLayout("Corner, top/bottom halves", 640, 1920, CORNER_FACES, tuple(zones), 320, 320)


def builtin_layouts() -> list[BoothLayout]:
    # Pairs of column sides are made by Shift-sweeping across zones, so the
    # "Column, sides 1+2 / 3+4" style layouts aren't built in any more
    # (column_pairs_layout still shows how to define one in layouts.json).
    return [default_layout(), column_layout(), corner_layout(), corner_halves_layout()]


# ----------------------------------------------------------------- JSON
class LayoutError(ValueError):
    pass


def _as_int(value, what: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value != int(value):
        raise LayoutError(f"{what} must be a whole number (got {value!r})")
    value = int(value)
    if value < minimum:
        raise LayoutError(f"{what} must be at least {minimum} (got {value})")
    return value


def _as_float(value, what: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LayoutError(f"{what} must be a number (got {value!r})")
    return float(value)


def _walk_closes(faces: tuple[Face, ...]) -> bool:
    """Do the faces go all the way round and meet where they started?"""
    if len(faces) < 3:
        return False
    x = z = 0.0
    for f in faces:
        phi = math.radians(f.facing)
        x += math.cos(phi) * f.width
        z += -math.sin(phi) * f.width
    return math.hypot(x, z) < 1.0


def _parse_faces(items, kind: str) -> tuple[list[Face], int]:
    if not isinstance(items, list) or not items:
        raise LayoutError(f"{kind} must be a non-empty list")
    faces, x = [], 0
    for n, fd in enumerate(items, 1):
        if not isinstance(fd, dict):
            raise LayoutError(f"{kind[:-1]} {n} must be an object {{...}}")
        w = _as_int(fd.get("width"), f"{kind[:-1]} {n} width")
        name = fd.get("name", f"Side {n}")
        if not isinstance(name, str):
            raise LayoutError(f"{kind[:-1]} {n} name must be text")
        mirror = fd.get("mirror", False)
        if not isinstance(mirror, bool):
            raise LayoutError(f"{kind[:-1]} {n} mirror must be true or false")
        faces.append(Face(name, x, w, _as_float(fd.get("facing", 0), f"{kind[:-1]} {n} facing"), mirror))
        x += w
    return faces, x


def _check_tiling(zones: list[Zone], width: int, height: int, closed: bool) -> None:
    for n, z in enumerate(zones, 1):
        if z.y < 0 or z.y + z.height > height:
            raise LayoutError(f"zone {n} ({z.name}) runs past the top or bottom")
        if not 0 <= z.x < width:
            raise LayoutError(f"zone {n} ({z.name}) must start inside the image (0 to {width - 1})")
        if z.x + z.width > width and not closed:
            raise LayoutError(f"zone {n} ({z.name}) runs past the right edge (only allowed when the "
                              "faces go all the way round)")
        if z.width > width:
            raise LayoutError(f"zone {n} ({z.name}) is wider than the image")
    shifts = (-width, 0, width) if closed else (0,)
    for a in range(len(zones)):
        for b in range(a + 1, len(zones)):
            ra = (zones[a].x, zones[a].y, zones[a].width, zones[a].height)
            for s in shifts:
                rb = (zones[b].x + s, zones[b].y, zones[b].width, zones[b].height)
                if _overlap_area(ra, rb):
                    raise LayoutError(f"zones {zones[a].name!r} and {zones[b].name!r} overlap")
    if sum(z.width * z.height for z in zones) != width * height:
        raise LayoutError("zones must cover the whole image exactly")


def layout_from_dict(d) -> BoothLayout:
    """Build a layout from parsed JSON, raising LayoutError with a readable reason.

    Older files list the physical sides under "zones" (name, width, facing,
    mirror); newer ones use "faces" for those and may add "zones" as
    rectangles, or "split_rows" to cut every side into equal rows.
    """
    if not isinstance(d, dict):
        raise LayoutError(f"each layout must be an object {{...}}, got {type(d).__name__}")
    name = d.get("name", "Custom layout")
    if not isinstance(name, str) or not name.strip():
        raise LayoutError("name must be text")
    height = _as_int(d.get("height"), "height")
    legacy = "faces" not in d
    faces, total = _parse_faces(d.get("zones") if legacy else d.get("faces"), "zones" if legacy else "faces")
    width = _as_int(d.get("width", total), "width")
    if width != total:
        raise LayoutError(f"{'zone' if legacy else 'face'} widths add up to {total}, but width is {width}")
    cab = d.get("cabinet", [0, 0])
    if not (isinstance(cab, list) and len(cab) == 2):
        raise LayoutError("cabinet must be [width, height]")
    cab_w = _as_int(cab[0], "cabinet width", 0)
    cab_h = _as_int(cab[1], "cabinet height", 0)
    closed_in = d.get("closed")
    if closed_in is not None and not isinstance(closed_in, bool):
        raise LayoutError("closed must be true or false")
    closed = _walk_closes(tuple(faces)) if closed_in is None else closed_in

    zones: list[Zone] = []
    if not legacy and "split_rows" in d:
        rows = d["split_rows"]
        if not (isinstance(rows, list) and rows and all(isinstance(r, str) for r in rows)):
            raise LayoutError('split_rows must be a list of row names, e.g. ["Top", "Bottom"]')
        if height % len(rows):
            raise LayoutError(f"height {height} can't be split into {len(rows)} equal rows")
        rh = height // len(rows)
        for r, row in enumerate(rows):
            for i, f in enumerate(faces):
                zones.append(Zone(f"{f.name} {row.lower()}", f.x, r * rh, f.width, rh, row, i))
    elif not legacy and "zones" in d:
        items = d["zones"]
        if not isinstance(items, list) or not items:
            raise LayoutError("zones must be a non-empty list")
        for n, zd in enumerate(items, 1):
            if not isinstance(zd, dict):
                raise LayoutError(f"zone {n} must be an object {{...}}")
            zname = zd.get("name", f"Zone {n}")
            row = zd.get("row", "")
            if not isinstance(zname, str) or not isinstance(row, str):
                raise LayoutError(f"zone {n} name and row must be text")
            zw = _as_int(zd.get("width"), f"zone {n} width")
            zh = _as_int(zd.get("height", height), f"zone {n} height")
            zx = _as_int(zd.get("x", 0), f"zone {n} x", 0)
            zy = _as_int(zd.get("y", 0), f"zone {n} y", 0)
            face = next((i for i, f in enumerate(faces) if f.x <= zx and zx + zw <= f.x + f.width), -1)
            zones.append(Zone(zname, zx, zy, zw, zh, row, face))
        _check_tiling(zones, width, height, closed)
    return BoothLayout(name.strip(), width, height, tuple(faces), tuple(zones), cab_w, cab_h, closed)


def layout_to_dict(layout: BoothLayout) -> dict:
    faces = []
    for f in layout.faces:
        fd = {"name": f.name, "width": f.width, "facing": f.facing}
        if f.mirror:
            fd["mirror"] = True
        faces.append(fd)
    d = {"name": layout.name, "width": layout.width, "height": layout.height,
         "cabinet": [layout.cabinet_w, layout.cabinet_h], "faces": faces}
    if layout.closed != _walk_closes(layout.faces):
        d["closed"] = layout.closed
    default_zones = BoothLayout(layout.name, layout.width, layout.height, layout.faces).zones
    if layout.zones != default_zones:
        d["zones"] = [{"name": z.name, "x": z.x, "y": z.y, "width": z.width, "height": z.height,
                       **({"row": z.row} if z.row else {})} for z in layout.zones]
    return d


def app_dir() -> str:
    """Folder the app runs from (next to the .exe when packaged)."""
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def user_config_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "BoothComposer")


def layout_file_candidates() -> list[str]:
    return [os.path.join(app_dir(), LAYOUT_FILE_NAME),
            os.path.join(user_config_dir(), LAYOUT_FILE_NAME)]


def load_layouts() -> tuple[list[BoothLayout], list[str]]:
    """Built-in layouts plus any from layouts.json files. Returns (layouts, warnings).

    Never raises: a broken file or entry is skipped with a warning, and the
    built-in layouts are always available.
    """
    layouts: dict[str, BoothLayout] = {lay.name: lay for lay in builtin_layouts()}
    warnings: list[str] = []
    for path in layout_file_candidates():
        try:
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8-sig") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            warnings.append(f"Couldn't read {path}: {exc}. Using the built-in layouts instead.")
            continue
        if isinstance(data, dict):
            entries = data.get("layouts", [])
        else:
            entries = data
        if not isinstance(entries, list):
            warnings.append(f"{path}: \"layouts\" must be a list [...]. File ignored.")
            continue
        for n, entry in enumerate(entries, 1):
            label = entry.get("name") if isinstance(entry, dict) else None
            label = repr(label) if isinstance(label, str) else f"#{n}"
            try:
                lay = layout_from_dict(entry)
            except LayoutError as exc:
                warnings.append(f"{path}: skipped layout {label} ({exc})")
                continue
            except Exception as exc:  # anything unexpected: still never block startup
                warnings.append(f"{path}: skipped layout {label} ({type(exc).__name__}: {exc})")
                continue
            layouts[lay.name] = lay  # same name replaces the built-in
    return list(layouts.values()), warnings
