"""Main window: toolbar on top, booth canvas + 3D preview in the middle, media bucket below."""
from __future__ import annotations

import os
import sys
from datetime import datetime
from fractions import Fraction

from PySide6.QtCore import (QByteArray, Signal, QElapsedTimer, QEvent, QFileSystemWatcher, QSettings, QSize, Qt,
                            QTimer)
from PySide6.QtGui import QAction, QColor, QGuiApplication, QIcon, QImage, QKeySequence, QPainter, QPixmap
from PySide6.QtWidgets import (QColorDialog, QComboBox, QFileDialog, QFrame, QLabel, QMainWindow,
                               QMenu, QMessageBox, QProgressDialog, QSizePolicy, QSplitter, QStackedWidget,
                               QButtonGroup, QHBoxLayout, QToolBar, QToolButton, QVBoxLayout, QWidget)

from . import __version__, theme, video
from .batchpage import BatchPage
from .bucket import MediaBucket
from .canvas import ZoneCanvas
from .compositor import Compositor
from .layout import BoothLayout
from .media import DEFAULT_DECODE_LIMIT, MediaLibrary, file_dialog_filter, is_supported
from .mockup import MockupPanel
from .model import FIT_MODES, FIT_STRETCH, Composition
from .transport import TransportBar


def _swatch_icon(color: QColor) -> QIcon:
    pix = QPixmap(18, 18)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(QColor(200, 200, 200))
    p.setBrush(color)
    p.drawRoundedRect(1, 1, 16, 16, 3, 3)
    p.end()
    return QIcon(pix)


def decode_limit_for(layout: BoothLayout) -> int:
    """Decode source images at up to ~2x the booth size (never below 2048 px)."""
    return max(DEFAULT_DECODE_LIMIT, 2 * max(layout.width, layout.height))


def _panel(widget: QWidget) -> QFrame:
    frame = QFrame()
    frame.setObjectName("panel")
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(1, 1, 1, 1)
    lay.addWidget(widget)
    return frame


class MainWindow(QMainWindow):
    def __init__(self, layouts: list[BoothLayout], warnings: list[str] | None = None,
                 start_folder: str | None = None, settings: QSettings | None = None):
        super().__init__()
        self.settings = settings or QSettings("BoothComposer", "BoothComposer")
        self.layouts = layouts
        saved = self.settings.value("layout_name", "", str)
        self.booth = next((l for l in layouts if l.name == saved), layouts[0])

        self.library = MediaLibrary(decode_limit=decode_limit_for(self.booth),
                                    box=QSize(self.booth.width, self.booth.height))
        self.compositor = Compositor(self.library)
        self.comp = self._new_composition(self.booth)
        # One render feeds everything: editor, 3D preview, export, copy, mockup.
        self._design = QImage()   # as the audience sees it
        self._output = QImage()   # what goes to the booth (layout mirrors applied)

        # Video playback. _t is the playhead in seconds; the piece is as long as
        # its longest clip and shorter clips loop.
        self._t = 0.0
        self._length = 0.0
        self._playing = False
        self._play_from = 0.0
        self._clock = QElapsedTimer()
        self._tick = QTimer(self)
        self._tick.setTimerType(Qt.PreciseTimer)
        self._tick.timeout.connect(self._on_tick)
        self._scrub_timer = QTimer(self, singleShot=True, interval=0)
        self._scrub_timer.timeout.connect(self.refresh_render)
        # Close clip files soon after they're last read, so other programs can
        # save over them (Windows won't replace a file that's open).
        self._release_timer = QTimer(self, interval=500)
        self._release_timer.timeout.connect(lambda: self.library.release_idle(video.RELEASE_AFTER))
        self._release_timer.start()

        # Re-render when a placed file changes on disk. Directories are watched
        # too, because many editors save by writing a new file and renaming it.
        self._source_watcher = QFileSystemWatcher(self)
        self._source_watcher.fileChanged.connect(self._schedule_source_refresh)
        self._source_watcher.directoryChanged.connect(self._schedule_source_refresh)
        self._source_timer = QTimer(self, singleShot=True, interval=250)
        self._source_timer.timeout.connect(self.refresh_render)

        self.canvas = ZoneCanvas(self.comp)
        self.canvas.chooseImageRequested.connect(self.choose_image_for_zone)
        self.canvas.replaceImageRequested.connect(self.replace_placement_image)
        self.canvas.folderDropped.connect(self.open_folder_in_bucket)
        self.canvas.statusMessage.connect(self.flash)
        self.canvas.zoneSelected.connect(lambda _z: self._update_status())
        self.mockup = MockupPanel(self.booth)
        self.mockup.saveRequested.connect(self.save_mockup)
        self.bucket = MediaBucket()
        self.bucket.imageActivated.connect(self.place_in_selected)
        self.bucket.statusMessage.connect(self.flash)
        self.bucket.folderChanged.connect(lambda p: self.settings.setValue("bucket_folder", p))
        self.bucket.refreshed.connect(self.refresh_render)

        self._build_toolbar()
        self._build_body()
        self._build_pages()
        self._build_statusbar()
        self._restore_settings(start_folder)
        self._update_title()
        self.refresh_render()
        if warnings:
            QTimer.singleShot(300, lambda: QMessageBox.warning(self, "Layouts", "\n\n".join(warnings)))

    # ----------------------------------------------------------------- build UI
    def _build_toolbar(self) -> None:
        tb = QToolBar("Controls")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setIconSize(QSize(18, 18))
        tb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        tb.setContextMenuPolicy(Qt.PreventContextMenu)
        self.addToolBar(Qt.TopToolBarArea, tb)

        if len(self.layouts) > 1:
            tb.addWidget(QLabel("Layout"))
            self.layout_combo = QComboBox()
            for l in self.layouts:
                self.layout_combo.addItem(l.label, l.name)
            self.layout_combo.setCurrentIndex(self.layouts.index(self.booth))
            self.layout_combo.activated.connect(self._on_layout_chosen)
            tb.addWidget(self.layout_combo)
            tb.addSeparator()

        self.act_undo = QAction("↶ Undo", self, shortcut=QKeySequence.Undo, triggered=self.comp.undo)
        self.act_redo = QAction("↷ Redo", self, triggered=self.comp.redo)
        self.act_redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        tb.addAction(self.act_undo)
        tb.addAction(self.act_redo)
        tb.addSeparator()

        tb.addWidget(QLabel("New drops"))
        self.fit_combo = QComboBox()
        for key, label in FIT_MODES:
            self.fit_combo.addItem(label, key)
        self.fit_combo.setToolTip("How newly dropped images fill their zone.\n"
                                  "Right-click a zone to change it per image.")
        self.fit_combo.currentIndexChanged.connect(
            lambda _i: setattr(self.canvas, "default_fit", self.fit_combo.currentData()))
        tb.addWidget(self.fit_combo)
        self.act_apply_fit = QAction("Apply to all", self, triggered=self.apply_fit_to_all)
        self.act_apply_fit.setToolTip("Use this fit mode for every image already placed")
        tb.addAction(self.act_apply_fit)

        self.act_bg = QAction(_swatch_icon(QColor(0, 0, 0)), "Letterbox", self, triggered=self.pick_background)
        self.act_bg.setToolTip("Colour behind images in Fit (letterbox) mode")
        tb.addAction(self.act_bg)
        tb.addSeparator()

        self.act_guides = QAction("Guides", self, checkable=True, checked=True)
        self.act_guides.setToolTip("Show zone boundaries and labels (G)")
        self.act_guides.setShortcut(QKeySequence("G"))
        self.act_guides.toggled.connect(self.canvas.set_show_guides)
        tb.addAction(self.act_guides)
        self.act_cabinets = QAction("Cabinet grid", self, checkable=True)
        self.act_cabinets.setToolTip(
            f"Show {self.booth.cabinet_w}×{self.booth.cabinet_h} px cabinet seams (C)")
        self.act_cabinets.setShortcut(QKeySequence("C"))
        self.act_cabinets.toggled.connect(self.canvas.set_show_cabinets)
        self.addAction(self.act_cabinets)  # keeps the C shortcut working; lives in the ⋯ menu
        self.act_preview = QAction("3D preview", self, checkable=True, checked=True)
        self.act_preview.setToolTip("Show the 3D preview (P)")
        self.act_preview.setShortcut(QKeySequence("P"))
        self.act_preview.toggled.connect(lambda on: self.mockup_frame.setVisible(on))
        tb.addAction(self.act_preview)
        tb.addSeparator()

        self.act_clear = QAction("Clear all", self, triggered=self.clear_all)
        tb.addAction(self.act_clear)

        # Less-used view options live here, out of the way.
        self.more_menu = QMenu(self)
        self.more_menu.addAction(self.act_cabinets)
        self.more_menu.addSeparator()
        self.more_menu.addAction("Open drag-and-drop log", self.open_drag_log)
        more = QToolButton()
        more.setText("⋯")
        more.setToolTip("More options")
        more.setPopupMode(QToolButton.InstantPopup)
        more.setMenu(self.more_menu)
        more.setStyleSheet("QToolButton::menu-indicator { image: none; width: 0; }")
        self.more_btn = more
        tb.addWidget(more)

        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        tb.addWidget(spacer)

        self.act_copy = QAction("Copy image", self, triggered=self.copy_to_clipboard)
        self.act_copy.setShortcut(QKeySequence("Ctrl+Shift+C"))
        self.act_copy.setToolTip("Copy the 960×384 output to the clipboard (Ctrl+Shift+C)")
        tb.addAction(self.act_copy)
        self.act_export = QAction(f"Export {self.booth.width}×{self.booth.height}…", self,
                                  triggered=self.export_image)
        self.act_export.setShortcut(QKeySequence("Ctrl+E"))
        self.act_export.setToolTip("Save the finished image (PNG/JPG), or the video as MP4 (Ctrl+E)")
        tb.addAction(self.act_export)
        btn = tb.widgetForAction(self.act_export)
        if isinstance(btn, QToolButton):
            btn.setObjectName("primary")

        self.act_open_folder = QAction(self, shortcut=QKeySequence.Open, triggered=lambda: self.bucket.browse())
        self.addAction(self.act_open_folder)
        self.act_play = QAction("Play / pause", self, shortcut=QKeySequence(Qt.Key_Space),
                                triggered=self.toggle_play)
        self.addAction(self.act_play)
        self.act_start = QAction("Back to start", self, shortcut=QKeySequence(Qt.Key_Home),
                                 triggered=lambda: self.seek(0.0))
        self.addAction(self.act_start)
        self.toolbar = tb

    def _build_body(self) -> None:
        self.transport = TransportBar()
        self.transport.playToggled.connect(self.toggle_play)
        self.transport.scrubbed.connect(self.seek)
        self.transport.rateChanged.connect(self._on_rate_changed)
        self.transport.hide()
        editor = QWidget()
        ed = QVBoxLayout(editor)
        ed.setContentsMargins(0, 0, 0, 0)
        ed.setSpacing(0)
        ed.addWidget(self.canvas, 1)
        ed.addWidget(self.transport)
        self.mockup_frame = _panel(self.mockup)
        self.canvas_frame = _panel(editor)
        self.bucket_frame = _panel(self.bucket)

        def splitter(orient, *stretch):
            sp = QSplitter(orient)
            sp.setChildrenCollapsible(False)
            sp.setHandleWidth(6)
            sp._stretch = stretch
            return sp

        # Wide shapes (booth, column): editor + 3D preview side by side, bucket below.
        self.h_split = splitter(Qt.Horizontal)
        self.v_split = splitter(Qt.Vertical)
        self.v_split.addWidget(self.h_split)
        # Tall shapes (corner): editor gets the full height, preview over bucket on the right.
        self.p_split = splitter(Qt.Horizontal)
        self.side_split = splitter(Qt.Vertical)
        self.p_split.addWidget(self.side_split)

        self.arrangement = QStackedWidget()
        self.arrangement.addWidget(self.v_split)
        self.arrangement.addWidget(self.p_split)
        self._portrait = None
        self._arrange(self.booth.portrait)

        holder = QWidget()
        lay = QVBoxLayout(holder)
        lay.setContentsMargins(8, 8, 8, 8)
        lay.addWidget(self.arrangement)
        self.compose_page = holder

    def _arrange(self, portrait: bool) -> None:
        """Lay the panels out for a wide or a tall shape."""
        if portrait == self._portrait:
            return
        if self._portrait is not None:
            self._save_split_states()
        self._portrait = portrait
        if portrait:
            self.p_split.insertWidget(0, self.canvas_frame)
            self.side_split.insertWidget(0, self.mockup_frame)
            self.side_split.insertWidget(1, self.bucket_frame)
            self.arrangement.setCurrentWidget(self.p_split)
            pairs = (("p_split", self.p_split, [460, 1100]), ("side_split", self.side_split, [520, 400]))
        else:
            self.h_split.insertWidget(0, self.canvas_frame)
            self.h_split.insertWidget(1, self.mockup_frame)
            self.v_split.insertWidget(1, self.bucket_frame)
            self.arrangement.setCurrentWidget(self.v_split)
            pairs = (("h_split", self.h_split, [1000, 600]), ("v_split", self.v_split, [560, 380]))
        for key, split, default in pairs:
            st = self.settings.value(key)
            if not (isinstance(st, QByteArray) and not st.isEmpty() and split.restoreState(st)):
                split.setSizes(default)

    def _save_split_states(self) -> None:
        if self._portrait:
            self.settings.setValue("p_split", self.p_split.saveState())
            self.settings.setValue("side_split", self.side_split.saveState())
        else:
            self.settings.setValue("h_split", self.h_split.saveState())
            self.settings.setValue("v_split", self.v_split.saveState())

    def _build_statusbar(self) -> None:
        sb = self.statusBar()
        self.zone_label = QLabel()
        self.out_label = QLabel(self._out_text())
        sb.addPermanentWidget(self.zone_label)
        sb.addPermanentWidget(self.out_label)

    # ------------------------------------------------------------------- pages
    def _build_pages(self) -> None:
        """Compose (the editor) and Batch (folder tools) as tabs above the toolbar."""
        self.batch = BatchPage(self.settings, bucket_folder=lambda: self.bucket.folder, layouts=self.layouts)
        self.batch.openInBucket.connect(self.show_in_bucket)
        self.bucket.normalizeRequested.connect(self.open_batch_for)
        self.pages = QStackedWidget()
        self.pages.addWidget(self.compose_page)
        self.pages.addWidget(self.batch)
        self.setCentralWidget(self.pages)

        self.page_tabs = PageTabs([("Compose", "Build images and videos for the LED object"),
                                   ("Batch", "Tools that work on a whole folder, like normalizing images")])
        self.page_tabs.currentChanged.connect(self._on_page)
        bar = QToolBar("Pages")
        bar.setObjectName("pagesBar")
        bar.setMovable(False)
        bar.setFloatable(False)
        bar.addWidget(self.page_tabs)
        self.pages_bar = bar
        self.insertToolBar(self.toolbar, bar)
        self.insertToolBarBreak(self.toolbar)
        # Shortcuts that only make sense on the Compose page.
        self._compose_actions = [self.act_undo, self.act_redo, self.act_guides, self.act_cabinets,
                                 self.act_preview, self.act_copy, self.act_export, self.act_open_folder,
                                 self.act_play, self.act_start]

    @property
    def on_batch(self) -> bool:
        return self.pages.currentWidget() is self.batch

    def _on_page(self, index: int) -> None:
        batch = index == 1
        if batch:
            self.pause()
            self.batch.on_show()
        self.pages.setCurrentIndex(index)
        self.toolbar.setVisible(not batch)
        for act in self._compose_actions:
            act.setEnabled(not batch)
        for w in (self.zone_label, self.out_label):
            w.setVisible(not batch)
        if not batch:
            self.refresh_render()  # also restores Undo/Redo to what the composition allows

    def show_page(self, name: str) -> None:
        self.page_tabs.setCurrentIndex(1 if name == "batch" else 0)

    def open_batch_for(self, folder: str, kind: str = "images") -> None:
        """Bucket right-click → Normalize: open the Batch page on that folder."""
        self.show_page("batch")
        self.batch.open_folder(folder, kind)

    def show_in_bucket(self, folder: str) -> None:
        """Batch → Open output in bucket."""
        self.show_page("compose")
        self.bucket.set_folder(folder)

    # ---------------------------------------------------------------- settings
    def _restore_settings(self, start_folder: str | None) -> None:
        s = self.settings
        geo = s.value("geometry")
        if isinstance(geo, QByteArray) and not geo.isEmpty():
            self.restoreGeometry(geo)
        else:
            self.resize(1600, 980)
        fit = s.value("default_fit", FIT_STRETCH, str)
        i = self.fit_combo.findData(fit)
        self.fit_combo.setCurrentIndex(max(0, i))
        self.canvas.default_fit = self.fit_combo.currentData()
        self.act_guides.setChecked(s.value("show_guides", True, bool))
        self.act_cabinets.setChecked(s.value("show_cabinets", False, bool))
        self.act_preview.setChecked(s.value("show_preview", True, bool))
        self.mockup_frame.setVisible(self.act_preview.isChecked())
        bg = QColor(s.value("letterbox", "#000000", str))
        if bg.isValid():
            bg.setAlpha(255)
            self.comp.background = bg
        self.act_bg.setIcon(_swatch_icon(self.comp.background))
        if s.value("mock_layout", "", str) == self.booth.name:
            self.mockup.view.set_view(float(s.value("mock_yaw", 32.0)), float(s.value("mock_pitch", 14.0)))
        self.bucket.set_thumbnail_size(int(s.value("thumb_size", 120)))
        self.transport.set_rate(s.value("video_fps", video.DEFAULT_FPS, str))
        folder = start_folder or s.value("bucket_folder", "", str)
        if folder and os.path.isdir(folder):
            self.bucket.set_folder(folder)

    def closeEvent(self, e) -> None:
        running = [p for p in self.batch.panels if p.busy]
        if running and QMessageBox.question(
                self, "Quit",
                f"“{running[0].TITLE}” is still running. Stop it and quit? "
                "Files already written stay in the output folder.") != QMessageBox.Yes:
            e.ignore()
            return
        self.pause()
        self.batch.shutdown()
        s = self.settings
        s.setValue("video_fps", self.transport.rate_label)
        s.setValue("geometry", self.saveGeometry())
        self._save_split_states()
        s.setValue("default_fit", self.fit_combo.currentData())
        s.setValue("show_guides", self.act_guides.isChecked())
        s.setValue("show_cabinets", self.act_cabinets.isChecked())
        s.setValue("show_preview", self.act_preview.isChecked())
        s.setValue("letterbox", self.comp.background.name())
        s.setValue("mock_yaw", self.mockup.view.yaw)
        s.setValue("mock_pitch", self.mockup.view.pitch)
        s.setValue("mock_layout", self.booth.name)
        s.setValue("thumb_size", self.bucket.thumbnail_size())
        s.setValue("layout_name", self.booth.name)
        self.mockup.view.set_spinning(False)
        self.library.clear()  # close video files and stop their read-ahead
        super().closeEvent(e)

    # ------------------------------------------------------------------- state
    def _new_composition(self, layout: BoothLayout) -> Composition:
        comp = Composition(layout, self, is_opaque=self.library.is_opaque)
        comp.changed.connect(self.refresh_render)
        return comp

    def refresh_render(self) -> None:
        """Render once and hand the same result to every view and save path.

        Called after every edit, when a placed file changes on disk, when the
        bucket is refreshed, when the window regains focus, and right before
        exporting, copying or saving a mockup. The library re-reads any file
        whose modified time or size changed, so nothing shows stale pixels.
        """
        self._update_length()
        self._design = self.compositor.render(self.comp, self._t, live=self._playing)
        self._output = Compositor.to_output(self._design, self.booth)
        self.canvas.set_composite(self._design)
        self.mockup.set_composite(self._design)
        self.act_undo.setEnabled(self.comp.can_undo())
        self.act_redo.setEnabled(self.comp.can_redo())
        has = bool(self.comp.placements)
        self.act_clear.setEnabled(has)
        self.act_apply_fit.setEnabled(has)
        self.bucket.set_used_paths(self.comp.used_paths())
        self._watch_sources()
        self._update_status()

    def _watch_sources(self) -> None:
        paths = {os.path.abspath(p) for p in self.comp.used_paths()}
        wanted = {p for p in paths if os.path.exists(p)}
        wanted |= {os.path.dirname(p) for p in paths if os.path.isdir(os.path.dirname(p))}
        current = set(self._source_watcher.files()) | set(self._source_watcher.directories())
        stale = sorted(current - wanted)
        if stale:
            self._source_watcher.removePaths(stale)
        new = sorted(wanted - current)
        if new:
            self._source_watcher.addPaths(new)

    def _schedule_source_refresh(self, _path: str = "") -> None:
        self._source_timer.start()

    def changeEvent(self, e) -> None:
        if e.type() == QEvent.ActivationChange:
            if self.isActiveWindow():
                # Network drives don't always report changes: re-check on refocus.
                if self.comp.placements:
                    self._schedule_source_refresh()
            elif not self._playing:
                # Off to another app (maybe to re-render a clip): let go of the files now.
                self.library.release_idle(0)
        super().changeEvent(e)

    def _update_status(self) -> None:
        filled = self.booth.zone_count - len(self.comp.empty_zones())
        sel = self.booth.zones[self.canvas.selected_zone].name
        self.zone_label.setText(f"Selected: {sel}   ·   {filled}/{self.booth.zone_count} zones filled")

    def _out_text(self) -> str:
        text = f"Output {self.booth.width} × {self.booth.height} px   ·   {self.booth.zones_label}"
        if self._length > 0:
            text += f"   ·   MP4 {video.format_time(self._length)} at {self.transport.rate_label} fps"
        mirrored = [self.booth.faces[i].name for i in self.booth.mirrored_faces]
        if mirrored:
            text += f"   ·   mirrored in export: {', '.join(mirrored)}"
        return text

    # ---------------------------------------------------------------- playback
    @property
    def fps(self) -> Fraction:
        return video.fps_value(self.transport.rate_label)

    @property
    def has_video(self) -> bool:
        return self._length > 0

    @property
    def playhead(self) -> float:
        return self._t

    def _update_length(self) -> None:
        """Length = longest clip. Show the transport only when there's video."""
        length = self.compositor.duration(self.comp)
        if length != self._length:
            self._length = length
            if length <= 0:
                self._stop_clock()
                self._t = 0.0
            elif self._t >= length:
                self._t %= length
            self.transport.set_length(length, self.fps)
            self.transport.setVisible(length > 0)
            if hasattr(self, "out_label"):
                self.out_label.setText(self._out_text())
        self.transport.set_time(self._t)

    def toggle_play(self) -> None:
        if self._playing:
            self.pause()
        else:
            self.play()

    def play(self) -> None:
        if self._length <= 0 or self._playing:
            return
        self._playing = True
        self._play_from = self._t
        self._clock.start()
        self._tick.start(max(8, int(1000 / min(60.0, float(self.fps)))))
        self.transport.set_playing(True)

    def _stop_clock(self) -> None:
        if self._playing:
            self._playing = False
            self._tick.stop()
            self.library.stop_live()
            self.transport.set_playing(False)

    def pause(self) -> None:
        """Stop playing and show the exact frame at the playhead."""
        if self._playing:
            self._stop_clock()
            self.refresh_render()

    def seek(self, t: float) -> None:
        if self._length <= 0:
            return
        self._t = max(0.0, t) % self._length
        if self._playing:
            self._play_from = self._t
            self._clock.restart()
            self._on_tick()
        else:
            self.transport.set_time(self._t)
            self._scrub_timer.start()  # render the latest position once events settle

    def _on_tick(self) -> None:
        if not self._playing or self._length <= 0:
            return
        self._t = (self._play_from + self._clock.elapsed() / 1000.0) % self._length
        self._design = self.compositor.render(self.comp, self._t, live=True)
        self.canvas.set_composite(self._design)
        if self.mockup_frame.isVisible():
            self.mockup.set_composite(self._design)
        self.transport.set_time(self._t)

    def _on_rate_changed(self, label: str) -> None:
        self.settings.setValue("video_fps", label)
        self.transport.set_length(self._length, self.fps)
        self.transport.set_time(self._t)
        if self._playing:
            self._tick.start(max(8, int(1000 / min(60.0, float(self.fps)))))
        if hasattr(self, "out_label"):
            self.out_label.setText(self._out_text())

    def _update_title(self) -> None:
        self.setWindowTitle(f"Booth Composer {__version__} — {self.booth.label}")

    def flash(self, msg: str, ms: int = 6000) -> None:
        self.statusBar().showMessage(msg, ms)

    # ----------------------------------------------------------------- actions
    def open_drag_log(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        from .dragdiag import LOG
        if not os.path.exists(LOG.path):
            LOG.write("log opened (no drags recorded yet)")
        QDesktopServices.openUrl(QUrl.fromLocalFile(LOG.path))

    def open_folder_in_bucket(self, folder: str) -> None:
        """A folder dropped on the zones opens in the media bucket."""
        if self.bucket.set_folder(folder):
            self.flash(f"Opened {folder} in the media bucket")

    def place_in_selected(self, path: str) -> None:
        """Bucket double-click: a new image in the selected zone, using New drops."""
        z = self.canvas.selected_zone
        self.comp.place(path, z, z, fit=self.canvas.default_fit)
        self.flash(f"Placed {os.path.basename(path)} → {self.booth.zones[z].name}")

    def _ask_image(self, title: str, start: str) -> str:
        path, _ = QFileDialog.getOpenFileName(self, title, start, file_dialog_filter())
        if path and not is_supported(path):
            QMessageBox.warning(self, "Unsupported file", f"Can't open {os.path.basename(path)}.")
            return ""
        return path

    def choose_image_for_zone(self, zone: int) -> None:
        """Double-click / Enter on a zone. Only ever changes that zone.

        * empty zone, or a zone showing part of a span: a new image goes on
          this zone only, using New drops; the span stays on the other zones.
        * a zone with its own image: replace the file, keeping fit and flip.
        """
        zname = self.booth.zones[zone].name
        idx = self.comp.top_index(zone)
        own = idx is not None and not self.comp.placements[idx].is_span
        start = os.path.dirname(self.comp.placements[idx].path) if idx is not None else self.bucket.folder
        path = self._ask_image(f"Choose image or video for {zname}" + (" only" if idx is not None and not own else ""),
                               start or "")
        if not path:
            return
        if own:
            self.comp.replace_path(idx, path)
            self.flash(f"Replaced the image on {zname} (kept its fit and flip)")
        else:
            self.comp.place(path, zone, zone, fit=self.canvas.default_fit)
            extra = f" — the {self.comp.span_noun(self.comp.placements[idx])} stays on the other zones" \
                if idx is not None else ""
            self.flash(f"Placed {os.path.basename(path)} on {zname} only{extra}")

    def replace_placement_image(self, index: int) -> None:
        """Explicit "Replace image…": new file, same zones, fit and flip."""
        if not 0 <= index < len(self.comp.placements):
            return
        pl = self.comp.placements[index]
        noun = self.comp.span_noun(pl) if pl.is_span else "image"
        path = self._ask_image(f"Replace {noun} image", os.path.dirname(pl.path))
        if path:
            self.comp.replace_path(index, path)
            self.flash(f"Replaced {noun} image with {os.path.basename(path)} (kept fit and flip)")

    def apply_fit_to_all(self) -> None:
        fit = self.fit_combo.currentData()
        if self.comp.set_fit_all(fit):
            self.flash(f"All images set to {self.fit_combo.currentText().lower()}")

    def pick_background(self) -> None:
        c = QColorDialog.getColor(self.comp.background, self, "Letterbox colour")
        if c.isValid():
            self.comp.set_background(c)
            self.act_bg.setIcon(_swatch_icon(self.comp.background))

    def clear_all(self) -> None:
        self.comp.clear_all()
        self.flash("Cleared all zones (Ctrl+Z to undo)")

    def _on_layout_chosen(self, index: int) -> None:
        new = self.layouts[index]
        if new is self.booth:
            return
        self.pause()
        if self.comp.placements and QMessageBox.question(
                self, "Switch layout", "Switching layouts clears the current zones. Continue?") \
                != QMessageBox.Yes:
            self.layout_combo.setCurrentIndex(self.layouts.index(self.booth))
            return
        self.booth = new
        if hasattr(self, "layout_combo"):
            self.layout_combo.setCurrentIndex(index)
        self.library.set_decode_limit(decode_limit_for(new), QSize(new.width, new.height))
        self._t = 0.0
        bg = self.comp.background
        self.comp = self._new_composition(new)
        self.comp.background = bg
        self.act_undo.triggered.disconnect()
        self.act_redo.triggered.disconnect()
        self.act_undo.triggered.connect(self.comp.undo)
        self.act_redo.triggered.connect(self.comp.redo)
        self.canvas.set_composition(self.comp)
        self.mockup.set_layout(new)
        self._arrange(new.portrait)
        self.act_cabinets.setToolTip(f"Show {new.cabinet_w}×{new.cabinet_h} px cabinet seams (C)")
        self.act_export.setText(f"Export {new.width}×{new.height}…")
        self.out_label.setText(self._out_text())
        self._update_title()
        self.refresh_render()

    def output_image(self) -> QImage:
        """Fresh render of the file that goes to the booth (also updates the views)."""
        self.refresh_render()
        return QImage(self._output)

    def design_image(self) -> QImage:
        """Fresh render of the artwork as seen by the audience (also updates the views)."""
        self.refresh_render()
        return QImage(self._design)

    def _base_name(self) -> str:
        """Front image's name if there is one, else a timestamp."""
        pl = self.comp.top(self.booth.zone_count // 2)
        if pl is not None:
            return os.path.splitext(os.path.basename(pl.path))[0]
        return "booth_" + datetime.now().strftime("%Y%m%d_%H%M")

    def export_image(self) -> None:
        """Export button: an MP4 when any zone holds video, otherwise a PNG/JPG."""
        if not self.comp.placements:
            QMessageBox.information(self, "Nothing to export",
                                    "Drop images or videos into the zones first, then export.")
            return
        self.pause()
        self.refresh_render()  # pick up any file edited since the last render
        missing = self.compositor.missing_paths(self.comp)
        if missing:
            names = "\n".join(os.path.basename(m) for m in missing)
            if QMessageBox.warning(self, "Missing files",
                                   f"These files can't be read and will export as red placeholders:\n\n{names}"
                                   "\n\nExport anyway?", QMessageBox.Yes | QMessageBox.No) != QMessageBox.Yes:
                return
        empty = self.comp.empty_zones()
        if empty:
            names = ", ".join(self.booth.zones[z].name for z in empty)
            if QMessageBox.question(self, "Empty zones",
                                    f"{names} {'is' if len(empty) == 1 else 'are'} empty and will be black.\n\n"
                                    "Export anyway?") != QMessageBox.Yes:
                return
        folder = self.settings.value("export_folder", "", str) or self.bucket.folder or ""
        base = os.path.join(folder, f"{self._base_name()}_booth_{self.booth.width}x{self.booth.height}")
        if self.has_video:
            path, chosen = QFileDialog.getSaveFileName(
                self, "Export booth video", base + ".mp4",
                "MP4 video (*.mp4);;PNG image of this frame (*.png);;JPEG image of this frame (*.jpg *.jpeg)")
        else:
            path, chosen = QFileDialog.getSaveFileName(
                self, "Export booth image", base + ".png", "PNG image (*.png);;JPEG image (*.jpg *.jpeg)")
        if not path:
            return
        ext = os.path.splitext(path)[1].lower()
        if ext not in (".png", ".jpg", ".jpeg", ".mp4"):
            ext = ".mp4" if chosen.startswith("MP4") else ".jpg" if chosen.startswith("JPEG") else ".png"
            path += ext
        if ext == ".mp4":
            self.export_video(path)
        else:
            self.write_output(path)

    def export_video(self, path: str) -> bool:
        """MP4 export with a progress window and Cancel."""
        n = max(1, round(self._length * self.fps))
        dlg = QProgressDialog(f"Exporting {os.path.basename(path)}…", "Cancel", 0, n, self)
        dlg.setWindowTitle("Export video")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)

        def progress(done: int, total: int, frame: QImage) -> bool:
            dlg.setLabelText(f"Exporting {os.path.basename(path)}\nFrame {done} of {total}")
            dlg.setValue(done)  # also keeps the window responsive
            if done % 6 == 0 or done == total:
                self.canvas.set_composite(frame)
            return not dlg.wasCanceled()

        try:
            return self.write_video(path, progress=progress)
        finally:
            dlg.close()

    def write_video(self, path: str, fps_label: str | None = None, progress=None) -> bool:
        """Render every frame from 0 to the end of the longest clip and write
        an H.264 MP4. Frames are exact (never skipped) and get the same mirror
        corrections as image exports. Writes to a temporary file first, so a
        cancelled or failed export never leaves a broken MP4 behind."""
        self.pause()
        length = self.compositor.duration(self.comp)
        if length <= 0:
            QMessageBox.information(self, "No video", "Put a video in a zone to export an MP4.")
            return False
        fps = video.fps_value(fps_label or self.transport.rate_label)
        n = max(1, round(length * fps))
        tmp = path + ".part"
        try:
            writer = video.Mp4Writer(tmp, self.booth.width, self.booth.height, fps)
        except Exception as exc:  # MediaError (odd size), OSError (can't write), codec trouble
            QMessageBox.critical(self, "Export failed", f"Couldn't start the video:\n{exc}")
            return False
        ok = False
        try:
            for i in range(n):
                t = float(Fraction(i) / fps)
                design = self.compositor.render(self.comp, t)
                writer.write(Compositor.to_output(design, self.booth))
                if progress is not None and not progress(i + 1, n, design):
                    writer.abort()
                    self.flash("Video export cancelled")
                    return False
            writer.close()
            os.replace(tmp, path)
            ok = True
        except Exception as exc:
            writer.abort()
            QMessageBox.critical(self, "Export failed", f"Couldn't write:\n{path}\n\n{exc}")
            return False
        finally:
            if not ok and os.path.exists(tmp):
                try:
                    os.remove(tmp)
                except OSError:
                    pass
            self.refresh_render()  # back to the frame at the playhead
        self.settings.setValue("export_folder", os.path.dirname(path))
        note = " (mirrored sides applied)" if self.booth.mirrored_faces else ""
        label = fps_label or self.transport.rate_label
        self.flash(f"Exported {n} frames ({video.format_time(n / fps)} at {label} fps){note} → {path}", 10000)
        return True

    def write_output(self, path: str) -> bool:
        """Render fresh and save the booth file. The editor and 3D preview are
        updated from the same render, so what you see is what gets written."""
        img = self.output_image()
        jpg = os.path.splitext(path)[1].lower() in (".jpg", ".jpeg")
        ok = img.save(path, "JPG" if jpg else "PNG", 95 if jpg else -1)
        if not ok:
            QMessageBox.critical(self, "Export failed", f"Couldn't write:\n{path}")
            return False
        self.settings.setValue("export_folder", os.path.dirname(path))
        note = " (mirrored sides applied)" if self.booth.mirrored_faces else ""
        self.flash(f"Exported {img.width()}×{img.height()}{note} → {path}", 10000)
        return True

    def copy_to_clipboard(self) -> None:
        self.pause()
        QGuiApplication.clipboard().setImage(self.output_image())
        what = f"frame at {video.format_time(self._t)}" if self.has_video else "image"
        self.flash(f"Copied {self.booth.width}×{self.booth.height} {what} to the clipboard")

    def save_mockup(self) -> None:
        folder = self.settings.value("export_folder", "", str) or self.bucket.folder or ""
        default = os.path.join(folder, f"{self._base_name()}_mockup.png")
        path, _ = QFileDialog.getSaveFileName(self, "Save booth mockup", default,
                                              "PNG image (*.png);;JPEG image (*.jpg *.jpeg)")
        if not path:
            return
        if os.path.splitext(path)[1].lower() not in (".png", ".jpg", ".jpeg"):
            path += ".png"
        self.write_mockup(path)

    def write_mockup(self, path: str, size: QSize = QSize(1920, 1080)) -> bool:
        self.pause()
        self.refresh_render()  # same fresh render the export uses
        img = self.mockup.view.render_image(size)
        if not img.save(path):
            QMessageBox.critical(self, "Save failed", f"Couldn't write:\n{path}")
            return False
        self.settings.setValue("export_folder", os.path.dirname(path))
        self.flash(f"Saved mockup → {path}", 10000)
        return True


class PageTabs(QWidget):
    """Compose | Batch switch: tab-styled toggle buttons (a QTabBar won't size
    itself properly inside a toolbar)."""
    currentChanged = Signal(int)

    def __init__(self, tabs: list[tuple[str, str]], parent: QWidget | None = None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(2)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        for i, (name, tip) in enumerate(tabs):
            b = QToolButton()
            b.setText(name)
            b.setToolTip(tip)
            b.setCheckable(True)
            b.setObjectName("pageTab")
            self.group.addButton(b, i)
            lay.addWidget(b)
        self.group.button(0).setChecked(True)
        self.group.idToggled.connect(lambda i, on: on and self.currentChanged.emit(i))

    def currentIndex(self) -> int:
        return self.group.checkedId()

    def setCurrentIndex(self, i: int) -> None:
        self.group.button(i).setChecked(True)

    def button(self, i: int) -> QToolButton:
        return self.group.button(i)
