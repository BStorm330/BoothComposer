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
from .media import is_supported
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

    def __init__(self, composition: Composition, parent: QWidget | None = None):
        super().__init__(parent)
        self.comp = composition
        self.comp.changed.connect(self.update)
        self._composite = QImage()
        self._selected = 1 if composition.layout.zone_count > 1 else 0
        self._drop_target: tuple[int, int] | None = None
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
    def _image_rect(self) -> QRectF:
        lay = self.layout_
        avail_w = self.width() - 2 * self.MARGIN
        avail_h = self.height() - 2 * self.MARGIN - self.SPAN_BAND_H - self.GAP - self.INFO_H
        scale = max(0.05, min(avail_w / lay.width, avail_h / lay.height))
        w, h = lay.width * scale, lay.height * scale
        group_h = self.SPAN_BAND_H + self.GAP + h + self.INFO_H
        x = (self.width() - w) / 2
        y = (self.height() - group_h) / 2 + self.SPAN_BAND_H + self.GAP
        return QRectF(x, y, w, h)

    def _scale(self) -> float:
        return self._image_rect().width() / self.layout_.width

    def _span_band_rect(self) -> QRectF:
        ir = self._image_rect()
        return QRectF(ir.left(), ir.top() - self.GAP - self.SPAN_BAND_H, ir.width(), self.SPAN_BAND_H)

    def _zone_rect(self, i: int) -> QRectF:
        ir = self._image_rect()
        s = ir.width() / self.layout_.width
        z = self.layout_.zones[i]
        return QRectF(ir.left() + z.x * s, ir.top(), z.width * s, ir.height())

    def _span_screen_rect(self, first: int, last: int) -> QRectF:
        return self._zone_rect(first).united(self._zone_rect(last))

    def _info_rect(self, first: int, last: int) -> QRectF:
        r = self._span_screen_rect(first, last)
        return QRectF(r.left(), r.bottom() + 4, r.width(), self.INFO_H - 6)

    def _zone_at(self, pos: QPointF) -> int | None:
        ir = self._image_rect()
        if not (ir.left() <= pos.x() <= ir.right()):
            return None
        if not (ir.top() <= pos.y() <= ir.bottom() + self.INFO_H):
            return None
        return self.layout_.zone_at_x((pos.x() - ir.left()) / self._scale())

    def _drop_target_at(self, pos: QPointF, modifiers) -> tuple[int, int] | None:
        n = self.layout_.zone_count
        if self._span_band_rect().adjusted(0, -10, 0, 4).contains(pos):
            return (0, n - 1)
        z = self._zone_at(pos)
        if z is None:
            return None
        if modifiers & Qt.ShiftModifier:
            return (0, n - 1)
        return (z, z)

    # ------------------------------------------------------------------ paint
    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        p.fillRect(self.rect(), theme.BG)
        lay = self.layout_
        ir = self._image_rect()
        base_font = QFont(self.font())

        self._paint_span_band(p, base_font)

        # The composite itself.
        p.fillRect(ir, QColor(0, 0, 0))
        if not self._composite.isNull():
            p.drawImage(ir, self._composite)

        # Empty zones: hatch + hint.
        for i, z in enumerate(lay.zones):
            if self.comp.top(i) is not None:
                continue
            zr = self._zone_rect(i)
            p.fillRect(zr, QBrush(QColor(255, 255, 255, 16), Qt.BDiagPattern))
            hint = "Drop image here" if zr.width() > 150 else "Drop image"
            hs = self.comp.hidden_span_index(i)
            if hs is not None:
                noun = self.comp.span_noun(self.comp.placements[hs])
                hint += f"\n{noun.capitalize()} removed here. Right-click to restore"
            self._paint_text_block(p, zr.adjusted(8, 0, -8, 0), base_font, z.name,
                                   f"{z.width} × {lay.height}\n{hint}")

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
            pen = QPen(QColor(255, 255, 255, 150), 1.4, Qt.DashLine)
            p.setPen(pen)
            for i in range(1, lay.zone_count):
                x = self._zone_rect(i).left()
                p.drawLine(QPointF(x, ir.top() - 2), QPointF(x, ir.bottom() + 2))
            self._paint_zone_chips(p, base_font)
        self._paint_mirror_badges(p, base_font)

        # Selection outline.
        if not self._dragging and 0 <= self._selected < lay.zone_count:
            sr = self._zone_rect(self._selected).adjusted(1, 1, -1, -1)
            p.setPen(QPen(theme.ACCENT, 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(sr)

        # Drop target highlight.
        if self._drop_target is not None:
            first, last = self._drop_target
            tr = self._span_screen_rect(first, last)
            p.fillRect(tr, QColor(41, 182, 246, 70))
            p.setPen(QPen(theme.ACCENT, 3))
            p.drawRect(tr.adjusted(1.5, 1.5, -1.5, -1.5))
            f = QFont(base_font)
            f.setBold(True)
            f.setPointSizeF(base_font.pointSizeF() * 1.2)
            p.setFont(f)
            label = lay.span_label(first, last) if first != last else lay.zones[first].name
            fm = QFontMetrics(f)
            tw = fm.horizontalAdvance(label) + 24
            pill = QRectF(tr.center().x() - tw / 2, tr.center().y() - fm.height() / 2 - 6, tw, fm.height() + 12)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(6, 34, 47, 220))
            p.drawRoundedRect(pill, 8, 8)
            p.setPen(QColor("white"))
            p.drawText(pill, Qt.AlignCenter, label)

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

        self._paint_info_row(p, base_font)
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
        n = self.layout_.zone_count
        active = self._drop_target == (0, n - 1) and self._dragging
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
        lay = self.layout_
        text = (f"⟷   Drop here to wrap one image across all {n} zones  ({lay.width} × {lay.height})"
                f"   ·   or hold Shift while dropping")
        fm = QFontMetrics(f)
        if fm.horizontalAdvance(text) > band.width() - 20:
            text = f"⟷  Drop here (or hold Shift) to wrap across all zones"
        p.drawText(band, Qt.AlignCenter, text)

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
            text = f"{z.name.upper()}  {z.width}×{lay.height}"
            if fm.horizontalAdvance(text) + 14 > zr.width() - 8:
                text = z.name.upper()
            text = fm.elidedText(text, Qt.ElideRight, int(zr.width() - 20))
            chip = QRectF(zr.left() + 6, zr.top() + 6, fm.horizontalAdvance(text) + 14, fm.height() + 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 150))
            p.drawRoundedRect(chip, 4, 4)
            p.setPen(QColor(255, 255, 255, 220))
            p.drawText(chip, Qt.AlignCenter, text)

    def _paint_mirror_badges(self, p: QPainter, base_font: QFont) -> None:
        """Zones flipped by the layout for wiring: the export differs from the screen."""
        lay = self.layout_
        if not lay.mirrored_zones:
            return
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.78)
        f.setBold(True)
        fm = QFontMetrics(f)
        p.setFont(f)
        for i in lay.mirrored_zones:
            zr = self._zone_rect(i)
            text = fm.elidedText("⇋ MIRRORED IN EXPORT", Qt.ElideRight, int(zr.width() - 20))
            chip = QRectF(zr.left() + 6, zr.bottom() - fm.height() - 12, fm.horizontalAdvance(text) + 14,
                          fm.height() + 6)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(120, 70, 0, 210))
            p.drawRoundedRect(chip, 4, 4)
            p.setPen(theme.WARN)
            p.drawText(chip, Qt.AlignCenter, text)

    def _paint_info_row(self, p: QPainter, base_font: QFont) -> None:
        """Under each zone (or span): filename + fit mode."""
        lay = self.layout_
        f = QFont(base_font)
        f.setPointSizeF(base_font.pointSizeF() * 0.88)
        fm = QFontMetrics(f)
        small = QFont(f)
        small.setPointSizeF(f.pointSizeF() * 0.92)
        i = 0
        while i < lay.zone_count:
            pl_i = self.comp.top_index(i)
            j = i
            if pl_i is not None:
                while j + 1 < lay.zone_count and self.comp.top_index(j + 1) == pl_i:
                    j += 1
            r = self._info_rect(i, j)
            if pl_i is None:
                p.setFont(f)
                p.setPen(QColor(110, 117, 129))
                p.drawText(r, Qt.AlignHCenter | Qt.AlignTop, "— empty —")
            else:
                pl = self.comp.placements[pl_i]
                # bracket showing the extent of this image
                col = theme.ACCENT if pl.is_span else QColor(90, 98, 112)
                p.setPen(QPen(col, 1.6))
                y = r.top() + 1
                p.drawLine(QPointF(r.left() + 3, y + 4), QPointF(r.left() + 3, y))
                p.drawLine(QPointF(r.left() + 3, y), QPointF(r.right() - 3, y))
                p.drawLine(QPointF(r.right() - 3, y), QPointF(r.right() - 3, y + 4))
                name = os.path.basename(pl.path)
                p.setFont(f)
                p.setPen(theme.TEXT)
                p.drawText(QRectF(r.left() + 4, y + 4, r.width() - 8, fm.height()), Qt.AlignHCenter,
                           fm.elidedText(name, Qt.ElideMiddle, int(r.width() - 8)))
                tags = [FIT_SHORT.get(pl.fit, pl.fit)]
                if pl.flip_h:
                    tags.append("Flipped")
                if pl.is_span:
                    tags.insert(0, lay.span_label(pl.first, pl.last))
                    if pl.hidden:
                        tags.append("not on " + ", ".join(lay.zones[h].name for h in pl.hidden))
                p.setFont(small)
                p.setPen(theme.ACCENT if pl.is_span else theme.TEXT_DIM)
                sfm = QFontMetrics(small)
                p.drawText(QRectF(r.left() + 4, y + 5 + fm.height(), r.width() - 8, sfm.height()),
                           Qt.AlignHCenter,
                           sfm.elidedText("  ·  ".join(tags), Qt.ElideRight, int(r.width() - 8)))
            i = j + 1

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
            src = self.layout_.span_rect(pl.first, pl.last)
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
            LOG.last_reason = "no usable image files or folders in the drag"
            LOG.write("  -> refused: " + LOG.last_reason)
            self.statusMessage.emit("That can't go in a zone: drop image files (PNG, JPG…) or a folder")
            e.ignore()
            return
        self._folder_drag = self._is_folder_drag(e.mimeData())
        self._dragging = not self._folder_drag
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
        target = self._drop_target_at(e.position(), e.modifiers())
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
        self.update()

    def dropEvent(self, e) -> None:
        LOG.drops += 1
        LOG.write(f"canvas drop pos=({e.position().x():.0f},{e.position().y():.0f}) "
                  f"target={self._drop_target_at(e.position(), e.modifiers())}")
        mime = e.mimeData()
        if self._is_folder_drag(mime):
            self._end_drag()
            folder = local_folders(mime)[0]
            self.folderDropped.emit(folder)
            e.setDropAction(Qt.CopyAction)
            e.accept()
            return
        target = self._drop_target_at(e.position(), e.modifiers())
        self._end_drag()
        if target is None:
            e.ignore()
            return
        first, last = target
        lay = self.layout_
        if mime.hasFormat(ZONE_MIME) and e.source() is self:
            idx = int(bytes(mime.data(ZONE_MIME).data()).decode() or -1)
            if 0 <= idx < len(self.comp.placements):
                copy = bool(e.modifiers() & Qt.ControlModifier)
                name = os.path.basename(self.comp.placements[idx].path)
                result = self.comp.move_placement(idx, first, last, copy=copy)
                where = lay.span_label(first, last) if first != last else lay.zones[first].name
                verbs = {"copy": "Copied", "move": "Moved", "swap": "Swapped"}
                if result in verbs:
                    self.statusMessage.emit(f"{verbs[result]} {name} → {where}")
            self.select_zone(first)
        else:
            paths = local_media_paths(mime)
            if not paths:
                e.ignore()
                return
            if first != last:
                self.comp.place(paths[0], first, last, fit=self.default_fit)
                self.statusMessage.emit(f"Wrapped {os.path.basename(paths[0])} across {lay.span_label(first, last).lower()}")
            else:
                n = self.comp.place_many(paths, first, fit=self.default_fit)
                if n == 1:
                    self.statusMessage.emit(f"Placed {os.path.basename(paths[0])} → {lay.zones[first].name}")
                else:
                    self.statusMessage.emit(f"Placed {n} images starting at {lay.zones[first].name}")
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
            ranges = [(a, b) for a in range(0, z + 1) for b in range(z, lay.zone_count)]
            ranges.sort(key=lambda r: (r[1] - r[0], r[0]))  # this zone only … all zones
            for a_first, a_last in ranges:
                sa = span_menu.addAction(lay.span_label(a_first, a_last))
                sa.setCheckable(True)
                sa.setChecked((pl.first, pl.last) == (a_first, a_last))
                sg.addAction(sa)
                sa.triggered.connect(
                    lambda _=False, i=idx, f=a_first, l=a_last: self.comp.set_span(i, f, l))

    def build_context_menu(self, z: int) -> QMenu:
        lay = self.layout_
        zname = lay.zones[z].name
        reveal = "Show in Explorer" if sys.platform == "win32" else "Show in folder"
        menu = QMenu(self)
        idx = self.comp.top_index(z)
        if idx is None:
            act = menu.addAction(f"Choose image for {zname}…")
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
            where = "all zones" if noun == "wrap" and not pl.hidden else lay.span_label(pl.first, pl.last)
            self._header(menu, f"{os.path.basename(pl.path)}  ({noun}: {where})")
            menu.addSeparator()
            self._header(menu, f"{zname} only")
            put = menu.addAction(f"Put another image on {zname} only…")
            put.triggered.connect(lambda: self.chooseImageRequested.emit(z))
            rmz = menu.addAction(f"Remove the {noun} from {zname} only")
            rmz.setShortcut(QKeySequence(Qt.Key_Delete))
            rmz.triggered.connect(lambda: self.delete_in_zone(z))
            menu.addSeparator()
            self._header(menu, f"Whole {noun} ({n_vis} zone{'s' if n_vis != 1 else ''})")
            self._add_fit_and_span(menu, idx, z, f"Flip whole {noun} horizontally")
            rep = menu.addAction(f"Replace {noun} image…")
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
            rep = menu.addAction("Replace image… (keeps fit and flip)")
            rep.triggered.connect(lambda: self.replaceImageRequested.emit(idx))
            rev = menu.addAction(reveal)
            rev.triggered.connect(lambda: reveal_in_file_manager(pl.path))
            menu.addSeparator()
            under = any(p.covers(z) for p in self.comp.placements[:idx])
            rm = menu.addAction("Remove image" + (" (shows what's underneath)" if under else ""))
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
