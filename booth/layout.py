"""Booth layouts: how one output raster is split into the physical faces of a booth.

The DJ booth is programmed as a single 960 x 384 screen. Reading left to right,
the pixels wrap around the booth: left side, front, right side. Each zone also
records which way its face points, which the 3D mockup uses to fold the
raster into a booth shape.

Extra layouts can be added without touching code: put a ``layouts.json`` next to
the app (or in %APPDATA%\\BoothComposer). See README.md for the format.
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass

from PySide6.QtCore import QRect

LAYOUT_FILE_NAME = "layouts.json"


@dataclass(frozen=True)
class Zone:
    name: str
    x: int
    width: int
    # Direction the LED surface faces, in degrees:
    # 0 = toward the audience (front), -90 = left, 90 = right, 180 = back.
    facing: float = 0.0
    # Hardware correction: flip this zone left-right in the exported file only.
    # Use it when a physical panel is wired mirrored. Artwork and the 3D preview
    # stay as the audience should see them.
    mirror: bool = False


@dataclass(frozen=True)
class BoothLayout:
    name: str
    width: int
    height: int
    zones: tuple[Zone, ...]
    cabinet_w: int = 0  # cabinet size in pixels, for grid lines (0 = unknown)
    cabinet_h: int = 0

    @property
    def zone_count(self) -> int:
        return len(self.zones)

    @property
    def label(self) -> str:
        return f"{self.name} — {self.width}×{self.height}"

    @property
    def zone_widths_label(self) -> str:
        return " | ".join(str(z.width) for z in self.zones)

    @property
    def mirrored_zones(self) -> list[int]:
        return [i for i, z in enumerate(self.zones) if z.mirror]

    def zone_rect(self, i: int) -> QRect:
        z = self.zones[i]
        return QRect(z.x, 0, z.width, self.height)

    def span_rect(self, first: int, last: int) -> QRect:
        a, b = self.zones[first], self.zones[last]
        return QRect(a.x, 0, b.x + b.width - a.x, self.height)

    def zone_at_x(self, x: float) -> int | None:
        for i, z in enumerate(self.zones):
            if z.x <= x < z.x + z.width:
                return i
        if x >= self.width and self.zones:
            return len(self.zones) - 1
        return None

    def span_label(self, first: int, last: int) -> str:
        n = self.zone_count
        if first == 0 and last == n - 1 and n > 1:
            return "All zones (wrap)"
        if first == last:
            return f"{self.zones[first].name} only"
        return " + ".join(self.zones[i].name for i in range(first, last + 1))


def default_layout() -> BoothLayout:
    """The 5-cabinet DJ booth: 1 cabinet per side, 3 across the front."""
    return BoothLayout(
        name="DJ Booth",
        width=960,
        height=384,
        zones=(
            Zone("Left side", 0, 192, -90.0),
            Zone("Front", 192, 576, 0.0),
            Zone("Right side", 768, 192, 90.0),
        ),
        # Assumes square 192 px cabinets (5 wide x 2 tall). Only used for the
        # optional grid lines; change it in layouts.json if that's wrong.
        cabinet_w=192,
        cabinet_h=192,
    )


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


def layout_from_dict(d) -> BoothLayout:
    """Build a layout from parsed JSON, raising LayoutError with a readable reason."""
    if not isinstance(d, dict):
        raise LayoutError(f"each layout must be an object {{...}}, got {type(d).__name__}")
    name = d.get("name", "Custom layout")
    if not isinstance(name, str) or not name.strip():
        raise LayoutError("name must be text")
    height = _as_int(d.get("height"), "height")
    zones_in = d.get("zones")
    if not isinstance(zones_in, list) or not zones_in:
        raise LayoutError("zones must be a non-empty list")
    zones: list[Zone] = []
    x = 0
    for n, zd in enumerate(zones_in, 1):
        if not isinstance(zd, dict):
            raise LayoutError(f"zone {n} must be an object {{...}}")
        w = _as_int(zd.get("width"), f"zone {n} width")
        zname = zd.get("name", f"Zone {n}")
        if not isinstance(zname, str):
            raise LayoutError(f"zone {n} name must be text")
        mirror = zd.get("mirror", False)
        if not isinstance(mirror, bool):
            raise LayoutError(f"zone {n} mirror must be true or false")
        zones.append(Zone(zname, x, w, _as_float(zd.get("facing", 0), f"zone {n} facing"), mirror))
        x += w
    width = _as_int(d.get("width", x), "width")
    if width != x:
        raise LayoutError(f"zone widths add up to {x}, but width is {width}")
    cab = d.get("cabinet", [0, 0])
    if not (isinstance(cab, list) and len(cab) == 2):
        raise LayoutError("cabinet must be [width, height]")
    cab_w = _as_int(cab[0], "cabinet width", 0)
    cab_h = _as_int(cab[1], "cabinet height", 0)
    return BoothLayout(name.strip(), width, height, tuple(zones), cab_w, cab_h)


def layout_to_dict(layout: BoothLayout) -> dict:
    zones = []
    for z in layout.zones:
        zd = {"name": z.name, "width": z.width, "facing": z.facing}
        if z.mirror:
            zd["mirror"] = True
        zones.append(zd)
    return {
        "name": layout.name,
        "width": layout.width,
        "height": layout.height,
        "cabinet": [layout.cabinet_w, layout.cabinet_h],
        "zones": zones,
    }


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
    """Built-in layout plus any from layouts.json files. Returns (layouts, warnings).

    Never raises: a broken file or entry is skipped with a warning, and the
    built-in DJ booth is always available.
    """
    layouts: dict[str, BoothLayout] = {}
    builtin = default_layout()
    layouts[builtin.name] = builtin
    warnings: list[str] = []
    for path in layout_file_candidates():
        try:
            if not os.path.isfile(path):
                continue
            with open(path, "r", encoding="utf-8-sig") as fh:
                data = json.load(fh)
        except (OSError, ValueError) as exc:
            warnings.append(f"Couldn't read {path}: {exc}. Using the built-in layout instead.")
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
