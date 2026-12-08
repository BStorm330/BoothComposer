"""Media bucket: browse a folder of images and videos as thumbnails and drag them into zones."""
from __future__ import annotations

import os
import re

from PySide6.QtCore import (QFileSystemWatcher, QMimeData, QObject, QPoint, QRect, QRunnable, QSize,
                            QStandardPaths, Qt, QThreadPool, QTimer, QUrl, Signal)
from PySide6.QtGui import QBrush, QColor, QDrag, QFont, QIcon, QImage, QImageReader, QPainter, QPixmap
from PySide6.QtWidgets import (QFileDialog, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMenu,
                               QListWidgetItem, QSlider, QToolButton, QVBoxLayout, QWidget)

from . import theme
from .dragdiag import LOG
from .media import is_supported, is_video_path, normalize_image

PATH_ROLE = Qt.UserRole + 1
DIR_ROLE = Qt.UserRole + 2
THUMB_MAX = 256


def natural_key(name: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", name)]


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


class _ThumbSignals(QObject):
    done = Signal(str, int, QImage, str)  # path, generation, image, "w×h"


class _ThumbJob(QRunnable):
    def __init__(self, path: str, generation: int, signals: _ThumbSignals):
        super().__init__()
        self.path, self.generation, self.signals = path, generation, signals
        self.setAutoDelete(True)

    def run(self) -> None:
        if is_video_path(self.path):
            from .video import thumbnail
            try:
                img, info = thumbnail(self.path, THUMB_MAX)
            except Exception:  # unreadable clip: show the broken icon
                img, info = QImage(), ""
            try:
                self.signals.done.emit(self.path, self.generation, img, info)
            except RuntimeError:
                pass
            return
        reader = QImageReader(self.path)
        reader.setAutoTransform(True)
        sz = reader.size()
        info = f"{sz.width()}×{sz.height()}" if sz.isValid() else ""
        if sz.isValid() and max(sz.width(), sz.height()) > THUMB_MAX:
            reader.setScaledSize(sz.scaled(THUMB_MAX, THUMB_MAX, Qt.KeepAspectRatio))
        img = reader.read()
        if not img.isNull():
            # Same clean-up as the compositor: no @2x half-size icons, sRGB colours.
            img = normalize_image(img)
            if max(img.width(), img.height()) > THUMB_MAX:
                img = img.scaled(THUMB_MAX, THUMB_MAX, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        try:
            self.signals.done.emit(self.path, self.generation, img, info)
        except RuntimeError:
            pass  # bucket was destroyed while we were working


def _square(img: QImage) -> QImage:
    """Centre a thumbnail in a THUMB_MAX square. The grid uses one item size
    for everything, so every icon must have the same shape or wide and tall
    files get squeezed and their names cut off."""
    if img.width() == THUMB_MAX and img.height() == THUMB_MAX:
        return img
    out = QImage(THUMB_MAX, THUMB_MAX, QImage.Format_ARGB32_Premultiplied)
    out.fill(Qt.transparent)
    p = QPainter(out)
    p.setRenderHint(QPainter.SmoothPixmapTransform)
    fitted = img.size().scaled(THUMB_MAX, THUMB_MAX, Qt.KeepAspectRatio)
    x, y = (THUMB_MAX - fitted.width()) // 2, (THUMB_MAX - fitted.height()) // 2
    p.drawImage(QRect(x, y, fitted.width(), fitted.height()), img)
    p.end()
    return out


def _placeholder_icon() -> QIcon:
    pix = QPixmap(THUMB_MAX, THUMB_MAX)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(255, 255, 255, 14))
    p.drawRoundedRect(28, 48, 200, 160, 14, 14)
    p.setBrush(QColor(255, 255, 255, 40))
    for i in range(3):
        p.drawEllipse(92 + i * 28, 122, 14, 14)
    p.end()
    return QIcon(pix)


def _folder_icon() -> QIcon:
    pix = QPixmap(THUMB_MAX, THUMB_MAX)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#b98a2e"))
    p.drawRoundedRect(30, 58, 90, 40, 10, 10)
    p.setBrush(QColor("#e2ad45"))
    p.drawRoundedRect(30, 76, 196, 130, 12, 12)
    p.setBrush(QColor(255, 255, 255, 40))
    p.drawRoundedRect(30, 76, 196, 16, 8, 8)
    p.end()
    return QIcon(pix)


def _broken_icon() -> QIcon:
    pix = QPixmap(THUMB_MAX, THUMB_MAX)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor(120, 30, 40, 120))
    p.drawRoundedRect(28, 48, 200, 160, 14, 14)
    p.setPen(QColor(255, 160, 160))
    f = QFont()
    f.setPixelSize(64)
    f.setBold(True)
    p.setFont(f)
    p.drawText(pix.rect(), Qt.AlignCenter, "?")
    p.end()
    return QIcon(pix)


class ThumbList(QListWidget):
    """Icon grid that drags real file URLs, so it behaves like Explorer."""

    backRequested = Signal()
    dragFailed = Signal(str)  # a drag ended without landing anywhere: explain why

    def keyPressEvent(self, e) -> None:
        if e.key() == Qt.Key_Backspace or (e.key() == Qt.Key_Up and e.modifiers() & Qt.AltModifier):
            self.backRequested.emit()
            return
        super().keyPressEvent(e)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setViewMode(QListWidget.IconMode)
        self.setResizeMode(QListWidget.Adjust)
        self.setMovement(QListWidget.Static)
        self.setSelectionMode(QListWidget.ExtendedSelection)
        self.setDragEnabled(True)
        self.setDragDropMode(QListWidget.DragOnly)
        self.setUniformItemSizes(True)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.ElideMiddle)
        self.setSpacing(4)
        self.setVerticalScrollMode(QListWidget.ScrollPerPixel)

    def mimeTypes(self):
        return ["text/uri-list"]

    def mimeData(self, items):
        mime = QMimeData()
        mime.setUrls([QUrl.fromLocalFile(i.data(PATH_ROLE)) for i in items if not i.data(DIR_ROLE)])
        return mime

    def startDrag(self, _actions) -> None:
        items = [i for i in self.selectedItems() if not i.data(DIR_ROLE)]
        if not items:
            return
        from PySide6.QtCore import qVersion
        from PySide6.QtGui import QGuiApplication
        LOG.reset()
        drag = self.build_drag(items)
        LOG.write(f"start bucket drag: {len(items)} file(s) first={items[0].data(PATH_ROLE)!r} "
                  f"pixmap={drag.pixmap().width()}x{drag.pixmap().height()} "
                  f"hotspot=({drag.hotSpot().x()},{drag.hotSpot().y()}) qt={qVersion()} "
                  f"platform={QGuiApplication.platformName()} dpr={self.devicePixelRatioF()}")
        result = drag.exec(Qt.CopyAction)  # never Move: files on disk must not be touched
        LOG.write(f"end bucket drag result={result} {LOG.summary()}")
        if result == Qt.IgnoreAction and LOG.drops == 0:
            self.dragFailed.emit(LOG.failure_message())

    def drag_pixmap(self, items) -> QPixmap:
        pix = items[0].icon().pixmap(QSize(theme.DRAG_IMAGE_MAX - 14, theme.DRAG_IMAGE_MAX - 14))
        if len(items) > 1:
            pix = self._stack_badge(pix, len(items))
        return pix

    def build_drag(self, items) -> QDrag:
        drag = QDrag(self)
        drag.setMimeData(self.mimeData(items))
        drag.setPixmap(self.drag_pixmap(items))
        drag.setHotSpot(theme.drag_hotspot())  # image beside the pointer, not under it
        return drag

    @staticmethod
    def _stack_badge(pix: QPixmap, n: int) -> QPixmap:
        out = QPixmap(pix.size() + QSize(14, 14))
        out.fill(Qt.transparent)
        p = QPainter(out)
        p.setRenderHint(QPainter.Antialiasing)
        p.drawPixmap(0, 14, pix)
        p.setPen(Qt.NoPen)
        p.setBrush(theme.ACCENT_DARK)
        p.drawEllipse(out.width() - 24, 0, 24, 24)
        p.setPen(QColor("white"))
        f = QFont()
        f.setBold(True)
        f.setPixelSize(12)
        p.setFont(f)
        p.drawText(out.width() - 24, 0, 24, 24, Qt.AlignCenter, str(n))
        p.end()
        return out


class MediaBucket(QWidget):
    imageActivated = Signal(str)
    folderChanged = Signal(str)
    statusMessage = Signal(str)
    refreshed = Signal()  # folder re-read: the main window re-checks placed files too
    normalizeRequested = Signal(str, str)  # right-click → a batch tool on a folder (path, "images"/"videos"/"carousel")

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._folder = ""
        self._generation = 0
        self._items: dict[str, QListWidgetItem] = {}
        self._thumbs: dict[tuple[str, float], tuple[QIcon, str]] = {}
        self._used: set[str] = set()
        self._placeholder = _placeholder_icon()
        self._folder_icon = _folder_icon()
        self._broken = _broken_icon()
        self._signals = _ThumbSignals(self)
        self._signals.done.connect(self._on_thumb)
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(max(2, min(6, QThreadPool.globalInstance().maxThreadCount())))
        self._watcher = QFileSystemWatcher(self)
        self._watcher.directoryChanged.connect(lambda _p: self._refresh_timer.start())
        self._refresh_timer = QTimer(self, singleShot=True, interval=500)
        self._refresh_timer.timeout.connect(self.refresh)

        title = QLabel("Media bucket")
        title.setObjectName("panelTitle")
        self.browse_btn = QToolButton(text="Browse…")
        self.browse_btn.setToolTip("Choose a folder of images and videos (Ctrl+O)")
        self.browse_btn.clicked.connect(self.browse)
        self.up_btn = QToolButton(text="↑ Up")
        self.up_btn.setToolTip("Go to the parent folder (Backspace)")
        self.up_btn.clicked.connect(self.go_up)
        self.refresh_btn = QToolButton(text="⟳")
        self.refresh_btn.setToolTip("Refresh")
        self.refresh_btn.clicked.connect(self.refresh)
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Folder path — paste one and press Enter")
        self.path_edit.returnPressed.connect(lambda: self.set_folder(self.path_edit.text().strip().strip('"')))
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText("Filter…")
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.setFixedWidth(170)
        self.filter_edit.textChanged.connect(lambda _t: self.refresh())
        self.size_slider = QSlider(Qt.Horizontal)
        self.size_slider.setRange(64, 220)
        self.size_slider.setValue(120)
        self.size_slider.setFixedWidth(110)
        self.size_slider.setToolTip("Thumbnail size")
        self.size_slider.valueChanged.connect(self._apply_icon_size)
        self.count_label = QLabel("")
        self.count_label.setObjectName("dim")

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        top.addWidget(title)
        top.addSpacing(8)
        top.addWidget(self.browse_btn)
        top.addWidget(self.up_btn)
        top.addWidget(self.refresh_btn)
        top.addWidget(self.path_edit, 1)
        top.addWidget(self.filter_edit)
        top.addWidget(self.size_slider)
        top.addWidget(self.count_label)

        self.list = ThumbList()
        self.list.itemActivated.connect(self._on_activated)
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._context_menu)
        self.list.backRequested.connect(self.go_up)
        self.list.dragFailed.connect(lambda m: self.statusMessage.emit(m))
        self.empty_hint = QLabel("Pick a folder with Browse…, or drag a folder here from File Explorer.\n"
                                 "Then drag thumbnails up into the booth zones.\n"
                                 "Double-click a thumbnail to drop it into the selected zone.")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        self.empty_hint.setObjectName("dim")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(8)
        lay.addLayout(top)
        lay.addWidget(self.list, 1)
        lay.addWidget(self.empty_hint)
        self.setAcceptDrops(True)  # drop a folder from File Explorer to open it
        self._apply_icon_size(self.size_slider.value())
        self._update_hint()

    # ------------------------------------------------------------------ public
    @property
    def folder(self) -> str:
        return self._folder

    def browse(self) -> None:
        start = self._folder or QStandardPaths.writableLocation(QStandardPaths.PicturesLocation)
        path = QFileDialog.getExistingDirectory(self, "Choose a folder of images and videos", start)
        if path:
            self.set_folder(path)

    def go_up(self) -> None:
        if not self._folder:
            return
        parent = os.path.dirname(os.path.normpath(self._folder))
        if parent and parent != os.path.normpath(self._folder):
            self.set_folder(parent)

    def set_folder(self, path: str) -> bool:
        if not path or not os.path.isdir(path):
            self.statusMessage.emit(f"Folder not found: {path}")
            self.path_edit.setText(self._folder)
            return False
        path = os.path.normpath(os.path.abspath(path))
        if self._watcher.directories():
            self._watcher.removePaths(self._watcher.directories())
        self._watcher.addPath(path)
        self._folder = path
        self.path_edit.setText(path)
        self.refresh()
        self.folderChanged.emit(path)
        return True

    def set_used_paths(self, paths) -> None:
        self._used = {os.path.normcase(os.path.abspath(p)) for p in paths}
        for path, item in self._items.items():
            self._style_item(item, path)

    def thumbnail_size(self) -> int:
        return self.size_slider.value()

    def set_thumbnail_size(self, size: int) -> None:
        self.size_slider.setValue(size)

    # ---------------------------------------------------------------- internals
    def refresh(self) -> None:
        self._generation += 1
        gen = self._generation
        self.list.clear()
        self._items.clear()
        if not self._folder:
            self._update_hint()
            return
        needle = self.filter_edit.text().strip().lower()
        dirs, files = [], []
        try:
            with os.scandir(self._folder) as it:
                for entry in it:
                    if entry.name.startswith("."):
                        continue
                    if needle and needle not in entry.name.lower():
                        continue
                    try:
                        if entry.is_dir():
                            dirs.append(entry)
                        elif entry.is_file() and is_supported(entry.name):
                            files.append(entry)
                    except OSError:
                        continue
        except OSError as exc:
            self.statusMessage.emit(f"Can't read folder: {exc}")
        dirs.sort(key=lambda e: natural_key(e.name))
        files.sort(key=lambda e: natural_key(e.name))
        for d in dirs:
            item = QListWidgetItem(self._folder_icon, d.name)
            item.setData(PATH_ROLE, d.path)
            item.setData(DIR_ROLE, True)
            item.setToolTip(f"{d.name}\nFolder — double-click to open")
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.list.addItem(item)
        for f in files:
            try:
                st = f.stat()
                mtime, size = st.st_mtime, st.st_size
            except OSError:
                mtime, size = 0.0, 0
            item = QListWidgetItem(self._placeholder, f.name)
            item.setData(PATH_ROLE, f.path)
            item.setData(DIR_ROLE, False)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled)
            item.setData(Qt.UserRole + 3, size)
            self._items[os.path.normcase(f.path)] = item
            cached = self._thumbs.get((os.path.normcase(f.path), mtime))
            if cached:
                item.setIcon(cached[0])
                item.setToolTip(self._tooltip(f.name, cached[1], size))
            else:
                item.setToolTip(self._tooltip(f.name, "", size))
                self._pool.start(_ThumbJob(f.path, gen, self._signals))
            item.setData(Qt.UserRole + 4, mtime)
            self._style_item(item, f.path)
            self.list.addItem(item)
        n_vid = sum(1 for f in files if is_video_path(f.name))
        n_img = len(files) - n_vid
        bits = [f"{n_img} image{'s' if n_img != 1 else ''}"]
        if n_vid:
            bits.append(f"{n_vid} video{'s' if n_vid != 1 else ''}")
        if dirs:
            bits.append(f"{len(dirs)} folder{'s' if len(dirs) != 1 else ''}")
        self.count_label.setText(" · ".join(bits))
        self.up_btn.setEnabled(os.path.dirname(self._folder) != self._folder)
        self._update_hint()
        self.refreshed.emit()

    def _update_hint(self) -> None:
        self.empty_hint.setVisible(not self._folder)
        self.list.setVisible(bool(self._folder))

    @staticmethod
    def _tooltip(name: str, dims: str, size: int) -> str:
        parts = [name]
        if dims:
            parts.append(dims if "fps" in dims else f"{dims} px")
        if size:
            parts.append(human_size(size))
        parts.append("Drag into a zone, or double-click to place in the selected zone")
        return "\n".join(parts)

    def _on_thumb(self, path: str, gen: int, img: QImage, info: str) -> None:
        key = os.path.normcase(path)
        item = self._items.get(key)
        mtime = item.data(Qt.UserRole + 4) if item is not None else None
        icon = QIcon(QPixmap.fromImage(_square(img))) if not img.isNull() else self._broken
        if mtime is not None:
            self._thumbs[(key, mtime)] = (icon, info)
            if len(self._thumbs) > 3000:
                self._thumbs.pop(next(iter(self._thumbs)))
        if gen != self._generation or item is None:
            return
        item.setIcon(icon)
        item.setToolTip(self._tooltip(os.path.basename(path), info, item.data(Qt.UserRole + 3) or 0))

    def _style_item(self, item: QListWidgetItem, path: str) -> None:
        used = os.path.normcase(os.path.abspath(path)) in self._used
        f = item.font()
        f.setBold(used)
        item.setFont(f)
        item.setForeground(QBrush(theme.ACCENT if used else theme.TEXT))

    def _apply_icon_size(self, size: int) -> None:
        self.list.setIconSize(QSize(size, size))
        fm = self.list.fontMetrics()
        self.list.setGridSize(QSize(size + 22, size + fm.height() + 18))

    def context_menu(self, pos=None) -> QMenu:
        """Right-click menu: normalize the folder under the pointer, or this one."""
        menu = QMenu(self)
        item = self.list.itemAt(pos) if pos is not None else None
        if item is not None and item.data(DIR_ROLE):
            sub = item.data(PATH_ROLE)
            name = os.path.basename(sub)
            for kind in ("images", "videos"):
                menu.addAction(f"Normalize {kind} in “{name}” for the LED player…",
                               lambda k=kind: self.normalizeRequested.emit(sub, k))
            menu.addAction(f"Photo carousel from “{name}”…", lambda: self.normalizeRequested.emit(sub, "carousel"))
            if self._folder:
                menu.addSeparator()
        if self._folder:
            for kind in ("images", "videos"):
                menu.addAction(f"Normalize {kind} in this folder for the LED player…",
                               lambda k=kind: self.normalizeRequested.emit(self._folder, k))
            menu.addAction("Photo carousel from this folder…",
                           lambda: self.normalizeRequested.emit(self._folder, "carousel"))
        return menu

    def _context_menu(self, pos) -> None:
        menu = self.context_menu(pos)
        if menu.actions():
            menu.exec(self.list.viewport().mapToGlobal(pos))

    def _on_activated(self, item: QListWidgetItem) -> None:
        path = item.data(PATH_ROLE)
        if item.data(DIR_ROLE):
            self.set_folder(path)
        else:
            self.imageActivated.emit(path)

    # ------------------------------------------------------------ drag/drop
    def _dropped_folder(self, e) -> str | None:
        if e.source() is self.list:  # a thumbnail dragged back onto its own list
            return None
        mime = e.mimeData()
        if not mime.hasUrls():
            return None
        for url in mime.urls():
            if url.isLocalFile() and os.path.isdir(url.toLocalFile()):
                return os.path.normpath(url.toLocalFile())
        return None

    def _set_drop_highlight(self, on: bool) -> None:
        self.list.setStyleSheet(
            f"QListWidget {{ border: 2px dashed {theme.ACCENT.name()}; background: #10242f; }}" if on else "")
        if on:
            self.count_label.setText("Drop to open this folder")
        elif self._folder:
            self.refresh()

    def dragEnterEvent(self, e) -> None:
        if self._dropped_folder(e):
            e.setDropAction(Qt.CopyAction)
            e.accept()
            self._set_drop_highlight(True)
        else:
            e.ignore()

    def dragMoveEvent(self, e) -> None:
        if self._dropped_folder(e):
            e.setDropAction(Qt.CopyAction)
            e.accept()
        else:
            e.ignore()

    def dragLeaveEvent(self, _e) -> None:
        self._set_drop_highlight(False)

    def dropEvent(self, e) -> None:
        folder = self._dropped_folder(e)
        self.list.setStyleSheet("")
        if not folder:
            e.ignore()
            return
        e.setDropAction(Qt.CopyAction)
        e.accept()
        if self.set_folder(folder):
            self.statusMessage.emit(f"Opened {folder}")
