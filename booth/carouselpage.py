"""Batch tool: photo carousel (rules in carousel.py)."""
from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QObject, QSettings, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QPixmap
from PySide6.QtWidgets import (QComboBox, QDoubleSpinBox, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QProgressBar, QPushButton, QSizePolicy, QTabWidget, QVBoxLayout,
                               QWidget)

from . import carousel as C
from . import normalize as N
from .layout import BoothLayout

ALL_LAYOUTS = "__all__"


def to_qimage(rgb) -> QImage:
    h, w = rgb.shape[:2]
    return QImage(rgb.data, w, h, w * 3, QImage.Format_RGB888).copy()


class CarouselRun(QObject):
    """Makes the carousel for one or more layouts on a background thread."""
    progress = Signal(float, str)   # 0..1 over the whole run, what's happening
    preview = Signal(QImage)
    finished = Signal(object)       # list of (layout, Result or error text)

    def __init__(self, files, layouts: list[BoothLayout], opts: C.Options, out_dir: Path, parent=None):
        super().__init__(parent)
        self.files, self.layouts, self.opts, self.out_dir = list(files), layouts, opts, Path(out_dir)
        self._cancel = threading.Event()
        self._thread = threading.Thread(target=self._work, name="carousel", daemon=False)

    def start(self) -> None:
        self._thread.start()

    def cancel(self) -> None:
        self._cancel.set()

    def wait(self, timeout: float | None = None) -> None:
        if self._thread.is_alive():
            self._thread.join(timeout)

    def alive(self) -> bool:
        return self._thread.is_alive()

    def _work(self) -> None:
        results = []
        n = len(self.layouts)
        for i, lay in enumerate(self.layouts):
            if self._cancel.is_set():
                break

            def progress(f, text, i=i, lay=lay):
                where = f"{lay.name}: " if n > 1 else ""
                self.progress.emit((i + f) / n, where + text)
            try:
                res = C.make(self.files, lay, self.opts, self.out_dir, progress=progress,
                             preview=lambda rgb: self.preview.emit(to_qimage(rgb)), cancel=self._cancel.is_set)
            except Exception as exc:
                results.append((lay, str(exc) if isinstance(exc, C.CarouselError) else
                                f"{type(exc).__name__}: {exc}"))
                continue
            results.append((lay, res))
            if res.stopped:
                break
        self.finished.emit(results)


class PreviewLabel(QLabel):
    """Shows the latest picture scaled to fit, keeping its shape."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setMinimumSize(200, 120)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet("background: #1b1e24; border-radius: 6px;")
        self._img = QImage()

    def set_image(self, img: QImage) -> None:
        self._img = img
        self._rescale()

    def image(self) -> QImage:
        return self._img

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        self._rescale()

    def _rescale(self) -> None:
        if self._img.isNull():
            self.setPixmap(QPixmap())
            return
        pm = QPixmap.fromImage(self._img)
        self.setPixmap(pm.scaled(self.contentsRect().size() * 0.96, Qt.KeepAspectRatio, Qt.SmoothTransformation))


class CarouselPanel(QWidget):
    openInBucket = Signal(str)
    busyChanged = Signal(bool)

    KEY = "carousel"
    TITLE = "Photo carousel"
    NOUN = ("photo", "photos")

    def __init__(self, settings: QSettings, layouts: list[BoothLayout], bucket_folder=lambda: "", parent=None):
        super().__init__(parent)
        from .batchpage import FolderForm
        self.settings, self.layouts, self.bucket_folder = settings, list(layouts), bucket_folder
        self.run: CarouselRun | None = None
        self._stopped: list[CarouselRun] = []   # still tidying up after Stop
        self._last_out: Path | None = None
        self._open_target: Path | None = None

        title = QLabel(self.TITLE)
        title.setObjectName("pageTitle")
        desc = QLabel("Moves a folder of photos round the column (or any layout) for the player: a looping video "
                      "where each photo slides or fades from side to side, or numbered images for the player's "
                      "slideshow. Photos are stretched to fill each side. Your photos are never changed.")
        desc.setWordWrap(True)
        desc.setObjectName("dim")
        self.form = FolderForm(settings, self.KEY, self.NOUN, N.gather, C.OUTPUT_SUBFOLDER, bucket_folder,
                               "Folder of photos for the carousel")
        self.folder_edit, self.bucket_btn = self.form.folder_edit, self.form.bucket_btn
        self.count_label, self.out_label = self.form.count_label, self.form.out_label
        self.form.changed.connect(self._update_summary)

        key = f"batch/{self.KEY}/"
        self.layout_box = QComboBox()
        for lay in self.layouts:
            self.layout_box.addItem(lay.label, lay.name)
        self.layout_box.addItem("All layouts (one of each)", ALL_LAYOUTS)
        saved = settings.value(key + "layout", "", str)
        default = next((l.name for l in self.layouts if l.closed and len(l.zones) == 4), self.layouts[0].name)
        i = self.layout_box.findData(saved or default)
        self.layout_box.setCurrentIndex(i if i >= 0 else self.layout_box.findData(default))

        self.mode_box = self._combo(C.MODES, key + "mode", "video")
        self.order_box = self._combo(C.ORDERS, key + "order", "shuffle")
        self.direction_box = QComboBox()
        self.path_box = self._combo(C.PATHS, key + "path", "rows_bottom")
        self.path_box.setToolTip("How photos travel on layouts with top and bottom rows (the corner halves)")
        self.transition_box = self._combo(C.TRANSITIONS, key + "transition", "slide")
        self.hold_spin = self._spin(key + "hold", 3.0, 0.5, 60.0, 0.5)
        self.trans_spin = self._spin(key + "transition_time", 0.7, 0.1, 10.0, 0.1)
        self.fps_box = QComboBox()
        for fps in (30, 60):
            self.fps_box.addItem(f"{fps} fps", fps)
        self.fps_box.setCurrentIndex(max(0, self.fps_box.findData(settings.value(key + "fps", 30, int))))

        self.layout_box.currentIndexChanged.connect(self._layout_changed)
        self.path_box.currentIndexChanged.connect(self._path_changed)
        self.direction_box.currentIndexChanged.connect(
            lambda _i: self.settings.setValue(key + "reverse", bool(self.direction_box.currentData())))
        self.fps_box.currentIndexChanged.connect(
            lambda _i: self.settings.setValue(key + "fps", self.fps_box.currentData()))
        for w in (self.mode_box, self.order_box, self.direction_box, self.transition_box, self.fps_box):
            w.currentIndexChanged.connect(self._update_summary)
        for w in (self.hold_spin, self.trans_spin):
            w.valueChanged.connect(self._update_summary)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        rows = [("Layout", self.layout_box, "Make", self.mode_box),
                ("Order", self.order_box, "Direction", self.direction_box),
                ("Path", self.path_box, None, None),
                ("Transition", self.transition_box, "Frame rate", self.fps_box),
                ("Still for", self.hold_spin, "Transition time", self.trans_spin)]
        self._video_labels = []
        for r, (a, wa, b, wb) in enumerate(rows):
            la = QLabel(a)
            grid.addWidget(la, r, 0)
            grid.addWidget(wa, r, 1)
            if b:
                lb = QLabel(b)
                grid.addWidget(lb, r, 2)
                grid.addWidget(wb, r, 3)
            if r == 2:
                self.path_label = la
            if r >= 3:
                self._video_labels += [la, lb]
        for col in (1, 3):
            grid.setColumnMinimumWidth(col, 300)
        grid.setColumnStretch(4, 1)
        self.summary = QLabel()
        self.summary.setWordWrap(True)

        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setRange(0, 1000)
        self.status = QLabel("Pick a folder of photos, then Start.")
        self.status.setWordWrap(True)
        run_row = QHBoxLayout()
        run_row.addWidget(self.start_btn)
        run_row.addWidget(self.stop_btn)
        run_row.addWidget(self.progress, 1)

        self.bucket_out_btn = QPushButton("Open output in bucket")
        self.bucket_out_btn.setToolTip("Show the result in the media bucket, e.g. to drop the video on the "
                                       "Compose page and see it on the 3D preview")
        self.bucket_out_btn.clicked.connect(lambda: self._open_target and self.openInBucket.emit(
            str(self._open_target)))
        self.show_btn = QPushButton("Show in folder")
        self.show_btn.clicked.connect(lambda: self._open_target and QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self._open_target))))
        act_row = QHBoxLayout()
        act_row.addStretch(1)
        act_row.addWidget(self.bucket_out_btn)
        act_row.addWidget(self.show_btn)

        self.preview = PreviewLabel()
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.tabs = QTabWidget()
        self.tabs.addTab(self.preview, "Preview")
        self.tabs.addTab(self.log, "Log")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(title)
        lay.addWidget(desc)
        lay.addWidget(self.form)
        lay.addLayout(grid)
        lay.addWidget(self.summary)
        lay.addLayout(run_row)
        lay.addWidget(self.status)
        lay.addLayout(act_row)
        lay.addWidget(self.tabs, 1)

        self.mode_box.currentIndexChanged.connect(self._mode_changed)
        self._fill_directions(settings.value(key + "reverse", False, bool))
        self._path_changed()
        self.form.folder_edit.setText(settings.value(key + "folder", "", str) or bucket_folder() or "")
        self._mode_changed()
        self._set_busy(False)

    # ------------------------------------------------------------- widgets
    def _combo(self, items: dict, key: str, default: str) -> QComboBox:
        box = QComboBox()
        for k, text in items.items():
            box.addItem(text, k)
        box.setCurrentIndex(max(0, box.findData(self.settings.value(key, default, str))))
        box.currentIndexChanged.connect(lambda _i: self.settings.setValue(key, box.currentData()))
        return box

    def _spin(self, key: str, default: float, lo: float, hi: float, step: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(lo, hi)
        spin.setSingleStep(step)
        spin.setDecimals(1)
        spin.setSuffix(" s")
        spin.setValue(self.settings.value(key, default, float))
        spin.valueChanged.connect(lambda v: self.settings.setValue(key, v))
        return spin

    def _fill_directions(self, reverse: bool) -> None:
        lays = self.selected_layouts()
        self.direction_box.blockSignals(True)
        self.direction_box.clear()
        if len(lays) == 1:
            forward, backward = C.direction_labels(lays[0], self.path_box.currentData())
            self.direction_box.addItem(forward, False)
            self.direction_box.addItem(backward, True)
        else:
            self.direction_box.addItem("Forward (side 1 first)", False)
            self.direction_box.addItem("Reverse", True)
        self.direction_box.setCurrentIndex(1 if reverse else 0)
        self.direction_box.blockSignals(False)

    def _layout_changed(self, _i: int) -> None:
        self.settings.setValue(f"batch/{self.KEY}/layout", self.layout_box.currentData())
        self._path_changed()

    def _path_changed(self, *_a) -> None:
        """The path only matters for layouts with rows (the corner halves)."""
        rows = any(C.has_rows(l) for l in self.selected_layouts())
        self.path_box.setVisible(rows)
        self.path_label.setVisible(rows)
        self._fill_directions(bool(self.direction_box.currentData()))
        self._update_summary()

    def _mode_changed(self, *_a) -> None:
        video = self.mode_box.currentData() == "video"
        for w in (self.transition_box, self.fps_box, self.hold_spin, self.trans_spin, *self._video_labels):
            w.setVisible(video)
        self._update_summary()

    # --------------------------------------------------------------- state
    def selected_layouts(self) -> list[BoothLayout]:
        name = self.layout_box.currentData()
        if name == ALL_LAYOUTS:
            return list(self.layouts)
        return [l for l in self.layouts if l.name == name][:1] or self.layouts[:1]

    def options(self) -> C.Options:
        return C.Options(mode=self.mode_box.currentData(), order=self.order_box.currentData(),
                         reverse=bool(self.direction_box.currentData()), path=self.path_box.currentData(),
                         transition=self.transition_box.currentData(), hold=self.hold_spin.value(),
                         transition_time=self.trans_spin.value(), fps=int(self.fps_box.currentData()))

    def folder(self) -> Path | None:
        return self.form.folder()

    def set_folder(self, folder: str) -> None:
        if not self.busy:
            self.form.folder_edit.setText(folder)

    def output_dir(self) -> Path | None:
        return self.form.output_dir()

    @property
    def busy(self) -> bool:
        return self.run is not None

    def _update_summary(self, *_a) -> None:
        photos = len(self.form.files())
        if not photos:
            self.summary.setText("")
            return
        opts = self.options()
        self.summary.setText("\n".join(C.describe(photos, lay, opts) if len(self.selected_layouts()) == 1
                                       else f"{lay.name}: {C.describe(photos, lay, opts)}"
                                       for lay in self.selected_layouts()))

    def _set_busy(self, busy: bool) -> None:
        self.start_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy)
        for w in (self.layout_box, self.mode_box, self.order_box, self.direction_box, self.path_box,
                  self.transition_box,
                  self.hold_spin, self.trans_spin, self.fps_box):
            w.setEnabled(not busy)
        self.form.set_editable(not busy)
        done = not busy and self._open_target is not None and self._open_target.exists()
        self.bucket_out_btn.setEnabled(done)
        self.show_btn.setEnabled(done)
        self.busyChanged.emit(busy)

    # ----------------------------------------------------------------- run
    def start(self) -> None:
        if self.busy:
            return
        folder = self.folder()
        if not folder or not folder.is_dir():
            QMessageBox.information(self, self.TITLE, "Pick a folder of photos first.")
            return
        files = self.form.files()
        lays = self.selected_layouts()
        opts = self.options()
        short = [l for l in lays if len(files) < C.needs(l, opts)]
        if not files or short:
            QMessageBox.information(self, self.TITLE, C.describe(len(files), short[0] if short else lays[0], opts)
                                    if files else f"No photos found in\n{folder}")
            return
        out = self.output_dir()
        self.log.clear()
        self.preview.set_image(QImage())
        self._last_out, self._open_target = out, None
        self._log(f"Carousel from {len(files)} photos in {folder}\n  → {out}")
        self.run = CarouselRun(files, lays, opts, out, self)
        self.run.progress.connect(self._on_progress)
        self.run.preview.connect(self._on_preview)
        self.run.finished.connect(self._on_finished)
        self.progress.setValue(0)
        self.status.setText("Reading photos…")
        self._set_busy(True)
        self.run.start()

    def stop(self) -> None:
        if not self.run:
            return
        self.run.cancel()
        self._stopped = [r for r in self._stopped if r.alive()] + [self.run]
        self.run = None
        self._log("Stopped. The file being made was discarded; earlier results are untouched.")
        self.status.setText("Stopped.")
        self._set_busy(False)

    def shutdown(self) -> None:
        """Stop and let the background work tidy up (it stops within a frame or a photo)."""
        if self.run:
            self.run.cancel()
            self._stopped.append(self.run)
            self.run = None
        for run in self._stopped:
            run.wait(10)
        self._stopped.clear()

    def _on_progress(self, fraction: float, text: str) -> None:
        if self.sender() is not self.run:
            return
        self.progress.setValue(int(fraction * 1000))
        self.status.setText(text + "…")

    def _on_preview(self, img: QImage) -> None:
        if self.sender() is not self.run:
            return
        self.preview.set_image(img)

    def _on_finished(self, results) -> None:
        if self.sender() is not self.run:
            return
        self.run = None
        made, failed = [], 0
        for lay, res in results:
            if isinstance(res, str):
                failed += 1
                self._log(f"✗ {lay.name}: {res}")
                continue
            for line in res.notes:
                self._log(f"  {line}")
            for line in res.errors:
                self._log(f"✗ {line}")
            made += res.outputs
            if res.outputs:
                self._log(f"✓ {lay.name}: {len(res.outputs)} file{'s' if len(res.outputs) != 1 else ''} written")
        if made:  # the video's folder, the folder of images, or the output folder for several layouts
            self._open_target = made[0].parent if len(results) == 1 else self._last_out
            text = f"Done: {len(made)} file{'s' if len(made) != 1 else ''} in {self._open_target}"
            if failed:
                text += f". {failed} layout{'s' if failed != 1 else ''} failed: see Log."
        else:
            text = "Failed: see Log."
            self.tabs.setCurrentIndex(1)
        self.progress.setValue(1000 if made else 0)
        self.status.setText(text)
        self._set_busy(False)

    def _log(self, line: str) -> None:
        self.log.appendPlainText(line)
