"""Batch page: tools that work on a whole folder at once.

First tool: Normalize images for the LED player (rules in normalize.py).
Analysis runs on background threads. Files that need no decision are written
straight away; rotation and crop suggestions collect in a review grid, and
those files are written when you press Write.
"""
from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QSettings, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage, QPixmap, QTransform
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QStackedWidget, QTabWidget,
                               QVBoxLayout, QWidget)

from . import normalize as N
from .facedetect import RotationDetector

# Each worker holds one full-size photo in memory, so keep this small.
WORKERS = max(1, min(3, os.cpu_count() or 2))


def pil_to_qimage(img) -> QImage:
    rgb = img.convert("RGB")
    data = rgb.tobytes()
    return QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format_RGB888).copy()


class NormalizeRun(QObject):
    """One run over a folder. Signals arrive in the GUI thread."""
    analysed = Signal(object)  # FileResult (already written) or Suggestion (needs review)
    written = Signal(object)   # FileResult for a reviewed file

    def __init__(self, files, opts: N.Options, out_dir: Path, parent=None):
        super().__init__(parent)
        self.files = list(files)
        self.opts = opts
        self.out_dir = Path(out_dir)
        self.shared = N.shared_stems(self.files)
        self.detector = RotationDetector() if opts.detect_rotation else None
        self._cancel = threading.Event()
        self._pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="normalize")

    def start(self) -> None:
        for f in self.files:
            self._pool.submit(self._analyse_one, f)

    def write(self, decisions) -> None:
        """decisions: [(Suggestion, rotate?, crop?)]"""
        for sug, rot, crop in decisions:
            self._pool.submit(self._write_one, sug, rot, crop)

    def cancel(self) -> None:
        self._cancel.set()
        self._pool.shutdown(wait=False, cancel_futures=True)

    def close(self) -> None:
        self._pool.shutdown(wait=False)

    def _analyse_one(self, path: Path) -> None:
        if self._cancel.is_set():
            return
        try:
            prep = N.prepare(path, self.opts)
            if prep.error:
                self.analysed.emit(N.FileResult(path=path, error=prep.error))
                return
            sug = N.analyse(prep, self.opts, self.detector)
            if N.needs_review(sug):
                sug.thumb = N.thumbnail(prep.image)
                del prep  # the full-size image is reloaded when the file is written
                self.analysed.emit(sug)
            else:
                self.analysed.emit(N.finalize(prep, self.opts, self.out_dir, self.shared))
        except Exception as exc:  # never let one bad file stop the run
            self.analysed.emit(N.FileResult(path=path, error=f"{type(exc).__name__}: {exc}"))

    def _write_one(self, sug: N.Suggestion, rot: bool, crop: bool) -> None:
        if self._cancel.is_set():
            return
        try:
            prep = N.prepare(sug.path, self.opts)
            rotation = sug.rotation if rot else None
            box = (sug.crop_rotated if rotation else sug.crop) if crop else None
            res = N.finalize(prep, self.opts, self.out_dir, self.shared, rotation, box)
            if sug.rotation and not rot:
                res.actions.append("Rotation skipped")
            if sug.crop and not crop:
                res.actions.append("Crop skipped")
        except Exception as exc:
            res = N.FileResult(path=sug.path, error=f"{type(exc).__name__}: {exc}")
        self.written.emit(res)


class ReviewCard(QFrame):
    """One file waiting for a decision: before → after, with the suggestions as tick boxes."""
    changed = Signal()
    SIZE = QSize(330, 262)
    THUMB = 140

    def __init__(self, sug: N.Suggestion, parent=None):
        super().__init__(parent)
        self.setObjectName("card")
        self.sug = sug
        self.thumb = pil_to_qimage(sug.thumb) if sug.thumb is not None else QImage()
        self.setFixedSize(self.SIZE)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(4)
        name = QLabel(sug.path.name)
        name.setObjectName("panelTitle")
        name.setToolTip(str(sug.path))
        name.setMinimumWidth(1)
        lay.addWidget(name)
        pics = QHBoxLayout()
        self.before = self._thumb_label()
        self.after = self._thumb_label()
        arrow = QLabel("→")
        arrow.setObjectName("dim")
        pics.addWidget(self.before)
        pics.addWidget(arrow)
        pics.addWidget(self.after)
        lay.addLayout(pics)
        self.rotate = self.crop = None
        if sug.rotation:
            self.rotate = QCheckBox(f"Rotate {sug.rotation}° clockwise")
            faces = f"{sug.faces} face{'s' if sug.faces != 1 else ''}"
            self.rotate.setToolTip(f"{faces} look upright when turned this way")
            lay.addWidget(self.rotate)
        if sug.crop:
            w, h = sug.size
            L, T, R, B = sug.crop
            self.crop = QCheckBox(f"Crop black borders ({w}×{h} → {R - L}×{B - T})")
            lay.addWidget(self.crop)
        for box in (self.rotate, self.crop):
            if box is not None:
                box.setChecked(True)
                box.toggled.connect(self._update)
        lay.addStretch(1)
        self.before.setPixmap(self._fit(self.thumb))
        self._update()

    def _thumb_label(self) -> QLabel:
        lab = QLabel()
        lab.setObjectName("thumb")
        lab.setFixedSize(self.THUMB, self.THUMB)
        lab.setAlignment(Qt.AlignCenter)
        return lab

    def _fit(self, img: QImage) -> QPixmap:
        if img.isNull():
            return QPixmap()
        return QPixmap.fromImage(img.scaled(self.THUMB, self.THUMB, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def decisions(self) -> tuple[bool, bool]:
        return (bool(self.rotate and self.rotate.isChecked()), bool(self.crop and self.crop.isChecked()))

    def set_all(self, on: bool) -> None:
        for box in (self.rotate, self.crop):
            if box is not None:
                box.setChecked(on)

    def after_image(self) -> QImage:
        """The thumbnail with the ticked changes applied."""
        img = self.thumb
        if img.isNull():
            return img
        rot, crop = self.decisions()
        w, h = self.sug.size
        if rot:
            img = img.transformed(QTransform().rotate(self.sug.rotation))  # Qt turns clockwise
            if self.sug.rotation in (90, 270):
                w, h = h, w
        if crop:
            L, T, R, B = self.sug.crop_rotated if rot else self.sug.crop
            sx, sy = img.width() / w, img.height() / h
            rect = QRect(round(L * sx), round(T * sy), max(1, round((R - L) * sx)), max(1, round((B - T) * sy)))
            img = img.copy(rect)
        return img

    def _update(self) -> None:
        self.after.setPixmap(self._fit(self.after_image()))
        self.changed.emit()


class NormalizePanel(QWidget):
    openInBucket = Signal(str)
    busyChanged = Signal(bool)

    OPTIONS = [
        ("convert_formats", "Convert to BMP / PNG / JPEG where the player needs it"),
        ("to_srgb", "Convert colour profiles to sRGB (phone photos, Adobe RGB, CMYK)"),
        ("bake_exif", "Apply EXIF rotation to the pixels"),
        ("detect_rotation", "Suggest rotations from faces (you review)"),
        ("detect_crop", "Suggest cropping black borders (you review)"),
        ("downscale", f"Downscale to fit {N.MAX_WIDTH} × {N.MAX_HEIGHT}"),
    ]

    def __init__(self, settings: QSettings, bucket_folder=lambda: "", parent=None):
        super().__init__(parent)
        self.settings = settings
        self.bucket_folder = bucket_folder
        self.run: NormalizeRun | None = None
        self.cards: list[ReviewCard] = []
        self._custom_out: str | None = None
        self._phase = "idle"
        self._total = self._done = self._write_total = self._write_done = 0
        self._counts = {"changed": 0, "copied": 0, "errors": 0}
        self._last_out: Path | None = None

        title = QLabel("Normalize images for the LED player")
        title.setObjectName("pageTitle")
        desc = QLabel(
            f"Makes every image in a folder playable: BMP (8–32-bit), PNG (8/16/24-bit, no transparency) or RGB "
            f"JPEG, at most {N.MAX_WIDTH} × {N.MAX_HEIGHT}. Your originals are never changed. Results go to the "
            f"output folder, including copies of files that were already fine.")
        desc.setWordWrap(True)
        desc.setObjectName("dim")

        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Folder of images")
        self.folder_edit.textChanged.connect(self._folder_changed)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse)
        self.bucket_btn = QPushButton("Use bucket folder")
        self.bucket_btn.setToolTip("The folder open in the media bucket on the Compose page")
        self.bucket_btn.clicked.connect(lambda: self.set_folder(self.bucket_folder() or ""))
        self.out_label = QLabel()
        self.out_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        out_btn = QPushButton("Change…")
        out_btn.clicked.connect(self._choose_output)
        self.count_label = QLabel()
        self.count_label.setObjectName("dim")

        form = QGridLayout()
        form.setHorizontalSpacing(8)
        form.addWidget(QLabel("Folder"), 0, 0)
        form.addWidget(self.folder_edit, 0, 1)
        form.addWidget(browse, 0, 2)
        form.addWidget(self.bucket_btn, 0, 3)
        form.addWidget(QLabel("Output"), 1, 0)
        form.addWidget(self.out_label, 1, 1)
        form.addWidget(out_btn, 1, 2)
        form.addWidget(self.count_label, 2, 1)
        form.setColumnStretch(1, 1)

        self.checks: dict[str, QCheckBox] = {}
        opts = QGridLayout()
        for i, (key, text) in enumerate(self.OPTIONS):
            box = QCheckBox(text)
            box.setChecked(self.settings.value(f"batch/normalize/{key}", True, bool))
            box.toggled.connect(lambda on, k=key: self.settings.setValue(f"batch/normalize/{k}", on))
            self.checks[key] = box
            opts.addWidget(box, i % 3, i // 3)

        self.start_btn = QPushButton("Start")
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.start)
        self.stop_btn = QPushButton("Stop")
        self.stop_btn.clicked.connect(self.stop)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.status = QLabel("Pick a folder, then Start.")
        self.status.setWordWrap(True)
        run_row = QHBoxLayout()
        run_row.addWidget(self.start_btn)
        run_row.addWidget(self.stop_btn)
        run_row.addWidget(self.progress, 1)

        self.tick_btn = QPushButton("Tick all")
        self.tick_btn.clicked.connect(lambda: self._set_all(True))
        self.untick_btn = QPushButton("Untick all")
        self.untick_btn.clicked.connect(lambda: self._set_all(False))
        self.write_btn = QPushButton("Write reviewed files")
        self.write_btn.setObjectName("primary")
        self.write_btn.clicked.connect(self.write_reviewed)
        self.bucket_out_btn = QPushButton("Open output in bucket")
        self.bucket_out_btn.setToolTip("Show the results in the media bucket so you can drag them into zones")
        self.bucket_out_btn.clicked.connect(lambda: self._last_out and self.openInBucket.emit(str(self._last_out)))
        self.show_btn = QPushButton("Show in folder")
        self.show_btn.clicked.connect(lambda: self._last_out and QDesktopServices.openUrl(
            QUrl.fromLocalFile(str(self._last_out))))
        act_row = QHBoxLayout()
        act_row.addWidget(self.tick_btn)
        act_row.addWidget(self.untick_btn)
        act_row.addStretch(1)
        act_row.addWidget(self.bucket_out_btn)
        act_row.addWidget(self.show_btn)
        act_row.addWidget(self.write_btn)

        self.grid = QListWidget()
        self.grid.setViewMode(QListWidget.IconMode)
        self.grid.setResizeMode(QListWidget.Adjust)
        self.grid.setMovement(QListWidget.Static)
        self.grid.setUniformItemSizes(True)
        self.grid.setSpacing(6)
        self.grid.setSelectionMode(QAbstractItemView.NoSelection)
        self.grid.setGridSize(ReviewCard.SIZE + QSize(12, 12))
        self.empty_hint = QLabel("Rotation and crop suggestions appear here for you to check.")
        self.empty_hint.setObjectName("dim")
        self.empty_hint.setAlignment(Qt.AlignCenter)
        review = QWidget()
        rv = QVBoxLayout(review)
        rv.setContentsMargins(0, 0, 0, 0)
        rv.addWidget(self.empty_hint)
        rv.addWidget(self.grid, 1)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.tabs = QTabWidget()
        self.tabs.addTab(review, "Review")
        self.tabs.addTab(self.log, "Log")

        lay = QVBoxLayout(self)
        lay.setContentsMargins(18, 14, 18, 14)
        lay.setSpacing(10)
        lay.addWidget(title)
        lay.addWidget(desc)
        lay.addLayout(form)
        lay.addLayout(opts)
        lay.addLayout(run_row)
        lay.addWidget(self.status)
        lay.addLayout(act_row)
        lay.addWidget(self.tabs, 1)

        self.set_folder(self.settings.value("batch/normalize/folder", "", str) or self.bucket_folder() or "")
        self._set_phase("idle")

    # ------------------------------------------------------------ folder/output
    def set_folder(self, folder: str) -> None:
        if self.busy:
            return
        self.folder_edit.setText(folder)

    def folder(self) -> Path | None:
        text = self.folder_edit.text().strip().strip('"')
        return Path(text) if text else None

    def output_dir(self) -> Path | None:
        if self._custom_out:
            return Path(self._custom_out)
        f = self.folder()
        return f / N.OUTPUT_SUBFOLDER if f else None

    def _folder_changed(self, _text: str) -> None:
        self._custom_out = None  # output follows the folder (typed, pasted or browsed)
        out = self.output_dir()
        self.out_label.setText(str(out) if out else "—")
        f = self.folder()
        if f and f.is_dir():
            n = len(N.gather(f))
            self.count_label.setText(f"{n} image{'s' if n != 1 else ''} in this folder")
            self.settings.setValue("batch/normalize/folder", str(f))
        else:
            self.count_label.setText("Folder not found" if f else "")
        self.bucket_btn.setEnabled(bool(self.bucket_folder()))

    def _browse(self) -> None:
        start = self.folder_edit.text() or self.bucket_folder() or ""
        path = QFileDialog.getExistingDirectory(self, "Folder of images to normalize", start)
        if path:
            self.set_folder(os.path.normpath(path))

    def _choose_output(self) -> None:
        start = str(self.output_dir() or "")
        path = QFileDialog.getExistingDirectory(self, "Output folder", start)
        if path:
            self._custom_out = os.path.normpath(path)
            self.out_label.setText(self._custom_out)

    def options(self) -> N.Options:
        return N.Options(**{k: box.isChecked() for k, box in self.checks.items()})

    # ------------------------------------------------------------------ state
    @property
    def busy(self) -> bool:
        return self._phase in ("analysing", "writing")

    @property
    def pending(self) -> int:
        return len(self.cards) if self._phase == "review" else 0

    def _set_phase(self, phase: str) -> None:
        self._phase = phase
        busy = self.busy
        self.start_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy)
        for w in (*self.checks.values(), self.folder_edit, self.bucket_btn):
            w.setEnabled(not busy)
        reviewing = phase == "review"
        self.write_btn.setEnabled(reviewing and bool(self.cards))
        self.write_btn.setText(f"Write {len(self.cards)} reviewed file{'s' if len(self.cards) != 1 else ''}"
                               if self.cards else "Write reviewed files")
        for b in (self.tick_btn, self.untick_btn):
            b.setEnabled(bool(self.cards) and phase in ("analysing", "review"))
        for card in self.cards:
            card.setEnabled(phase in ("analysing", "review"))
        done = self._last_out is not None and phase in ("done", "idle", "review") and self._last_out.is_dir()
        self.bucket_out_btn.setEnabled(done)
        self.show_btn.setEnabled(done)
        self.empty_hint.setVisible(not self.cards)
        self.busyChanged.emit(busy)

    def _set_all(self, on: bool) -> None:
        for card in self.cards:
            card.set_all(on)

    # -------------------------------------------------------------------- run
    def start(self) -> None:
        if self.busy:
            return
        folder = self.folder()
        if not folder or not folder.is_dir():
            QMessageBox.information(self, "Normalize images", "Pick a folder of images first.")
            return
        files = N.gather(folder)
        if not files:
            QMessageBox.information(self, "Normalize images", f"No images found in\n{folder}")
            return
        out = self.output_dir()
        if out.resolve() == folder.resolve():
            QMessageBox.warning(self, "Normalize images",
                                "The output folder can't be the same as the source folder: "
                                "results would overwrite your originals.")
            return
        opts = self.options()
        if not any(vars(opts)[k] for k, _ in self.OPTIONS):
            QMessageBox.information(self, "Normalize images", "Tick at least one process, then Start.")
            return
        if self.pending and QMessageBox.question(
                self, "Normalize images",
                f"{self.pending} reviewed file{'s are' if self.pending != 1 else ' is'} waiting to be written. "
                "Start again and discard those reviews?") != QMessageBox.Yes:
            return
        self._clear()
        self._last_out = out
        self.run = NormalizeRun(files, opts, out, self)
        if self.run.detector is not None and not self.run.detector.load():
            self._log(f"Face check unavailable, so no rotation suggestions: {self.run.detector.error}")
        self.run.analysed.connect(self._on_analysed)
        self.run.written.connect(self._on_written)
        self._total, self._done = len(files), 0
        self.progress.setRange(0, self._total)
        self.progress.setValue(0)
        self._log(f"Normalizing {self._total} file{'s' if self._total != 1 else ''} from {folder}\n  → {out}")
        self._set_phase("analysing")
        self._status()
        self.run.start()

    def stop(self) -> None:
        if not self.run:
            return
        self.run.cancel()
        self.run = None
        if self._phase == "analysing":
            self._log(f"Stopped after {self._done} of {self._total} files. Reviews discarded.")
            self._clear_cards()
        else:
            self._log(f"Stopped: {self._write_total - self._write_done} reviewed files not written.")
        self.status.setText("Stopped. Files already written are in the output folder.")
        self._set_phase("idle")

    def write_reviewed(self) -> None:
        if self._phase != "review" or not self.run or not self.cards:
            return
        decisions = [(c.sug, *c.decisions()) for c in self.cards]
        self._write_total, self._write_done = len(decisions), 0
        self.progress.setRange(0, self._write_total)
        self.progress.setValue(0)
        self._set_phase("writing")
        self._status()
        self.run.write(decisions)

    def shutdown(self) -> None:
        if self.run:
            self.run.cancel()
            self.run = None

    # ---------------------------------------------------------------- results
    def _on_analysed(self, obj) -> None:
        if self.sender() is not self.run:
            return  # a stopped run finishing its last file
        self._done += 1
        if isinstance(obj, N.Suggestion):
            self._add_card(obj)
        else:
            self._record(obj)
        self.progress.setValue(self._done)
        if self._done >= self._total:
            if self.cards:
                self._set_phase("review")
                self._log(f"Analysis done: {len(self.cards)} to review.")
                self.tabs.setCurrentIndex(0)
            else:
                self._finish()
        self._status()

    def _on_written(self, res) -> None:
        if self.sender() is not self.run:
            return
        self._write_done += 1
        self._record(res)
        self.progress.setValue(self._write_done)
        if self._write_done >= self._write_total:
            self._clear_cards()
            self._finish()
        self._status()

    def _finish(self) -> None:
        if self.run:
            self.run.close()
            self.run = None
        c = self._counts
        self._log(f"Done: {c['changed']} converted, {c['copied']} copied unchanged, {c['errors']} "
                  f"error{'s' if c['errors'] != 1 else ''}.")
        self._set_phase("done")

    def _record(self, res: N.FileResult) -> None:
        name = res.path.name
        if res.error:
            self._counts["errors"] += 1
            self._log(f"✗ {name}: {res.error}")
        elif not res.changed:
            self._counts["copied"] += 1
            skipped = [a.lower() for a in res.actions if a.endswith("skipped")]
            self._log(f"= {name}: copied unchanged" + (f" ({', '.join(skipped)})" if skipped else ""))
        else:
            self._counts["changed"] += 1
            self._log(f"✓ {name} → {res.out.name}: {'; '.join(res.actions)}")

    def _add_card(self, sug: N.Suggestion) -> None:
        card = ReviewCard(sug)
        names = [c.sug.path.name.lower() for c in self.cards]
        row = sum(1 for n in names if n < sug.path.name.lower())  # keep the grid in name order
        self.cards.insert(row, card)
        item = QListWidgetItem()
        item.setSizeHint(ReviewCard.SIZE)
        item.setFlags(Qt.ItemIsEnabled)
        self.grid.insertItem(row, item)
        self.grid.setItemWidget(item, card)
        self.empty_hint.hide()
        for b in (self.tick_btn, self.untick_btn):
            b.setEnabled(True)

    def _clear_cards(self) -> None:
        self.cards.clear()
        self.grid.clear()
        self.empty_hint.show()

    def _clear(self) -> None:
        self._clear_cards()
        self.log.clear()
        self._counts = {"changed": 0, "copied": 0, "errors": 0}
        self._write_total = self._write_done = 0

    def _status(self) -> None:
        c = self._counts
        done = f"{c['changed'] + c['copied']} written" + (
            f", {c['errors']} error{'s' if c['errors'] != 1 else ''}" if c["errors"] else "")
        if self._phase == "analysing":
            text = f"Analysing {self._done} of {self._total}…  {done}"
            if self.cards:
                text += f", {len(self.cards)} to review (you can start ticking now)"
        elif self._phase == "review":
            text = (f"{done}. {len(self.cards)} need your OK: untick anything you don't want, "
                    f"then Write.")
        elif self._phase == "writing":
            text = f"Writing reviewed files: {self._write_done} of {self._write_total}…"
        elif self._phase == "done":
            text = f"Done: {done}. Output: {self._last_out}"
        else:
            text = self.status.text()
        self.status.setText(text)
        if self._phase == "review":
            self._set_phase("review")  # refresh the Write button's count

    def _log(self, line: str) -> None:
        self.log.appendPlainText(line)


class BatchPage(QWidget):
    """Tool list on the left, the chosen tool on the right."""
    openInBucket = Signal(str)

    def __init__(self, settings: QSettings, bucket_folder=lambda: "", parent=None):
        super().__init__(parent)
        self.tools = QListWidget()
        self.tools.setFixedWidth(230)
        self.tools.setIconSize(QSize(0, 0))
        self.normalize = NormalizePanel(settings, bucket_folder)
        self.normalize.openInBucket.connect(self.openInBucket)
        self.stack = QStackedWidget()
        for title, tip, panel in [
            ("Normalize images", "Make a folder of images playable on the LED player", self.normalize),
        ]:
            item = QListWidgetItem(title)
            item.setToolTip(tip)
            item.setSizeHint(QSize(200, 36))
            self.tools.addItem(item)
            self.stack.addWidget(panel)
        self.tools.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.tools.setCurrentRow(0)
        side = QVBoxLayout()
        head = QLabel("Batch tools")
        head.setObjectName("panelTitle")
        side.addWidget(head)
        side.addWidget(self.tools, 1)
        side.setContentsMargins(12, 14, 0, 12)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addLayout(side)
        lay.addWidget(self.stack, 1)

    def open_folder(self, folder: str) -> None:
        self.tools.setCurrentRow(0)
        self.normalize.set_folder(folder)

    def on_show(self) -> None:
        """Page shown: start from the bucket's folder if no folder is set yet."""
        n = self.normalize
        if not n.folder() and n.bucket_folder():
            n.set_folder(n.bucket_folder())
        n.bucket_btn.setEnabled(bool(n.bucket_folder()) and not n.busy)

    def shutdown(self) -> None:
        self.normalize.shutdown()
