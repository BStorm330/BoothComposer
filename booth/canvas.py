"""The main editing surface: the flat booth raster with drop zones."""
from __future__ import annotations

import os
import subprocess
import sys

from PySide6.QtCore import QMimeData, QPoint, QPointF, QRectF, QSize, Qt, QUrl, Signal
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QDesktopServices, QDrag,
                           QFont, QFontMetrics, QImage, QKeySequence, QPainter, QPen, QPixmap)
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from . import theme
from .dragdiag import LOG
from .media import is_supported, is_video_path
from .model import FIT_MODES, FIT_SHORT, FIT_STRETCH, Composition

ZONE_MIME = "application/x-boothcomposer-placement"


def local_media_paths(mime: QMimeData) -> list[str]:
    paths = []
    if mime.hasUrls():
        for url in mime.urls():
            if url.isLocalFile():
                path = url.toLocalFile()
                if os.path.isfile(path) and is_supported(path):
                    paths.append(path)
    return paths


def describe_mime(mime: QMimeData) -> str:
    """One line for the drag log: formats, URLs and whether each is usable."""
    parts = [f"formats={list(mime.formats())[:6]}"]
    for url in (mime.urls() if mime.hasUrls() else [])[:3]:
        path = url.toLocalFile() if url.isLocalFile() else ""
        parts.append(f"url={url.toString()!r} local={url.isLocalFile()} "
                     f"isfile={os.path.isfile(path) if path else False} "
                     f"supported={is_supported(path) if path else False}")
    return " ".join(parts)


def local_folders(mime: QMimeData) -> list[str]:
    folders = []
    if mime.hasUrls():
        for url in mime.urls():
            if url.isLocalFile() and os.path.isdir(url.toLocalFile()):
                folders.append(os.path.normpath(url.toLocalFile()))
    return folders


def reveal_in_file_manager(path: str) -> None:
    if sys.platform == "win32":
        subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(path)))


class ZoneCanvas(QWidget):
    zoneSelected = Signal(int)
    chooseImageRequested = Signal(int)       # zone: put an image in this zone only
    replaceImageRequested = Signal(int)      # placement index: new file, same settings
    statusMessage = Signal(str)
    folderDropped = Signal(str)              # a folder was dropped: open it in the media bucket

    MARGIN = 16
    SPAN_BAND_H = 30
    GAP = 8
    INFO_H = 42
    PAD_W = 34   # wrap pads at each end of a closed shape (column)
    PAD_GAP = 6

    def __init__(self, composition: Composition, parent: QWidget | None = None):
        super().__init__(parent)
        self.comp = composition
        self.comp.changed.connect(self.update)
        self._composite = QImage()
        self._selected = 1 if composition.layout.zone_count > 1 else 0
        self._drop_target: tuple[int, ...] | None = None
        self._sweep_anchor: int | None = None   # zone under the pointer when Shift went down
        self._sweep_pad: str | None = None      # "left"/"right" pad the pointer is on
        self._dragging = False
        self._folder_drag = False
        self._press_pos: QPointF | None = None
        self._press_zone: int | None = None
        self.show_guides = True
        self.show_cabinets = False
        self.default_fit = FIT_STRETCH
        self.setAcceptDrops(True)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(520, 300)

    # ------------------------------------------------------------------ public
    @property
    def layout_(self):
        return self.comp.layout

    @property
    def selected_zone(self) -> int:
        return self._selected

    def set_composition(self, comp: Composition) -> None:
        try:
            self.comp.changed.disconnect(self.update)
        except (RuntimeError, TypeError):
            pass
        self.comp = comp
        comp.changed.connect(self.update)
        self._selected = min(self._selected, comp.layout.zone_count - 1)
        self.update()

    def set_composite(self, img: QImage) -> None:
        self._composite = img
        self.update()

    def select_zone(self, zone: int) -> None:
        zone = max(0, min(zone, self.layout_.zone_count - 1))
        if zone != self._selected:
            self._selected = zone
            self.zoneSelected.emit(zone)
            self.update()

    def set_show_guides(self, on: bool) -> None:
        self.show_guides = on
        self.update()

    def set_show_cabinets(self, on: bool) -> None:
        self.show_cabinets = on
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(1100, 520)

    # ---------------------------------------------------------------- geometry
    def _info_h(self) -> int:
        """Space for the filename row under the image (single-row layouts only;
        layouts split into rows label each zone inside it instead)."""
        return self.INFO_H if self.layout_.single_row else 6

    def _pad_space(self) -> float:
        return self.PAD_W + self.PAD_GAP if self.layout_.closed else 0

    def _pad_rect(self, side: str) -> QRectF:
        ir = self._image_rect()
        x = ir.right() + self.PAD_GAP if side == "right" else ir.left() - self.PAD_GAP - self.PAD_W
        return QRectF(x, ir.top(), self.PAD_W, ir.height())

    def _pad_at(self, pos: QPointF) -> str | None:
        if not self.layout_.closed:
            return None
        for side in ("left", "right"):
            if self._pad_rect(side).adjusted(-3, 0, 3, 0).contains(pos):
                return side
        return None

    def _image_rect(self) -> QRectF:
        lay = self.layout_
        avail_w = self.width() - 2 * self.MARGIN - 2 * self._pad_space()
        avail_h = self.height() - 2 * self.MARGIN - self.SPAN_BAND_H - self.GAP - self._info_h()
        scale = max(0.02, min(avail_w / lay.width, avail_h / lay.height))
        w, h = lay.width * scale, lay.height * scale
        group_h = self.SPAN_BAND_H + self.GAP + h + self._info_h()
        x = (self.width() - w) / 2
        y = (self.height() - group_h) / 2 + self.SPAN_BAND_H + self.GAP
        return QRectF(x, y, w, h)

    def _scale(self) -> float:
        return self._image_rect().width() / self.layout_.width

    def _span_band_rect(self) -> QRectF:
        ir = self._image_rect()
        w = max(ir.width(), min(self.width() - 2 * self.MARGIN, 420))
        return QRectF(ir.center().x() - w / 2, ir.top() - self.GAP - self.SPAN_BAND_H, w, self.SPAN_BAND_H)

    def _to_screen(self, r) -> QRectF:
        ir = self._image_rect()
        s = ir.width() / self.layout_.width
        return QRectF(ir.left() + r.x() * s, ir.top() + r.y() * s, r.width() * s, r.height() * s)

    def _zone_rects(self, i: int) -> list[QRectF]:
        return [self._to_screen(r) for r in self.layout_.zone_pieces(i)]

    def _zone_rect(self, i: int) -> QRectF:
        """Largest on-screen piece of a zone (the whole zone unless it wraps)."""
        return max(self._zone_rects(i), key=lambda r: r.width() * r.height())

    def _set_rects(self, zones) -> list[QRectF]:
        lay = self.layout_
        return [self._to_screen(r) for r in lay.pieces(lay.surface_rect(zones))]

    def _zone_at(self, pos: QPointF) -> int | None:
        ir = self._image_rect()
        if not (ir.left() <= pos.x() <= ir.right()):
            return None
        s = self._scale()
        x = min((pos.x() - ir.left()) / s, self.layout_.width - 1)
        if ir.top() <= pos.y() <= ir.bottom():
            y = min((pos.y() - ir.top()) / s, self.layout_.height - 1)
            return self.layout_.zone_at(x, y)
        if self.layout_.single_row and ir.bottom() < pos.y() <= ir.bottom() + self._info_h():
            return self.layout_.zone_at(x, self.layout_.height - 1)  # the filename row
        return None

    def _hover_target(self, pos: QPointF) -> tuple[int, int, str | None] | None:
        """(zone, shift on the surface, pad side) under the pointer."""
        pad = self._pad_at(pos)
        if pad:
            ir = self._image_rect()
            y = min(max((pos.y() - ir.top()) / self._scale(), 0), self.layout_.height - 1)
            hit = self.layout_.seam_target(pad, y)
            return (hit[0], hit[1], pad) if hit else None
        z = self._zone_at(pos)
        return None if z is None else (z, 0, None)

    def _compute_target(self, pos: QPointF, modifiers, update: bool = True) -> tuple[int, ...] | None:
        """What a drop here would fill.

        * the bar above the image: every zone
        * Shift held: stretch from the zone where Shift went down to the zone under
          the pointer (smallest rectangle holding both; the wrap pads continue
          across the column's seam). Moving back shrinks it again.
        * otherwise the single zone under the pointer (a wrap pad stands for the
          zone on the other side of the seam)
        """
        if self._span_band_rect().adjusted(0, -10, 0, 4).contains(pos):
            return self.layout_.all_zones
        hit = self._hover_target(pos)
        if hit is None:
            if update:
                self._sweep_pad = None
            return None
        zone, shift, pad = hit
        anchor = self._sweep_anchor
        if modifiers & Qt.ShiftModifier:
            if anchor is None:
                anchor = zone
            target = self.layout_.sweep_span(anchor, zone, shift)
        else:
            anchor = None
            target = (zone,)
        if update:
            self._sweep_anchor = anchor
            self._sweep_pad = pad
        return target

    def _drop_target_at(self, pos: QPointF, modifiers) -> tuple[int, ...] | None:
        """Side-effect-free version, for checks."""
        return self._compute_target(pos, modifiers, update=False)

    def _target_label(self, zones) -> str:
        lay = self.layout_
        return lay.zones[zones[0]].name if len(zones) == 1 else lay.span_label(zones)

    # ------------------------------------------------------------------ paint
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        p.fillRect(self.rect(), theme.BG)
        lay = self.layout_
        ir = self._image_rect()
        base_font = QFont(self.font())

        self._paint_span_band(p, base_font)
        self._paint_wrap_pads(p, base_font)

        # The composite itself.
        p.fillRect(ir, QColor(0, 0, 0))
        if not self._composite.isNull():
            p.drawImage(ir, self._composite)

        # Empty zones: hatch + hint.
        for i, z in enumerate(lay.zones):
            if self.comp.top(i) is not None:
                continue
            for zr in self._zone_rects(i):
                p.fillRect(zr, QBrush(QColor(255, 255, 255, 16), Qt.BDiagPattern))
            zr = self._zone_rect(i)
            hint = "Drop image or video here" if zr.width() > 170 else "Drop here"
            hs = self.comp.hidden_span_index(i)
            if hs is not None:
                noun = self.comp.span_noun(self.comp.placements[hs])
                hint += f"\n{noun.capitalize()} removed here. Right-click to restore"
            self._paint_text_block(p, zr.adjusted(8, 0, -8, 0), base_font, z.name,
                                   f"{z.width} × {z.height}\n{hint}")

        if self.show_cabinets and lay.cabinet_w > 0 and lay.cabinet_h > 0:
            s = self._scale()
            pen = QPen(QColor(255, 255, 255, 70), 1, Qt.DotLine)
            p.setPen(pen)
            for gx in range(lay.cabinet_w, lay.width, lay.cabinet_w):
                x = ir.left() + gx * s
                p.drawLine(QPointF(x, ir.top()), QPointF(x, ir.bottom()))
            for gy in range(lay.cabinet_h, lay.height, lay.cabinet_h):
                y = ir.top() + gy * s
                p.drawLine(QPointF(ir.left(), y), QPointF(ir.right(), y))

        if self.show_guides:
            # Physical sides (faint) where zones cover more than one side.
            p.setPen(QPen(QColor(255, 255, 255, 60), 1, Qt.DotLine))
            for i in range(1, len(lay.faces)):
                x = self._to_screen(lay.face_rect(i)).left()
                p.drawLine(QPointF(x, ir.top()), QPointF(x, ir.bottom()))
            # Zone edges.
            p.setPen(QPen(QColor(255, 255, 255, 150), 1.4, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            for i in range(lay.zone_count):
                for zr in self._zone_rects(i):
                    p.drawRect(zr)
            self._paint_zone_chips(p, base_font)
            self._paint_wrap_marks(p, base_font)
        self._paint_mirror_badges(p, base_font)

        # Selection outline.
        if not self._dragging and 0 <= self._selected < lay.zone_count:
            p.setPen(QPen(theme.ACCENT, 2))
            p.setBrush(Qt.NoBrush)
            for zr in self._zone_rects(self._selected):
                p.drawRect(zr.adjusted(1, 1, -1, -1))

        # Drop target highlight.
        if self._drop_target is not None:
            rects = self._set_rects(self._drop_target)
            p.setPen(QPen(theme.ACCENT, 3))
            for tr in rects:
                p.fillRect(tr, QColor(41, 182, 246, 70))
                p.drawRect(tr.adjusted(1.5, 1.5, -1.5, -1.5))
            tr = max(rects, key=lambda r: r.width() * r.height())
            f = QFont(base_font)
            f.setBold(True)
            f.setPointSizeF(base_font.pointSizeF() * 1.2)
            p.setFont(f)
            fm = QFontMetrics(f)
            label = self._target_label(self._drop_target)
            tw = min(fm.horizontalAdvance(label) + 24, max(60.0, tr.width() - 8))
            pill = QRectF(tr.center().x() - tw / 2, tr.center().y() - fm.height() / 2 - 6, tw, fm.height() + 12)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(6, 34, 47, 220))
            p.drawRoundedRect(pill, 8, 8)
            p.setPen(QColor("white"))
            p.drawText(pill, Qt.AlignCenter, fm.elidedText(label, Qt.ElideRight, int(tw - 12)))

        # Folder being dragged in: it opens in the media bucket, not a zone.
        if self._folder_drag:
            p.fillRect(ir, QColor(41, 182, 246, 45))
            p.setPen(QPen(theme.ACCENT, 3, Qt.DashLine))
            p.setBrush(Qt.NoBrush)
            p.drawRect(ir.adjusted(1.5, 1.5, -1.5, -1.5))
            f = QFont(base_font)
            f.setBold(True)
            f.setPointSizeF(base_font.pointSizeF() * 1.2)
            p.setFont(f)
            label = "Drop to open this folder in the media bucket"
            fm = QFontMetrics(f)
            tw = min(fm.horizontalAdvance(label) + 28, ir.width() - 20)
            pill = QRectF(ir.center().x() - tw / 2, ir.center().y() - fm.height() / 2 - 8, tw, fm.height() + 16)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(6, 34, 47, 230))
            p.drawRoundedRect(pill, 8, 8)
            p.setPen(QColor("white"))
            p.drawText(pill, Qt.AlignCenter, fm.elidedText(label, Qt.ElideRight, int(tw - 16)))

        # Outer frame.
        p.setPen(QPen(theme.BORDER, 1))
        p.setBrush(Qt.NoBrush)
        p.drawRect(ir.adjusted(-0.5, -0.5, 0.5, 0.5))

        if lay.single_row:
            self._paint_info_row(p, base_font)
        else:
            self._paint_zone_labels(p, base_font)
        p.end()

    @staticmethod
    def _paint_text_block(p: QPainter, r: QRectF, base_font: QFont, title: str, body: str) -> None:
        """Bold title over dimmer body text, centred as one block (no overlap)."""
        tf = QFont(base_font)
        tf.setPointSizeF(base_font.pointSizeF() * (1.15 if r.width() > 160 else 0.95))
        tf.setBold(True)
        bf = QFont(base_font)
        bf.setPointSizeF(base_font.pointSizeF() * 0.88)
        flags = Qt.AlignHCenter | Qt.TextWordWrap
        w = int(r.width())
        th = QFontMetrics(tf).boundingRect(0, 0, w, 10000, flags, title).height()
        bh = QFontMetrics(bf).boundingRect(0, 0, w, 10000, flags, body).height()
        gap = 6
        y = r.center().y() - (th + gap + bh) / 2
        p.setFont(tf)
        p.setPen(QColor(230, 233, 238, 180))
        p.drawText(QRectF(r.left(), y, r.width(), th), flags, title)
        p.setFont(bf)
        p.setPen(QColor(141, 149, 163))
        p.drawText(QRectF(r.left(), y + th + gap, r.width(), bh), flags, body)

    def _paint_span_band(self, p: QPainter, base_font: QFont) -> None:
        band = self._span_band_rect()
        lay = self.layout_
        n = lay.zone_count
        active = self._drop_target == lay.all_zones and self._dragging
        if active:
            p.setBrush(QColor(41, 182, 246, 60))
            p.setPen(QPen(theme.ACCENT, 1.6))
        elif self._dragging:
            p.setBrush(QColor(41, 182, 246, 18))
            p.setPen(QPen(theme.ACCENT_DARK, 1.2, Qt.DashLine))
        else:
            p.setBrush(QColor(255, 255, 255, 8))
            p.setPen(QPen(theme.BORDER, 1, Qt.DashLine))
        p.drawRoundedRect(band, 6, 6)
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.95)
        p.setFont(f)
        p.setPen(QColor("white") if active else (theme.TEXT if self._dragging else theme.TEXT_DIM))
        fm = QFontMetrics(f)
        for text in (f"⟷   Drop here for all {n} zones  ({lay.width} × {lay.height})"
                     f"   ·   hold Shift and sweep across zones to stretch",
                     "⟷  Drop here for all zones  ·  Shift-sweep to stretch",
                     "⟷  Drop here for all zones",
                     "⟷  All zones"):
            if fm.horizontalAdvance(text) <= band.width() - 16:
                break
        p.drawText(band, Qt.AlignCenter, fm.elidedText(text, Qt.ElideRight, int(band.width() - 8)))

    def _paint_wrap_pads(self, p: QPainter, base_font: QFont) -> None:
        """Pads at both ends of a closed shape: drag onto one to carry on round the
        seam (right pad = the start of the file, left pad = the end)."""
        lay = self.layout_
        if not lay.closed:
            return
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.85)
        p.setFont(f)
        fm = QFontMetrics(f)
        for side in ("left", "right"):
            r = self._pad_rect(side)
            hit = lay.seam_target(side, lay.height / 2)
            name = lay.zones[hit[0]].name if hit else ""
            active = self._sweep_pad == side and (self._dragging or self._drop_target is not None)
            if active:
                p.setBrush(QColor(41, 182, 246, 70))
                p.setPen(QPen(theme.ACCENT, 1.6))
            elif self._dragging:
                p.setBrush(QColor(41, 182, 246, 18))
                p.setPen(QPen(theme.ACCENT_DARK, 1.2, Qt.DashLine))
            else:
                p.setBrush(QColor(255, 255, 255, 8))
                p.setPen(QPen(theme.BORDER, 1, Qt.DashLine))
            p.drawRoundedRect(r, 6, 6)
            label = f"↻ {name}" if side == "right" else f"{name} ↻"
            label = fm.elidedText(label, Qt.ElideRight, int(r.height() - 12))
            p.save()
            p.translate(r.center())
            p.rotate(-90 if side == "left" else 90)
            p.setPen(QColor("white") if active else (theme.TEXT if self._dragging else theme.TEXT_DIM))
            p.drawText(QRectF(-r.height() / 2, -r.width() / 2, r.height(), r.width()), Qt.AlignCenter, label)
            p.restore()

    def _paint_zone_chips(self, p: QPainter, base_font: QFont) -> None:
        lay = self.layout_
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.82)
        f.setBold(True)
        fm = QFontMetrics(f)
        p.setFont(f)
        for i, z in enumerate(lay.zones):
            if self.comp.top(i) is None:
                continue  # empty zones already show their name large
            zr = self._zone_rect(i)
            text = f"{z.name.upper()}  {z.width}×{z.height}"
            if fm.horizontalAdvance(text) + 14 > zr.width() - 8:
                text = z.name.upper()
            text = fm.elidedText(text, Qt.ElideRight, int(zr.width() - 20))
            chip = QRectF(zr.left() + 6, zr.top() + 6, fm.horizontalAdvance(text) + 14, fm.height() + 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawRoundedRect(chip, 4, 4)
            p.setPen(QColor(255, 255, 255, 220))
            p.drawText(chip, Qt.AlignCenter, text)

    def _paint_wrap_marks(self, p: QPainter, base_font: QFont) -> None:
        """Zones that run off the right edge and continue on the left (e.g. sides 4+1)."""
        lay = self.layout_
        if not lay.closed:
            return
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.78)
        f.setBold(True)
        fm = QFontMetrics(f)
        p.setFont(f)
        ir = self._image_rect()
        for i in range(lay.zone_count):
            pieces = self._zone_rects(i)
            if len(pieces) < 2:
                continue
            for r in pieces:
                at_right = abs(r.right() - ir.right()) < 1.5
                text = "continues on the left ↻" if at_right else "↻ continued from the right"
                text = fm.elidedText(text, Qt.ElideRight, int(r.width() - 16))
                w = fm.horizontalAdvance(text) + 12
                x = r.right() - w - 6 if at_right else r.left() + 6
                chip = QRectF(x, r.bottom() - fm.height() - 12, w, fm.height() + 6)
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(6, 34, 47, 210))
                p.drawRoundedRect(chip, 4, 4)
                p.setPen(theme.ACCENT)
                p.drawText(chip, Qt.AlignCenter, text)

    def _paint_mirror_badges(self, p: QPainter, base_font: QFont) -> None:
        """Faces flipped by the layout for wiring: the export differs from the screen."""
        lay = self.layout_
        if not lay.mirrored_faces:
            return
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.78)
        f.setBold(True)
        fm = QFontMetrics(f)
        p.setFont(f)
        for i in lay.mirrored_faces:
            zr = self._to_screen(lay.face_rect(i))
            text = fm.elidedText("⇋ MIRRORED IN EXPORT", Qt.ElideRight, int(zr.width() - 20))
            chip = QRectF(zr.left() + 6, zr.bottom() - fm.height() - 12, fm.horizontalAdvance(text) + 14,
                          fm.height() + 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(120, 70, 0, 210))
            p.drawRoundedRect(chip, 4, 4)
            p.setPen(theme.WARN)
            p.drawText(chip, Qt.AlignCenter, text)

    def _placement_tags(self, pl) -> list[str]:
        lay = self.layout_
        tags = [FIT_SHORT.get(pl.fit, pl.fit)]
        if is_video_path(pl.path):
            tags.insert(0, "Video")
        if pl.flip_h:
            tags.append("Flipped")
        if pl.is_span:
            tags.insert(0, lay.span_label(pl.zones))
            if pl.hidden:
                tags.append("not on " + ", ".join(lay.zones[h].name for h in pl.hidden))
        return tags

    def _info_segments(self) -> list[tuple[float, float, int | None]]:
        """Left-to-right runs under the image: (x0, x1, placement index or None).
        Neighbouring pieces showing the same image are merged into one run."""
        lay = self.layout_
        segs = []
        for i in range(lay.zone_count):
            for r in self._zone_rects(i):
                segs.append([r.left(), r.right(), self.comp.top_index(i), i])
        segs.sort(key=lambda s: s[0])
        merged = []
        for s in segs:
            if merged and s[2] is not None and merged[-1][2] == s[2] and abs(merged[-1][1] - s[0]) < 1.5:
                merged[-1][1] = s[1]
            else:
                merged.append(s)
        return [(a, b, idx) for a, b, idx, _ in merged]

    def _paint_info_row(self, p: QPainter, base_font: QFont) -> None:
        """Under each zone (or span): filename + fit mode."""
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.88)
        fm = QFontMetrics(f)
        small = QFont(f)
        small.setPointSizeF(f.pointSizeF() * 0.92)
        sfm = QFontMetrics(small)
        ir = self._image_rect()
        for x0, x1, pl_i in self._info_segments():
            r = QRectF(x0, ir.bottom() + 4, x1 - x0, self.INFO_H - 6)
            if pl_i is None:
                p.setFont(f)
                p.setPen(QColor(110, 117, 129))
                p.drawText(r, Qt.AlignHCenter | Qt.AlignTop, "— empty —")
                continue
            pl = self.comp.placements[pl_i]
            col = theme.ACCENT if pl.is_span else QColor(90, 98, 112)
            p.setPen(QPen(col, 1.6))
            y = r.top() + 1
            p.drawLine(QPointF(r.left() + 3, y + 4), QPointF(r.left() + 3, y))
            p.drawLine(QPointF(r.left() + 3, y), QPointF(r.right() - 3, y))
            p.drawLine(QPointF(r.right() - 3, y), QPointF(r.right() - 3, y + 4))
            p.setFont(f)
            p.setPen(theme.TEXT)
            p.drawText(QRectF(r.left() + 4, y + 4, r.width() - 8, fm.height()), Qt.AlignHCenter,
                       fm.elidedText(os.path.basename(pl.path), Qt.ElideMiddle, int(r.width() - 8)))
            p.setFont(small)
            p.setPen(theme.ACCENT if pl.is_span else theme.TEXT_DIM)
            p.drawText(QRectF(r.left() + 4, y + 5 + fm.height(), r.width() - 8, sfm.height()),
                       Qt.AlignHCenter,
                       sfm.elidedText("  ·  ".join(self._placement_tags(pl)), Qt.ElideRight, int(r.width() - 8)))

    def _paint_zone_labels(self, p: QPainter, base_font: QFont) -> None:
        """Layouts split into rows: filename + fit mode on a chip at the bottom of each
        image's area (one chip per image, on its largest visible zone)."""
        lay = self.layout_
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.85)
        fm = QFontMetrics(f)
        small = QFont(f)
        small.setPointSizeF(f.pointSizeF() * 0.92)
        sfm = QFontMetrics(small)
        done = set()
        for i in range(lay.zone_count):
            pl_i = self.comp.top_index(i)
            if pl_i is None or pl_i in done:
                continue
            done.add(pl_i)
            pl = self.comp.placements[pl_i]
            shown = [z for z in pl.visible_zones() if self.comp.top_index(z) == pl_i]
            area = QRectF()
            for z in shown:
                for r in self._zone_rects(z):
                    area = area.united(r) if not area.isNull() else r
            r = area.adjusted(6, 0, -6, -6)
            h = fm.height() + sfm.height() + 10
            chip = QRectF(r.left(), r.bottom() - h, r.width(), h)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 165))
            p.drawRoundedRect(chip, 5, 5)
            p.setFont(f)
            p.setPen(theme.TEXT)
            p.drawText(QRectF(chip.left() + 6, chip.top() + 4, chip.width() - 12, fm.height()), Qt.AlignHCenter,
                       fm.elidedText(os.path.basename(pl.path), Qt.ElideMiddle, int(chip.width() - 12)))
            p.setFont(small)
            p.setPen(theme.ACCENT if pl.is_span else theme.TEXT_DIM)
            p.drawText(QRectF(chip.left() + 6, chip.top() + 5 + fm.height(), chip.width() - 12, sfm.height()),
                       Qt.AlignHCenter,
                       sfm.elidedText("  ·  ".join(self._placement_tags(pl)), Qt.ElideRight,
                                      int(chip.width() - 12)))

    # ------------------------------------------------------------------- mouse
    def mousePressEvent(self, e) -> None:
        self.setFocus()
        z = self._zone_at(e.position())
        if z is not None:
            self.select_zone(z)
        if e.button() == Qt.LeftButton:
            self._press_pos = e.position()
            self._press_zone = z
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e) -> None:
        if (e.buttons() & Qt.LeftButton and self._press_pos is not None and self._press_zone is not None
                and (e.position() - self._press_pos).manhattanLength() >= QApplication.startDragDistance()):
            idx = self.comp.top_index(self._press_zone)
            self._press_pos = None
            if idx is not None:
                self._start_zone_drag(idx, self._press_zone)
            return
        z = self._zone_at(e.position())
        if z is not None and self.comp.top(z) is not None:
            self.setCursor(Qt.OpenHandCursor)
        else:
            self.unsetCursor()
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e) -> None:
        self._press_pos = None
        self._press_zone = None
        super().mouseReleaseEvent(e)

    def mouseDoubleClickEvent(self, e) -> None:
        z = self._zone_at(e.position())
        if z is not None:
            self.chooseImageRequested.emit(z)

    def build_zone_drag(self, idx: int) -> QDrag:
        mime = QMimeData()
        mime.setData(ZONE_MIME, str(idx).encode())
        drag = QDrag(self)
        drag.setMimeData(mime)
        if not self._composite.isNull():
            pl = self.comp.placements[idx]
            src = self.layout_.zone_rect(pl.visible_zones()[0] if pl.visible_zones() else pl.zones[0])
            m = theme.DRAG_IMAGE_MAX
            thumb = self._composite.copy(src).scaled(m, m, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            drag.setPixmap(QPixmap.fromImage(thumb))
            drag.setHotSpot(theme.drag_hotspot())  # image beside the pointer, not under it
        return drag

    def _start_zone_drag(self, idx: int, zone: int) -> None:
        LOG.reset()
        drag = self.build_zone_drag(idx)
        LOG.write(f"start zone drag from zone {zone} pixmap={drag.pixmap().width()}x{drag.pixmap().height()} "
                  f"hotspot=({drag.hotSpot().x()},{drag.hotSpot().y()})")
        # Copy-only so dragging out to Explorer can never move/delete a file.
        result = drag.exec(Qt.CopyAction)
        LOG.write(f"end zone drag result={result} {LOG.summary()}")
        if result == Qt.IgnoreAction and LOG.drops == 0:
            self.statusMessage.emit(LOG.failure_message())
        self._end_drag()

    # -------------------------------------------------------------- drag/drop
    @staticmethod
    def _is_folder_drag(mime: QMimeData) -> bool:
        """Only folders (no usable images): open the folder in the media bucket."""
        return (not mime.hasFormat(ZONE_MIME) and not local_media_paths(mime)
                and bool(local_folders(mime)))

    def _accepts(self, mime: QMimeData) -> bool:
        return mime.hasFormat(ZONE_MIME) or bool(local_media_paths(mime)) or bool(local_folders(mime))

    def dragEnterEvent(self, e) -> None:
        LOG.enters += 1
        LOG.write(f"canvas dragEnter pos=({e.position().x():.0f},{e.position().y():.0f}) "
                  f"size={self.width()}x{self.height()} source={type(e.source()).__name__ if e.source() else None} "
                  f"actions={e.possibleActions()} {describe_mime(e.mimeData())}")
        if not self._accepts(e.mimeData()):
            LOG.refused += 1
            LOG.last_reason = "no usable image/video files or folders in the drag"
            LOG.write("  -> refused: " + LOG.last_reason)
            self.statusMessage.emit("That can't go in a zone: drop images, videos or a folder")
            e.ignore()
            return
        self._folder_drag = self._is_folder_drag(e.mimeData())
        self._dragging = not self._folder_drag
        self._sweep_anchor = None
        self._sweep_pad = None
        self.update()  # show the drop bar highlight straight away
        self._update_drop(e)
        # Always accept the *enter* when the content is usable, wherever the pointer
        # is. Drags from the media bucket enter at the bottom edge, below the zones;
        # refusing the enter there makes Qt stop sending move events for the whole
        # drag, so the zones never see the pointer arrive (bug found in 1.1.1).
        # Each move still decides whether a drop is allowed at that spot.
        e.setDropAction(Qt.CopyAction)
        e.accept()

    def dragMoveEvent(self, e) -> None:
        self._update_drop(e)

    def _update_drop(self, e) -> None:
        LOG.moves += 1
        if self._folder_drag:
            LOG.accepted_moves += 1
            e.setDropAction(Qt.CopyAction)
            e.accept()
            self.update()
            return
        target = self._compute_target(e.position(), e.modifiers())
        if target != self._drop_target:
            self._drop_target = target
            self.update()
        if target != LOG.last_target or LOG.moves == 1:
            ir = self._image_rect()
            LOG.write(f"canvas dragMove pos=({e.position().x():.0f},{e.position().y():.0f}) "
                      f"image=({ir.left():.0f},{ir.top():.0f} {ir.width():.0f}x{ir.height():.0f}) target={target}")
            LOG.last_target = target
        if target is None:
            LOG.last_reason = "pointer is outside the zones"
            e.ignore()
        else:
            LOG.accepted_moves += 1
            e.setDropAction(Qt.CopyAction)
            e.accept()

    def dragLeaveEvent(self, _e) -> None:
        self._end_drag()

    def _end_drag(self) -> None:
        self._dragging = False
        self._folder_drag = False
        self._drop_target = None
        self._sweep_anchor = None
        self._sweep_pad = None
        self.update()

    def dropEvent(self, e) -> None:
        LOG.drops += 1
        mime = e.mimeData()
        swept = bool(e.modifiers() & Qt.ShiftModifier) and self._sweep_anchor is not None
        if self._is_folder_drag(mime):
            self._end_drag()
            folder = local_folders(mime)[0]
            self.folderDropped.emit(folder)
            e.setDropAction(Qt.CopyAction)
            e.accept()
            return
        target = self._compute_target(e.position(), e.modifiers())
        LOG.write(f"canvas drop pos=({e.position().x():.0f},{e.position().y():.0f}) target={target} "
                  f"swept={swept}")
        self._end_drag()
        if target is None:
            e.ignore()
            return
        lay = self.layout_
        first = target[0]
        where = self._target_label(target)
        if mime.hasFormat(ZONE_MIME) and e.source() is self:
            idx = int(bytes(mime.data(ZONE_MIME).data()).decode() or -1)
            if 0 <= idx < len(self.comp.placements):
                copy = bool(e.modifiers() & Qt.ControlModifier)
                name = os.path.basename(self.comp.placements[idx].path)
                result = self.comp.move_placement(idx, target, copy=copy)
                verbs = {"copy": "Copied", "move": "Stretched" if len(target) > 1 else "Moved",
                         "swap": "Swapped"}
                if result in verbs:
                    self.statusMessage.emit(f"{verbs[result]} {name} → {where}")
            self.select_zone(first)
        else:
            paths = local_media_paths(mime)
            if not paths:
                e.ignore()
                return
            if len(target) > 1:
                self.comp.place(paths[0], target, fit=self.default_fit)
                verb = "Stretched" if swept else "Wrapped"
                self.statusMessage.emit(f"{verb} {os.path.basename(paths[0])} across {where}")
            else:
                n = self.comp.place_many(paths, first, fit=self.default_fit)
                if n == 1:
                    self.statusMessage.emit(f"Placed {os.path.basename(paths[0])} → {where}")
                else:
                    self.statusMessage.emit(f"Placed {n} files starting at {where}")
            self.select_zone(first)
        e.setDropAction(Qt.CopyAction)
        e.accept()

    # ------------------------------------------------------------ keyboard
    def keyPressEvent(self, e) -> None:
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_in_zone(self._selected)
            return
        if e.key() == Qt.Key_Left:
            self.select_zone(self._selected - 1)
            return
        if e.key() == Qt.Key_Right:
            self.select_zone(self._selected + 1)
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            self.chooseImageRequested.emit(self._selected)
            return
        if Qt.Key_1 <= e.key() <= Qt.Key_9:
            self.select_zone(e.key() - Qt.Key_1)
            return
        super().keyPressEvent(e)

    # ------------------------------------------------------ zone actions
    def delete_in_zone(self, zone: int) -> str:
        """Delete key: affects this zone only, and says exactly what happened."""
        lay = self.layout_
        zname = lay.zones[zone].name
        idx = self.comp.top_index(zone)
        if idx is None:
            self.statusMessage.emit(f"{zname} is already empty")
            return ""
        pl = self.comp.placements[idx]
        name = os.path.basename(pl.path)
        noun = self.comp.span_noun(pl)
        result = self.comp.clear_zone(zone)
        if result == "hidden":
            others = ", ".join(lay.zones[z].name for z in self.comp.placements[idx].visible_zones())
            self.statusMessage.emit(f"Removed the {noun} ({name}) from {zname} only. "
                                    f"It stays on {others}. Ctrl+Z to undo")
        elif result == "removed":
            msg = f"Removed {name} from {zname}"
            if self.comp.top(zone) is not None:
                msg += f". {os.path.basename(self.comp.top(zone).path)} underneath shows again"
            self.statusMessage.emit(msg)
        return result

    # -------------------------------------------------------- context menu
    def _header(self, menu: QMenu, text: str) -> None:
        act = menu.addAction(text)
        act.setEnabled(False)
        f = act.font()
        f.setBold(True)
        act.setFont(f)

    def _add_fit_and_span(self, menu: QMenu, idx: int, z: int, flip_label: str) -> None:
        pl = self.comp.placements[idx]
        lay = self.layout_
        group = QActionGroup(menu)
        for key, label in FIT_MODES:
            if pl.is_span and key == FIT_STRETCH:
                label = "Stretch across zones"
            a = menu.addAction(label)
            a.setCheckable(True)
            a.setChecked(pl.fit == key)
            group.addAction(a)
            a.triggered.connect(lambda _=False, k=key, i=idx: self.comp.set_fit(i, k))
        flip = menu.addAction(flip_label)
        flip.setCheckable(True)
        flip.setChecked(pl.flip_h)
        flip.triggered.connect(lambda on, i=idx: self.comp.set_flip(i, on))
        if lay.zone_count > 1:
            span_menu = menu.addMenu("Span across")
            sg = QActionGroup(span_menu)
            for opt in lay.span_options(z):  # this zone only … all zones
                sa = span_menu.addAction(lay.span_label(opt.zones))
                sa.setCheckable(True)
                sa.setChecked(pl.zones == opt.zones)
                sg.addAction(sa)
                sa.triggered.connect(lambda _=False, i=idx, zs=opt.zones: self.comp.set_span(i, zs))

    def build_context_menu(self, z: int) -> QMenu:
        lay = self.layout_
        zname = lay.zones[z].name
        reveal = "Show in Explorer" if sys.platform == "win32" else "Show in folder"
        menu = QMenu(self)
        idx = self.comp.top_index(z)
        if idx is None:
            act = menu.addAction(f"Choose image or video for {zname}…")
            act.triggered.connect(lambda: self.chooseImageRequested.emit(z))
            hs = self.comp.hidden_span_index(z)
            if hs is not None:
                noun = self.comp.span_noun(self.comp.placements[hs])
                ra = menu.addAction(f"Restore the {noun} on {zname}")
                ra.triggered.connect(lambda _=False, i=hs: self.comp.restore_zone(i, z))
        elif self.comp.placements[idx].is_span:
            pl = self.comp.placements[idx]
            noun = self.comp.span_noun(pl)
            n_vis = len(pl.visible_zones())
            where = "all zones" if noun == "wrap" and not pl.hidden else lay.span_label(pl.zones)
            self._header(menu, f"{os.path.basename(pl.path)}  ({noun}: {where})")
            menu.addSeparator()
            self._header(menu, f"{zname} only")
            put = menu.addAction(f"Put another image or video on {zname} only…")
            put.triggered.connect(lambda: self.chooseImageRequested.emit(z))
            rmz = menu.addAction(f"Remove the {noun} from {zname} only")
            rmz.setShortcut(QKeySequence(Qt.Key_Delete))
            rmz.triggered.connect(lambda: self.delete_in_zone(z))
            menu.addSeparator()
            self._header(menu, f"Whole {noun} ({n_vis} zone{'s' if n_vis != 1 else ''})")
            self._add_fit_and_span(menu, idx, z, f"Flip whole {noun} horizontally")
            rep = menu.addAction(f"Replace {noun} {'video' if is_video_path(pl.path) else 'image'}…")
            rep.triggered.connect(lambda: self.replaceImageRequested.emit(idx))
            rev = menu.addAction(reveal)
            rev.triggered.connect(lambda: reveal_in_file_manager(pl.path))
            rm = menu.addAction(f"Remove {noun} from all {n_vis} zone{'s' if n_vis != 1 else ''}")
            rm.triggered.connect(lambda: self.comp.remove(idx))
        else:
            pl = self.comp.placements[idx]
            self._header(menu, os.path.basename(pl.path))
            menu.addSeparator()
            self._add_fit_and_span(menu, idx, z, "Flip horizontally")
            menu.addSeparator()
            kind = "video" if is_video_path(pl.path) else "image"
            rep = menu.addAction(f"Replace {kind}… (keeps fit and flip)")
            rep.triggered.connect(lambda: self.replaceImageRequested.emit(idx))
            rev = menu.addAction(reveal)
            rev.triggered.connect(lambda: reveal_in_file_manager(pl.path))
            menu.addSeparator()
            under = any(p.covers(z) for p in self.comp.placements[:idx])
            rm = menu.addAction(f"Remove {kind}" + (" (shows what's underneath)" if under else ""))
            rm.setShortcut(QKeySequence(Qt.Key_Delete))
            rm.triggered.connect(lambda: self.delete_in_zone(z))
        if self.comp.placements:
            menu.addSeparator()
            ca = menu.addAction("Clear all zones")
            ca.triggered.connect(self.comp.clear_all)
        return menu

    def contextMenuEvent(self, e) -> None:
        z = self._zone_at(QPointF(e.pos()))
        if z is None:
            return
        self.select_zone(z)
        self.build_context_menu(z).exec(e.globalPos())
