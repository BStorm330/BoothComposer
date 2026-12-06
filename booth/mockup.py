"""3D-style booth preview: folds the flat raster into the physical booth shape.

Each zone becomes a vertical panel whose direction comes from ``Zone.facing``.
Panels are projected with a simple perspective camera and texture-mapped with
QTransform.quadToQuad. It's plain QPainter, so no OpenGL drivers are needed on
show laptops.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (QColor, QFont, QImage, QLinearGradient, QPainter, QPainterPath, QPen,
                           QPolygonF, QRadialGradient, QTransform)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from . import theme
from .layout import BoothLayout

DEFAULT_VIEW = (32.0, 14.0)


def _face_button_label(name: str) -> str:
    return name[:-5] if name.lower().endswith(" side") else name


def view_presets(layout: BoothLayout) -> list[tuple[str, float, float]]:
    """Camera buttons for a layout: one straight-on view per face, plus angled
    views between faces when there are few enough to fit (booth, corner)."""
    faces = layout.faces
    out: list[tuple[str, float, float]] = []
    for i, f in enumerate(faces):
        out.append((_face_button_label(f.name), -f.facing, 8.0))
        if i + 1 < len(faces) and len(faces) <= 3:
            g = faces[i + 1]
            if len(faces) == 2:
                label = "Corner"
            else:
                outer = f if i == 0 else g
                label = "¾ " + _face_button_label(outer.name)
            out.append((label, -(f.facing + g.facing) / 2, 14.0))
    return out


def default_view(layout: BoothLayout) -> tuple[float, float]:
    """Start looking at the first corner, so two faces are in view."""
    faces = layout.faces
    if len(faces) >= 2:
        return (-(faces[0].facing + faces[1].facing) / 2, 10.0 if layout.portrait else 14.0)
    return (0.0, 10.0)


@dataclass
class _Face:
    kind: str  # "panel" or "cap"
    zone: int
    screen: list[QPointF]
    depth: float
    facing_camera: bool
    grazing: float  # 0 = facing the camera straight on, 1 = edge-on


def render_booth(p: QPainter, rect: QRectF, layout: BoothLayout, composite: QImage,
                 yaw_deg: float, pitch_deg: float, zoom: float = 1.0, *,
                 seams: bool = False, draw_background: bool = True) -> None:
    """Draw the booth into ``rect`` on painter ``p``."""
    p.save()
    p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
    if draw_background:
        g = QLinearGradient(rect.topLeft(), rect.bottomLeft())
        g.setColorAt(0.0, QColor("#22262d"))
        g.setColorAt(0.62, QColor("#15171b"))
        g.setColorAt(1.0, QColor("#0c0d10"))
        p.fillRect(rect, g)

    H = float(layout.height)
    # Walk the floor path left-to-right in pixel order.
    pts = [(0.0, 0.0)]
    defs = []
    x = z = 0.0
    for i, zone in enumerate(layout.faces):
        phi = math.radians(zone.facing)
        dx, dz = math.cos(phi), -math.sin(phi)
        x2, z2 = x + dx * zone.width, z + dz * zone.width
        defs.append((i, (x, z), (x2, z2), (math.sin(phi), math.cos(phi))))
        x, z = x2, z2
        pts.append((x, z))
    xs = [q[0] for q in pts]
    zs = [q[1] for q in pts]
    cx, cz = (min(xs) + max(xs)) / 2, (min(zs) + max(zs)) / 2
    cy = H / 2
    rh = max(math.hypot(px - cx, pz - cz) for px, pz in pts) or 1.0

    yaw, pitch = math.radians(yaw_deg), math.radians(pitch_deg)
    cyw, syw, cp, sp = math.cos(yaw), math.sin(yaw), math.cos(pitch), math.sin(pitch)
    dist = max(rh, H) * 6.0

    def rot(X: float, Y: float, Z: float) -> tuple[float, float, float]:
        X1 = X * cyw + Z * syw
        Z1 = -X * syw + Z * cyw
        return X1, Y * cp - Z1 * sp, Y * sp + Z1 * cp

    def to_cam(X: float, Y: float, Z: float) -> tuple[float, float, float]:
        return rot(X - cx, Y - cy, Z - cz)

    # Fit: horizontal extent is yaw-invariant, vertical depends on pitch only,
    # so the booth doesn't "breathe" while orbiting.
    near = dist / (dist - rh)
    rv = (H / 2) * abs(cp) + rh * abs(sp)
    f_w = (rect.width() / 2 * 0.86) / (rh * near / dist)
    f_h = (rect.height() / 2 * 0.80) / (rv * near / dist)
    f = min(f_w, f_h) * zoom
    scx = rect.center().x()
    scy = rect.center().y() + rect.height() * 0.02

    def project(X: float, Y: float, Z: float) -> tuple[QPointF, float]:
        Xc, Yc, Zc = to_cam(X, Y, Z)
        k = f / max(1e-3, dist - Zc)
        return QPointF(scx + Xc * k, scy - Yc * k), Zc

    # Floor shadow.
    floor = [project(px, 0.0, pz)[0] for px, pz in pts]
    fc = QPointF(sum(q.x() for q in floor) / len(floor), sum(q.y() for q in floor) / len(floor))
    p.setPen(Qt.NoPen)
    for grow, alpha in ((1.45, 22), (1.28, 34), (1.14, 52), (1.04, 80)):
        poly = QPolygonF([QPointF(fc.x() + (q.x() - fc.x()) * grow, fc.y() + (q.y() - fc.y()) * grow)
                          for q in floor])
        path = QPainterPath()
        path.addPolygon(poly)
        path.closeSubpath()
        p.setBrush(QColor(0, 0, 0, alpha))
        p.drawPath(path)
    glow = QRadialGradient(fc, max(40.0, f * rh / dist * 1.4))
    glow.setColorAt(0.0, QColor(41, 182, 246, 26))
    glow.setColorAt(1.0, QColor(41, 182, 246, 0))
    p.setBrush(glow)
    p.drawEllipse(fc, f * rh / dist * 1.5, f * rh / dist * 0.5)

    faces: list[_Face] = []
    for i, (ax, az), (bx, bz), (nx, nz) in defs:
        corners = [(ax, H, az), (bx, H, bz), (bx, 0.0, bz), (ax, 0.0, az)]
        proj = [project(*c) for c in corners]
        screen = [q[0] for q in proj]
        depth = sum(q[1] for q in proj) / 4
        mx, mz = (ax + bx) / 2, (az + bz) / 2
        c_cam = to_cam(mx, H / 2, mz)
        n_cam = rot(nx, 0.0, nz)
        view = (-c_cam[0], -c_cam[1], dist - c_cam[2])
        vlen = math.sqrt(sum(v * v for v in view)) or 1.0
        dot = (n_cam[0] * view[0] + n_cam[1] * view[1] + n_cam[2] * view[2]) / vlen
        faces.append(_Face("panel", i, screen, depth, dot > 0, 1.0 - max(0.0, min(1.0, abs(dot)))))

    faces.sort(key=lambda fc_: fc_.depth)

    edge_pen = QPen(QColor(0, 0, 0, 200), 1.2)
    edge_pen.setCosmetic(True)
    for face in faces:
        poly = QPolygonF(face.screen)
        zone = layout.faces[face.zone]
        if face.facing_camera and not composite.isNull():
            tex = composite.copy(zone.x, 0, zone.width, layout.height)
            src = QPolygonF([QPointF(0, 0), QPointF(zone.width, 0),
                             QPointF(zone.width, layout.height), QPointF(0, layout.height)])
            t = QTransform()
            if QTransform.quadToQuad(src, poly, t):
                p.save()
                p.setTransform(t, True)
                p.drawImage(QRectF(0, 0, zone.width, layout.height), tex)
                if seams and layout.cabinet_w > 0 and layout.cabinet_h > 0:
                    seam_pen = QPen(QColor(0, 0, 0, 120), 1.0)
                    seam_pen.setCosmetic(True)
                    p.setPen(seam_pen)
                    start = ((zone.x // layout.cabinet_w) + 1) * layout.cabinet_w
                    for gx in range(start, zone.x + zone.width, layout.cabinet_w):
                        lx = gx - zone.x
                        p.drawLine(QPointF(lx, 0), QPointF(lx, layout.height))
                    for gy in range(layout.cabinet_h, layout.height, layout.cabinet_h):
                        p.drawLine(QPointF(0, gy), QPointF(zone.width, gy))
                p.restore()
            # LEDs dim at grazing angles; this also helps the eye read the fold.
            dim = int(150 * face.grazing ** 1.6)
            if dim > 2:
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(0, 0, 0, dim))
                p.drawPolygon(poly)
        else:
            # Back of a cabinet (inside of the booth).
            p.setPen(Qt.NoPen)
            p.setBrush(QColor("#2b2f36") if face.facing_camera else QColor("#202328"))
            p.drawPolygon(poly)
        p.setPen(edge_pen)
        p.setBrush(Qt.NoBrush)
        p.drawPolygon(poly)

    # Top cap / table surface, visible when looking down on the booth.
    top = [project(px, H, pz) for px, pz in pts]
    cap_center = to_cam(cx, H, cz)
    up_cam = rot(0.0, 1.0, 0.0)
    view = (-cap_center[0], -cap_center[1], dist - cap_center[2])
    has_top = len(layout.faces) >= 3  # booth table / column top; a bare corner has none
    if has_top and up_cam[0] * view[0] + up_cam[1] * view[1] + up_cam[2] * view[2] > 0:
        poly = QPolygonF([q[0] for q in top])
        p.setBrush(QColor("#1a1c20"))
        p.setPen(QPen(QColor("#3a3f47"), 1.2))
        p.drawPolygon(poly)
    p.restore()


class BoothMockup(QWidget):
    viewChanged = Signal(float, float)

    def __init__(self, layout: BoothLayout, parent: QWidget | None = None):
        super().__init__(parent)
        self.layout_ = layout
        self._composite = QImage()
        self.yaw, self.pitch = default_view(layout)
        self.zoom = 1.0
        self.seams = False  # show the image only; cabinet seams are an editor-only option
        self._last = None
        self._spin = QTimer(self, interval=33)
        self._spin.timeout.connect(self._tick)
        self.setMinimumSize(280, 220)
        self.setCursor(Qt.OpenHandCursor)
        self.setToolTip("Drag to orbit · Scroll to zoom · Double-click to reset")

    def sizeHint(self) -> QSize:
        return QSize(560, 420)

    def set_layout(self, layout: BoothLayout) -> None:
        changed = layout != self.layout_
        self.layout_ = layout
        if changed:  # a different shape: start from its own default angle
            self.zoom = 1.0
            self.set_view(*default_view(layout))
        self.update()

    def set_composite(self, img: QImage) -> None:
        self._composite = img
        self.update()

    def set_view(self, yaw: float, pitch: float) -> None:
        self.yaw = ((yaw + 180.0) % 360.0) - 180.0
        self.pitch = max(-10.0, min(75.0, pitch))
        self.viewChanged.emit(self.yaw, self.pitch)
        self.update()

    def set_seams(self, on: bool) -> None:
        self.seams = on
        self.update()

    def set_spinning(self, on: bool) -> None:
        self._spin.start() if on else self._spin.stop()

    def is_spinning(self) -> bool:
        return self._spin.isActive()

    def _tick(self) -> None:
        self.set_view(self.yaw + 0.8, self.pitch)

    def render_image(self, size: QSize = QSize(1920, 1080)) -> QImage:
        img = QImage(size, QImage.Format_ARGB32_Premultiplied)
        img.fill(QColor("#15171b"))
        p = QPainter(img)
        render_booth(p, QRectF(0, 0, size.width(), size.height()), self.layout_, self._composite,
                     self.yaw, self.pitch, self.zoom, seams=self.seams)
        p.end()
        return img

    def paintEvent(self, _e) -> None:
        p = QPainter(self)
        render_booth(p, QRectF(self.rect()), self.layout_, self._composite, self.yaw, self.pitch,
                     self.zoom, seams=self.seams)
        p.setPen(theme.TEXT_DIM)
        f = QFont(self.font())
        f.setPointSizeF(f.pointSizeF() * 0.85)
        p.setFont(f)
        p.drawText(self.rect().adjusted(10, 0, -10, -8), Qt.AlignLeft | Qt.AlignBottom,
                   "Drag to orbit · Scroll to zoom · Double-click to reset")
        p.end()

    def mousePressEvent(self, e) -> None:
        if e.button() == Qt.LeftButton:
            self._last = e.position()
            self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e) -> None:
        if self._last is None:
            return
        d = e.position() - self._last
        self._last = e.position()
        self.set_view(self.yaw + d.x() * 0.45, self.pitch + d.y() * 0.3)

    def mouseReleaseEvent(self, _e) -> None:
        self._last = None
        self.setCursor(Qt.OpenHandCursor)

    def mouseDoubleClickEvent(self, _e) -> None:
        self.zoom = 1.0
        self.set_view(*default_view(self.layout_))

    def wheelEvent(self, e) -> None:
        steps = e.angleDelta().y() / 120.0
        self.zoom = max(0.4, min(3.0, self.zoom * (1.1 ** steps)))
        self.update()


class MockupPanel(QWidget):
    """Booth preview with view presets, spin and save."""

    saveRequested = Signal()

    def __init__(self, layout: BoothLayout, parent: QWidget | None = None):
        super().__init__(parent)
        self.view = BoothMockup(layout)
        title = QLabel("3D preview")
        title.setObjectName("panelTitle")
        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(4)
        head.addWidget(title)
        head.addStretch(1)
        self._preset_row = QHBoxLayout()
        self._preset_row.setSpacing(4)
        head.addLayout(self._preset_row)
        self._preset_buttons: list[QToolButton] = []
        self._build_presets(layout)
        head.addSpacing(6)
        self.spin_btn = QToolButton(text="⟳ Spin")
        self.spin_btn.setCheckable(True)
        self.spin_btn.setToolTip("Slowly rotate the booth (handy for showing clients)")
        self.spin_btn.toggled.connect(self.view.set_spinning)
        head.addWidget(self.spin_btn)
        self.save_btn = QToolButton(text="Save mockup…")
        self.save_btn.setToolTip("Save this view as a 1920×1080 PNG")
        self.save_btn.clicked.connect(self.saveRequested)
        head.addWidget(self.save_btn)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(6)
        lay.addLayout(head)
        lay.addWidget(self.view, 1)

    def _preset(self, yaw: float, pitch: float) -> None:
        self.spin_btn.setChecked(False)
        self.view.set_view(yaw, pitch)

    def _build_presets(self, layout: BoothLayout) -> None:
        for b in self._preset_buttons:
            self._preset_row.removeWidget(b)
            b.hide()
            b.setParent(None)  # gone at once, not at the next event-loop pass
            b.deleteLater()
        self._preset_buttons = []
        for label, yaw, pitch in view_presets(layout):
            b = QToolButton(text=label)
            b.setToolTip(f"View from {label}" if not label.startswith(("¾", "Corner"))
                         else "Angled view showing two sides")
            b.clicked.connect(lambda _=False, y=yaw, pt=pitch: self._preset(y, pt))
            self._preset_row.addWidget(b)
            self._preset_buttons.append(b)

    def preset_labels(self) -> list[str]:
        return [b.text() for b in self._preset_buttons]

    def set_layout(self, layout: BoothLayout) -> None:
        if layout != self.view.layout_:
            self._build_presets(layout)
        self.view.set_layout(layout)

    def set_composite(self, img: QImage) -> None:
        self.view.set_composite(img)
