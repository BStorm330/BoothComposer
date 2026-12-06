"""The composition being built: which media sits in which zone(s), and how it's fitted.

Placements are stacked: later ones draw on top. A placement covers a set of
zones that together form a rectangle on the layout's surface: one zone, or a
span such as "all zones", "sides 4+1" (wrapping round a column) or "top half
across the corner". A span can be removed from single zones (``hidden``)
without disturbing the rest of it.

A placement is dropped once fully opaque placements above it cover every zone
it shows. Transparent artwork never hides what's beneath it, so a logo with
alpha keeps the wrap behind it.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, replace
from typing import Callable, Iterable

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor

from .layout import BoothLayout

FIT_STRETCH = "stretch"
FIT_FILL = "fill"
FIT_FIT = "fit"

FIT_MODES = [
    (FIT_STRETCH, "Stretch to zone"),
    (FIT_FILL, "Crop to fill"),
    (FIT_FIT, "Fit (letterbox)"),
]
FIT_SHORT = {FIT_STRETCH: "Stretch", FIT_FILL: "Fill", FIT_FIT: "Fit"}


def normalize_path(path: str) -> str:
    """One spelling per file. Drops from Explorer arrive as C:/x/y.png (via
    QUrl), dialogs and the bucket give C:\\x\\y.png. Store them all the same way."""
    return os.path.normpath(os.path.abspath(path))


def zone_set(zones: int | Iterable[int], last: int | None = None) -> tuple[int, ...]:
    """Accepts a zone index, a first..last range (two ints) or any iterable."""
    if isinstance(zones, int):
        return tuple(range(zones, (zones if last is None else last) + 1))
    return tuple(sorted(set(int(z) for z in zones)))


@dataclass
class Placement:
    path: str
    zones: tuple[int, ...]
    fit: str = FIT_STRETCH
    flip_h: bool = False
    # Zones inside the span where this placement isn't drawn ("removed from
    # this zone only"). The image still lays out across the whole span.
    hidden: tuple[int, ...] = ()
    # Reserved for video: start offset / loop settings will live here.

    def spans(self, zone: int) -> bool:
        """Zone is one of this placement's zones (whether shown or hidden)."""
        return zone in self.zones

    def covers(self, zone: int) -> bool:
        """Zone actually shows this placement."""
        return zone in self.zones and zone not in self.hidden

    def visible_zones(self) -> list[int]:
        return [z for z in self.zones if z not in self.hidden]

    @property
    def is_span(self) -> bool:
        return len(self.zones) > 1

    @property
    def first(self) -> int:
        return self.zones[0]

    @property
    def last(self) -> int:
        return self.zones[-1]


class Composition(QObject):
    changed = Signal()

    UNDO_LIMIT = 200

    def __init__(self, layout: BoothLayout, parent: QObject | None = None,
                 is_opaque: Callable[[str], bool] | None = None):
        super().__init__(parent)
        self.layout = layout
        # Tells whether a file has no transparent pixels. Unknown = not opaque,
        # so nothing gets dropped that might still show through.
        self.is_opaque = is_opaque
        self.placements: list[Placement] = []
        self.background = QColor(0, 0, 0)  # letterbox colour
        self._undo: list[tuple] = []
        self._redo: list[tuple] = []

    # ------------------------------------------------------------------ queries
    def top_index(self, zone: int) -> int | None:
        for i in range(len(self.placements) - 1, -1, -1):
            if self.placements[i].covers(zone):
                return i
        return None

    def top(self, zone: int) -> Placement | None:
        i = self.top_index(zone)
        return None if i is None else self.placements[i]

    def empty_zones(self) -> list[int]:
        return [z for z in range(self.layout.zone_count) if self.top_index(z) is None]

    def used_paths(self) -> list[str]:
        return [p.path for p in self.placements]

    def hidden_span_index(self, zone: int) -> int | None:
        """Topmost span that was removed from ``zone`` only (to offer "restore")."""
        for i in range(len(self.placements) - 1, -1, -1):
            p = self.placements[i]
            if p.spans(zone) and zone in p.hidden:
                return i
        return None

    def span_noun(self, pl: Placement) -> str:
        n = self.layout.zone_count
        return "wrap" if len(pl.zones) == n and n > 1 else "span"

    # --------------------------------------------------------------- undo/redo
    def _snapshot(self) -> tuple:
        return ([replace(p) for p in self.placements], QColor(self.background))

    def _restore(self, snap: tuple) -> None:
        self.placements = [replace(p) for p in snap[0]]
        self.background = QColor(snap[1])

    def _checkpoint(self) -> None:
        self._undo.append(self._snapshot())
        if len(self._undo) > self.UNDO_LIMIT:
            self._undo.pop(0)
        self._redo.clear()

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> None:
        if not self._undo:
            return
        self._redo.append(self._snapshot())
        self._restore(self._undo.pop())
        self.changed.emit()

    def redo(self) -> None:
        if not self._redo:
            return
        self._undo.append(self._snapshot())
        self._restore(self._redo.pop())
        self.changed.emit()

    # ------------------------------------------------------------------ helpers
    def _bring_to_top(self, pl: Placement, replacing: int | None = None) -> None:
        """Put ``pl`` on top of the stack and drop anything it fully hides.

        ``replacing`` is the index of the placement ``pl`` is an edited copy of.
        """
        if replacing is not None:
            del self.placements[replacing]
        self.placements = [p for p in self.placements if p is not pl]
        self.placements.append(pl)
        self._prune_hidden()

    def _hides_beneath(self, p: Placement) -> bool:
        """Does ``p`` completely block what's under it in the zones it shows?"""
        if p.fit == FIT_FIT:
            return True  # letterbox paints the whole zone in the (opaque) background colour
        if self.is_opaque is None:
            return False
        try:
            return bool(self.is_opaque(p.path))
        except Exception:
            return False

    def _prune_hidden(self) -> None:
        """Drop placements that can't be seen: nothing left to show, or every
        zone they show sits under fully opaque artwork."""
        covered: set[int] = set()
        keep: list[Placement] = []
        for p in reversed(self.placements):
            zones = set(p.visible_zones())
            if not zones or zones <= covered:
                continue
            keep.append(p)
            if self._hides_beneath(p):
                covered |= zones
        keep.reverse()
        self.placements = keep

    def _zones(self, zones, last=None) -> tuple[int, ...]:
        key = zone_set(zones, last)
        n = self.layout.zone_count
        if not key or key[0] < 0 or key[-1] >= n:
            raise ValueError(f"zones {key} out of range for {self.layout.name}")
        if not self.layout.is_valid_span(key):
            raise ValueError(f"zones {key} don't form one rectangle in {self.layout.name}")
        return key

    # ------------------------------------------------------------------- edits
    def place(self, path: str, zones, last: int | None = None, fit: str = FIT_STRETCH,
              flip_h: bool = False) -> None:
        """New image in zone(s), using exactly the given fit/flip (the toolbar's
        "New drops" setting). Use ``replace_path`` to keep an image's settings.
        ``zones``: one index, a first..last pair, or a set of zones."""
        key = self._zones(zones, last)
        self._checkpoint()
        self._bring_to_top(Placement(normalize_path(path), key, fit, flip_h))
        self.changed.emit()

    def place_many(self, paths: list[str], start_zone: int, fit: str = FIT_STRETCH) -> int:
        """Drop several files: they fill consecutive zones from ``start_zone``."""
        n = self.layout.zone_count
        paths = paths[: max(0, n - start_zone)]
        if not paths:
            return 0
        self._checkpoint()
        for offset, path in enumerate(paths):
            z = start_zone + offset
            self._bring_to_top(Placement(normalize_path(path), (z,), fit, False))
        self.changed.emit()
        return len(paths)

    def set_fit(self, index: int, fit: str) -> None:
        pl = self.placements[index]
        if pl.fit == fit:
            return
        self._checkpoint()
        self.placements[index] = replace(pl, fit=fit)
        self.changed.emit()

    def set_fit_all(self, fit: str) -> bool:
        if all(p.fit == fit for p in self.placements):
            return False
        self._checkpoint()
        self.placements = [replace(p, fit=fit) for p in self.placements]
        self.changed.emit()
        return True

    def set_flip(self, index: int, flip_h: bool) -> None:
        pl = self.placements[index]
        if pl.flip_h == flip_h:
            return
        self._checkpoint()
        self.placements[index] = replace(pl, flip_h=flip_h)
        self.changed.emit()

    def set_span(self, index: int, zones, last: int | None = None) -> None:
        key = self._zones(zones, last)
        pl = self.placements[index]
        if pl.zones == key and index == len(self.placements) - 1:
            return
        hidden = tuple(z for z in pl.hidden if z in key)
        if len(hidden) == len(key):
            hidden = ()
        self._checkpoint()
        self._bring_to_top(replace(pl, zones=key, hidden=hidden), replacing=index)
        self.changed.emit()

    def replace_path(self, index: int, path: str) -> None:
        """Swap the file of an existing placement, keeping its zones, fit and flip."""
        path = normalize_path(path)
        if self.placements[index].path == path:
            return
        self._checkpoint()
        self.placements[index] = replace(self.placements[index], path=path)
        self._prune_hidden()
        self.changed.emit()

    def remove(self, index: int) -> None:
        self._checkpoint()
        del self.placements[index]
        self.changed.emit()

    def clear_zone(self, zone: int) -> str:
        """Clear one zone only. Returns "removed" (a single-zone image was
        deleted), "hidden" (a span/wrap was removed from this zone but stays on
        the others) or "" (zone already empty)."""
        i = self.top_index(zone)
        if i is None:
            return ""
        pl = self.placements[i]
        if not pl.is_span:
            self.remove(i)
            return "removed"
        hidden = tuple(sorted(set(pl.hidden) | {zone}))
        self._checkpoint()
        if len(hidden) == len(pl.zones):
            del self.placements[i]
            self.changed.emit()
            return "removed"
        self.placements[i] = replace(pl, hidden=hidden)
        self.changed.emit()
        return "hidden"

    def restore_zone(self, index: int, zone: int) -> None:
        """Show a span in a zone it was removed from."""
        pl = self.placements[index]
        if zone not in pl.hidden:
            return
        self._checkpoint()
        self._bring_to_top(replace(pl, hidden=tuple(z for z in pl.hidden if z != zone)), replacing=index)
        self.changed.emit()

    def clear_all(self) -> None:
        if not self.placements:
            return
        self._checkpoint()
        self.placements = []
        self.changed.emit()

    def set_background(self, color: QColor) -> None:
        color = QColor(color)
        color.setAlpha(255)  # letterbox bars are always solid
        if color == self.background:
            return
        self._checkpoint()
        self.background = color
        self.changed.emit()

    def move_placement(self, index: int, zones, last: int | None = None, copy: bool = False) -> str:
        """Drag a placed image onto other zone(s).

        Returns "copy", "swap" or "move" so the UI can report what happened.
        Two single-zone images swap places; otherwise the image moves (or is
        copied when ``copy`` is True, e.g. Ctrl held).
        """
        key = self._zones(zones, last)
        src = self.placements[index]
        if src.zones == key:
            return "none"
        if copy or src.is_span:
            self._checkpoint()
            self._bring_to_top(Placement(src.path, key, src.fit, src.flip_h))
            self.changed.emit()
            return "copy"
        target_i = self.top_index(key[0]) if len(key) == 1 else None
        self._checkpoint()
        if target_i is not None and target_i != index and not self.placements[target_i].is_span:
            tgt = self.placements[target_i]
            self.placements[target_i] = replace(tgt, zones=src.zones)
            self.placements[index] = replace(src, zones=key)
            self.changed.emit()
            return "swap"
        self._bring_to_top(replace(src, zones=key, hidden=()), replacing=index)
        self.changed.emit()
        return "move"
