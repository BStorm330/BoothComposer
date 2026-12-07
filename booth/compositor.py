"""Renders a Composition to the booth's native raster (e.g. 960 x 384)."""
from __future__ import annotations

import os
from collections import OrderedDict

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QRegion

from .layout import BoothLayout
from .media import MediaLibrary
from .model import FIT_FILL, FIT_FIT, Composition, Placement


def _flip_h(img: QImage) -> QImage:
    if hasattr(img, "flipped"):
        return img.flipped(Qt.Horizontal)
    return img.mirrored(True, False)


class Compositor:
    def __init__(self, library: MediaLibrary):
        self.library = library
        self._scaled: OrderedDict[tuple, QImage] = OrderedDict()
        self._scaled_limit = 48

    # ------------------------------------------------------------------ public
    def render(self, comp: Composition, t: float = 0.0, live: bool = False) -> QImage:
        """The artwork as the audience should see it, at full resolution.

        ``t`` is in seconds (stills ignore it; clips loop). ``live`` is for
        playback: clips hand over the nearest ready frame rather than making
        the window wait. Export always renders exact frames. This is what the
        editor and the 3D preview show. Use ``to_output`` for the file sent to
        the booth.
        """
        lay = comp.layout
        out = QImage(lay.width, lay.height, QImage.Format_ARGB32_Premultiplied)
        out.fill(QColor(0, 0, 0))
        out.setDevicePixelRatio(1.0)
        p = QPainter(out)
        for pl in comp.placements:
            surface = lay.surface_rect(pl.zones)
            p.save()
            clip = QRegion()
            for z in pl.visible_zones():
                for r in lay.zone_pieces(z):
                    clip = clip.united(QRegion(r))
            p.setClipRegion(clip)
            src = self.library.get(pl.path)
            frame = src.frame(t, live) if src is not None else QImage()
            pieces = lay.piece_map(surface)
            if len(pieces) == 1 and pieces[0][0] == surface:
                self._draw_any(p, frame, surface, pl, comp.background, src)
            else:
                # Wraps round a closed object (e.g. sides 4+1): lay the image out
                # on the unwrapped surface, then copy each piece to its place.
                sheet = QImage(surface.size(), QImage.Format_ARGB32_Premultiplied)
                sheet.fill(Qt.transparent)
                sp = QPainter(sheet)
                self._draw_any(sp, frame, QRect(0, 0, surface.width(), surface.height()), pl,
                               comp.background, src)
                sp.end()
                for raster, offset in pieces:
                    part = sheet.copy(offset, raster.top() - surface.top(), raster.width(), raster.height())
                    p.drawImage(raster, part, part.rect())
            p.restore()
        p.end()
        return out

    def _draw_any(self, p: QPainter, frame: QImage, target: QRect, pl: Placement,
                  background: QColor, src) -> None:
        if frame.isNull() or frame.width() == 0 or frame.height() == 0:
            self._draw_missing(p, target, pl)
        else:
            self._draw_placement(p, frame, target, pl, background, cache=not src.is_video)

    @staticmethod
    def to_output(design: QImage, layout: BoothLayout) -> QImage:
        """Apply the layout's hardware corrections (per-face mirror) and drop
        alpha. This is exactly what gets exported or copied."""
        out = design.convertToFormat(QImage.Format_RGB32)
        out.setDevicePixelRatio(1.0)
        mirrored = layout.mirrored_faces
        if mirrored:
            p = QPainter(out)
            for i in mirrored:
                r = layout.face_rect(i)
                flipped = _flip_h(design.copy(r))
                p.drawImage(r, flipped, flipped.rect())
            p.end()
        return out

    def duration(self, comp: Composition) -> float:
        """Length of the piece: the longest visible clip (0 = stills only)."""
        longest = 0.0
        for pl in comp.placements:
            if not pl.visible_zones():
                continue
            src = self.library.get(pl.path)
            if src is not None and src.is_video:
                longest = max(longest, src.duration)
        return longest

    def missing_paths(self, comp: Composition) -> list[str]:
        return [pl.path for pl in comp.placements if self.library.get(pl.path) is None]

    # ---------------------------------------------------------------- internals
    def _draw_placement(self, p: QPainter, frame: QImage, target: QRect, pl: Placement,
                        background: QColor, cache: bool) -> None:
        iw, ih = frame.width(), frame.height()
        tw, th = target.width(), target.height()
        if pl.fit == FIT_FILL:
            # Crop the centre of the source to the zone's aspect ratio.
            scale = max(tw / iw, th / ih)
            sw = min(iw, max(1, round(tw / scale)))
            sh = min(ih, max(1, round(th / scale)))
            src_rect = QRect((iw - sw) // 2, (ih - sh) // 2, sw, sh)
            dst = QRect(target)
        elif pl.fit == FIT_FIT:
            p.fillRect(target, background)
            scale = min(tw / iw, th / ih)
            dw, dh = max(1, round(iw * scale)), max(1, round(ih * scale))
            dst = QRect(target.x() + (tw - dw) // 2, target.y() + (th - dh) // 2, dw, dh)
            src_rect = QRect(0, 0, iw, ih)
        else:  # stretch / distort to fill the zone exactly
            src_rect = QRect(0, 0, iw, ih)
            dst = QRect(target)
        img = self._scaled_image(frame, src_rect, dst.size(), pl.flip_h, cache)
        # Draw into the explicit rectangle: drawing at a point would let Qt
        # apply the image's device pixel ratio (e.g. "@2x" files) and shrink it.
        p.drawImage(dst, img, img.rect())

    def _scaled_image(self, frame: QImage, src_rect: QRect, size: QSize, flip: bool,
                      cache: bool) -> QImage:
        key = (frame.cacheKey(), src_rect.x(), src_rect.y(), src_rect.width(), src_rect.height(),
               size.width(), size.height(), flip)
        if cache and key in self._scaled:
            self._scaled.move_to_end(key)
            return self._scaled[key]
        part = frame if src_rect == frame.rect() else frame.copy(src_rect)
        img = part.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        if flip:
            img = _flip_h(img)
        img.setDevicePixelRatio(1.0)
        if cache:
            self._scaled[key] = img
            while len(self._scaled) > self._scaled_limit:
                self._scaled.popitem(last=False)
        return img

    def _draw_missing(self, p: QPainter, target: QRect, pl: Placement) -> None:
        p.fillRect(target, QColor(70, 10, 18))
        p.setPen(QColor(255, 150, 150))
        f = QFont()
        f.setPixelSize(max(10, min(20, target.width() // 12)))
        f.setBold(True)
        p.setFont(f)
        p.drawText(target.adjusted(6, 6, -6, -6), Qt.AlignCenter | Qt.TextWordWrap,
                   "MISSING\n" + os.path.basename(pl.path))
