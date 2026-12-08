"""Batch page: tools that work on a whole folder at once.

* Normalize images for the LED player (rules in normalize.py)
* Normalize videos for the XT1145 (rules in videonorm.py)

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
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit,
                               QProgressBar, QPushButton, QStackedWidget, QTabWidget,
                               QVBoxLayout, QWidget)

from . import normalize as N
from . import videonorm as V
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


class Queued:
    """Analysis done; the run is writing this file in the background."""

    def __init__(self, path: Path):
        self.path = path


class VideoRun(QObject):
    """Normalize videos. Clips are analysed two at a time (quick) and written
    one at a time (the encoder already uses every core)."""
    analysed = Signal(object)        # Suggestion (crop to review) or Queued
    written = Signal(object)         # FileResult
    progress = Signal(str, float)    # clip name, 0..1

    def __init__(self, files, opts: V.Options, out_dir: Path, parent=None):
        super().__init__(parent)
        self.files = list(files)
        self.opts = opts
        self.out_dir = Path(out_dir)
        self.shared = N.shared_stems(self.files)
        self._plans: dict[Path, V.Plan] = {}
        self._cancel = threading.Event()
        self._analyse_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="video-analyse")
        self._write_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="video-write")

    def start(self) -> None:
        for f in self.files:
            self._analyse_pool.submit(self._analyse_one, f)

    def write(self, decisions) -> None:
        for sug, _rot, crop in decisions:
            self._write_pool.submit(self._write_one, self._plans[sug.path], crop)

    def cancel(self) -> None:
        self._cancel.set()
        self._analyse_pool.shutdown(wait=False, cancel_futures=True)
        self._write_pool.shutdown(wait=False, cancel_futures=True)

    def close(self) -> None:
        self._analyse_pool.shutdown(wait=False)
        self._write_pool.shutdown(wait=False)

    def _analyse_one(self, path: Path) -> None:
        if self._cancel.is_set():
            return
        try:
            plan = V.analyse(path, self.opts)
        except Exception as exc:
            plan = V.Plan(probe=V.Probe(path=Path(path), error=f"{type(exc).__name__}: {exc}"))
        self._plans[Path(path)] = plan
        if self._cancel.is_set():
            return
        if plan.crop is not None and not plan.probe.error:
            self.analysed.emit(plan.suggestion())
            return
        self.analysed.emit(Queued(Path(path)))  # before the write, so the page counts it first
        try:
            self._write_pool.submit(self._write_one, plan, True)
        except RuntimeError:
            pass  # stopped meanwhile; the page already ignores this run

    def _write_one(self, plan: V.Plan, crop_ok: bool) -> None:
        if self._cancel.is_set():
            return
        name = plan.probe.path.name
        res = V.process(plan, self.opts, self.out_dir, self.shared, crop_ok,
                        progress=lambda f: self.progress.emit(name, f), cancel=self._cancel.is_set)
        if not self._cancel.is_set():
            self.written.emit(res)


class ReviewCard(QFrame):
    """One file waiting for a decision: before → after, with the suggestions as tick boxes."""
    changed = Signal()
    SIZE = QSize(330, 262)
    THUMB = 140

    def __init__(self, sug: N.Suggestion, crop_word: str = "borders", parent=None):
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
            self.crop = QCheckBox(f"Crop black {crop_word} ({w}×{h} → {R - L}×{B - T})")
            lay.addWidget(self.crop)
        if sug.notes:
            also = QLabel("Also: " + "; ".join(sug.notes))
            also.setObjectName("dim")
            also.setWordWrap(True)
            also.setToolTip(also.text())
            also.setMaximumHeight(also.fontMetrics().lineSpacing() * 2 + 2)
            lay.addWidget(also)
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


class FolderForm(QWidget):
    """Folder and output rows shared by the batch tools. The output follows the
    folder (``<folder>/<subfolder>``) unless you choose another one."""
    changed = Signal()

    def __init__(self, settings: QSettings, key: str, noun: tuple[str, str], gather, subfolder: str,
                 bucket_folder=lambda: "", browse_title: str = "", parent=None):
        super().__init__(parent)
        self.settings, self.key, self.noun = settings, key, noun
        self.gather, self.subfolder, self.bucket_folder = gather, subfolder, bucket_folder
        self.browse_title = browse_title or f"Folder of {noun[1]}"
        self.custom_out: str | None = None

        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText(f"Folder of {noun[1]}")
        self.folder_edit.textChanged.connect(self._folder_changed)
        self.browse_btn = QPushButton("Browse…")
        self.browse_btn.clicked.connect(self._browse)
        self.bucket_btn = QPushButton("Use bucket folder")
        self.bucket_btn.setToolTip("The folder open in the media bucket on the Compose page")
        self.bucket_btn.clicked.connect(lambda: self.folder_edit.setText(self.bucket_folder() or ""))
        self.out_label = QLabel()
        self.out_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self.out_btn = QPushButton("Change…")
        self.out_btn.clicked.connect(self._choose_output)
        self.count_label = QLabel()
        self.count_label.setObjectName("dim")

        form = QGridLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(8)
        form.addWidget(QLabel("Folder"), 0, 0)
        form.addWidget(self.folder_edit, 0, 1)
        form.addWidget(self.browse_btn, 0, 2)
        form.addWidget(self.bucket_btn, 0, 3)
        form.addWidget(QLabel("Output"), 1, 0)
        form.addWidget(self.out_label, 1, 1)
        form.addWidget(self.out_btn, 1, 2)
        form.addWidget(self.count_label, 2, 1)
        form.setColumnStretch(1, 1)

    def folder(self) -> Path | None:
        text = self.folder_edit.text().strip().strip('"')
        return Path(text) if text else None

    def output_dir(self) -> Path | None:
        if self.custom_out:
            return Path(self.custom_out)
        f = self.folder()
        return f / self.subfolder if f else None

    def files(self) -> list[Path]:
        f = self.folder()
        return self.gather(f) if f and f.is_dir() else []

    def set_editable(self, on: bool) -> None:
        for w in (self.folder_edit, self.browse_btn, self.bucket_btn, self.out_btn):
            w.setEnabled(on)
        if on:
            self.bucket_btn.setEnabled(bool(self.bucket_folder()))

    def _folder_changed(self, _text: str) -> None:
        self.custom_out = None  # output follows the folder (typed, pasted or browsed)
        out = self.output_dir()
        self.out_label.setText(str(out) if out else "—")
        f = self.folder()
        if f and f.is_dir():
            n = len(self.gather(f))
            self.count_label.setText(f"{n} {self.noun[0] if n == 1 else self.noun[1]} in this folder")
            self.settings.setValue(f"batch/{self.key}/folder", str(f))
        else:
            self.count_label.setText("Folder not found" if f else "")
        self.bucket_btn.setEnabled(bool(self.bucket_folder()))
        self.changed.emit()

    def _browse(self) -> None:
        start = self.folder_edit.text() or self.bucket_folder() or ""
        path = QFileDialog.getExistingDirectory(self, self.browse_title, start)
        if path:
            self.folder_edit.setText(os.path.normpath(path))

    def _choose_output(self) -> None:
        start = str(self.output_dir() or "")
        path = QFileDialog.getExistingDirectory(self, "Output folder", start)
        if path:
            self.custom_out = os.path.normpath(path)
            self.out_label.setText(self.custom_out)
            self.changed.emit()


class FolderToolPanel(QWidget):
    """A batch tool that works on one folder: pick folder and output, tick
    options, Start, review suggestions, Write. Subclasses supply the rules."""
    openInBucket = Signal(str)
    busyChanged = Signal(bool)

    KEY = ""                         # settings group: batch/<KEY>/...
    TITLE = ""
    DESCRIPTION = ""
    NOUN = ("file", "files")
    OPTIONS: list[tuple[str, str]] = []
    HINT = "Suggestions appear here for you to check."
    CROP_WORD = "borders"

    def __init__(self, settings: QSettings, bucket_folder=lambda: "", parent=None):
        super().__init__(parent)
        self.settings = settings
        self.bucket_folder = bucket_folder
        self.run = None
        self.cards: list[ReviewCard] = []
        self._phase = "idle"
        self._total = self._done = self._queued = self._finished = 0
        self._current: tuple[str, float] | None = None   # file being written and how far along
        self._counts = {"changed": 0, "copied": 0, "errors": 0}
        self._last_out: Path | None = None

        title = QLabel(self.TITLE)
        title.setObjectName("pageTitle")
        desc = QLabel(self.DESCRIPTION)
        desc.setWordWrap(True)
        desc.setObjectName("dim")

        self.form = FolderForm(settings, self.KEY, self.NOUN, self.gather, N.OUTPUT_SUBFOLDER, bucket_folder,
                               f"Folder of {self.NOUN[1]} to normalize")
        self.folder_edit, self.bucket_btn = self.form.folder_edit, self.form.bucket_btn
        self.out_label, self.count_label = self.form.out_label, self.form.count_label

        self.checks: dict[str, QCheckBox] = {}
        opts = QGridLayout()
        rows = max(1, -(-len(self.OPTIONS) // 2))
        for i, (key, text) in enumerate(self.OPTIONS):
            box = QCheckBox(text)
            box.setChecked(self.settings.value(f"batch/{self.KEY}/{key}", True, bool))
            box.toggled.connect(lambda on, k=key: self.settings.setValue(f"batch/{self.KEY}/{k}", on))
            self.checks[key] = box
            opts.addWidget(box, i % rows, i // rows)
        self._extra_options(opts, rows)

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
        self.empty_hint = QLabel(self.HINT)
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
        lay.addWidget(self.form)
        lay.addLayout(opts)
        lay.addLayout(run_row)
        lay.addWidget(self.status)
        lay.addLayout(act_row)
        lay.addWidget(self.tabs, 1)

        self.set_folder(self.settings.value(f"batch/{self.KEY}/folder", "", str) or self.bucket_folder() or "")
        self._set_phase("idle")

    # ---------------------------------------------------------------- the rules
    def gather(self, folder: Path) -> list[Path]:
        raise NotImplementedError

    def make_run(self, files, opts, out: Path):
        raise NotImplementedError

    def options(self):
        raise NotImplementedError

    def _extra_options(self, grid: QGridLayout, rows: int) -> None:
        """Room for settings that aren't tick boxes."""

    # ------------------------------------------------------------ folder/output
    def set_folder(self, folder: str) -> None:
        if self.busy:
            return
        self.folder_edit.setText(folder)

    def folder(self) -> Path | None:
        return self.form.folder()

    def output_dir(self) -> Path | None:
        return self.form.output_dir()

    @property
    def _custom_out(self) -> str | None:
        return self.form.custom_out

    @_custom_out.setter
    def _custom_out(self, value: str | None) -> None:
        self.form.custom_out = value

    # ------------------------------------------------------------------ state
    @property
    def busy(self) -> bool:
        return self._phase in ("analysing", "writing") or self._queued > 0

    @property
    def pending(self) -> int:
        return len(self.cards) if self._phase == "review" else 0

    def _set_phase(self, phase: str) -> None:
        self._phase = phase
        busy = self.busy
        self.start_btn.setEnabled(not busy)
        self.stop_btn.setEnabled(busy)
        for w in (*self.checks.values(), *self._extra_widgets()):
            w.setEnabled(not busy)
        self.form.set_editable(not busy)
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

    def _extra_widgets(self) -> list:
        return []

    def _set_all(self, on: bool) -> None:
        for card in self.cards:
            card.set_all(on)

    # -------------------------------------------------------------------- run
    def start(self) -> None:
        if self.busy:
            return
        folder = self.folder()
        title = self.TITLE.split(" for ")[0]
        if not folder or not folder.is_dir():
            QMessageBox.information(self, title, f"Pick a folder of {self.NOUN[1]} first.")
            return
        files = self.gather(folder)
        if not files:
            QMessageBox.information(self, title, f"No {self.NOUN[1]} found in\n{folder}")
            return
        out = self.output_dir()
        if out.resolve() == folder.resolve():
            QMessageBox.warning(self, title,
                                "The output folder can't be the same as the source folder: "
                                "results would overwrite your originals.")
            return
        opts = self.options()
        if not any(vars(opts)[k] for k, _ in self.OPTIONS) and not self._always_runs():
            QMessageBox.information(self, title, "Tick at least one process, then Start.")
            return
        if self.pending and QMessageBox.question(
                self, title,
                f"{self.pending} reviewed file{'s are' if self.pending != 1 else ' is'} waiting to be written. "
                "Start again and discard those reviews?") != QMessageBox.Yes:
            return
        self._clear()
        self._last_out = out
        self.run = self.make_run(files, opts, out)
        self._prepare_run(self.run)
        self.run.analysed.connect(self._on_analysed)
        self.run.written.connect(self._on_written)
        if hasattr(self.run, "progress"):
            self.run.progress.connect(self._on_progress)
        self._total, self._done, self._queued, self._finished = len(files), 0, 0, 0
        self.progress.setRange(0, self._total * 100)
        self.progress.setValue(0)
        n = self._total
        self._log(f"Normalizing {n} {self.NOUN[0] if n == 1 else self.NOUN[1]} from {folder}\n  → {out}")
        self._set_phase("analysing")
        self._status()
        self.run.start()

    def _prepare_run(self, run) -> None:
        """Last checks before a run starts (e.g. loading a model)."""

    def _always_runs(self) -> bool:
        return False

    def stop(self) -> None:
        if not self.run:
            return
        self.run.cancel()
        self.run = None
        if self._phase == "analysing" or (self._done < self._total):
            self._log(f"Stopped after {self._done} of {self._total} files. Reviews discarded.")
        else:
            self._log(f"Stopped: {self._queued} file{'s' if self._queued != 1 else ''} not written.")
        self._clear_cards()
        self._queued = 0
        self._current = None
        self.status.setText("Stopped. Files already written are in the output folder.")
        self._set_phase("idle")

    def write_reviewed(self) -> None:
        if self._phase != "review" or not self.run or not self.cards:
            return
        decisions = [(c.sug, *c.decisions()) for c in self.cards]
        self._queued += len(decisions)
        self._set_phase("writing")
        self._update_progress()
        self._status()
        self.run.write(decisions)

    def shutdown(self) -> None:
        if self.run:
            self.run.cancel()
            self.run = None
        self._phase, self._queued, self._current = "idle", 0, None

    # ---------------------------------------------------------------- results
    @property
    def _analysis_done(self) -> bool:
        return self._done >= self._total

    def _on_analysed(self, obj) -> None:
        if self.sender() is not self.run:
            return  # a stopped run finishing its last file
        self._done += 1
        if isinstance(obj, N.Suggestion):
            self._add_card(obj)
        elif isinstance(obj, Queued):
            self._queued += 1
        else:
            self._record(obj)
        if self._analysis_done:
            if self.cards:
                self._set_phase("review")
                self._log(f"Analysis done: {len(self.cards)} to review.")
                self.tabs.setCurrentIndex(0)
            elif self._queued:
                self._set_phase("writing")
            else:
                self._finish()
        self._update_progress()
        self._status()

    def _on_written(self, res) -> None:
        if self.sender() is not self.run:
            return
        self._queued = max(0, self._queued - 1)
        self._current = None
        self._record(res)
        if self._analysis_done and self._phase != "review" and self._queued == 0:
            self._clear_cards()
            self._finish()
        elif self._phase == "review":
            self._set_phase("review")  # background writes may have finished: refresh buttons
        self._update_progress()
        self._status()

    def _on_progress(self, name: str, fraction: float) -> None:
        if self.sender() is not self.run:
            return
        self._current = (name, fraction)
        self._update_progress()
        self._status()

    def _update_progress(self) -> None:
        """Written files count whole, the one being converted by how far along it is, and
        files waiting for (or after) review count half, so the bar moves while you review."""
        part = self._current[1] if self._current else 0.0
        waiting = len(self.cards) if self._phase in ("analysing", "review") else min(len(self.cards), self._queued)
        value = min(self._total, self._finished + part + 0.5 * waiting)
        self.progress.setValue(int(value * 100))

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
        self._finished += 1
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
        card = ReviewCard(sug, self.CROP_WORD)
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
        self._queued = self._finished = 0
        self._current = None

    def _status(self) -> None:
        c = self._counts
        done = f"{c['changed'] + c['copied']} written" + (
            f", {c['errors']} error{'s' if c['errors'] != 1 else ''}" if c["errors"] else "")
        working = (f"  Converting {self._current[0]}… {int(self._current[1] * 100)}%"
                   if self._current and self._queued else "")
        if self._phase == "analysing":
            text = f"Analysing {self._done} of {self._total}…  {done}"
            if self.cards:
                text += f", {len(self.cards)} to review (you can start ticking now)"
            text += working
        elif self._phase == "review":
            text = (f"{done}. {len(self.cards)} need your OK: untick anything you don't want, "
                    f"then Write.") + working
        elif self._phase == "writing":
            text = f"Writing: {self._queued} to go…  {done}" + working
        elif self._phase == "done":
            text = f"Done: {done}. Output: {self._last_out}"
        else:
            text = self.status.text()
        self.status.setText(text)
        if self._phase == "review":
            self.write_btn.setText(f"Write {len(self.cards)} reviewed file{'s' if len(self.cards) != 1 else ''}")

    def _log(self, line: str) -> None:
        self.log.appendPlainText(line)


class NormalizePanel(FolderToolPanel):
    KEY = "normalize"
    TITLE = "Normalize images for the LED player"
    DESCRIPTION = (
        f"Makes every image in a folder playable: BMP (8–32-bit), PNG (8/16/24-bit, no transparency) or RGB "
        f"JPEG, at most {N.MAX_WIDTH} × {N.MAX_HEIGHT}. Your originals are never changed. Results go to the "
        f"output folder, including copies of files that were already fine.")
    NOUN = ("image", "images")
    HINT = "Rotation and crop suggestions appear here for you to check."
    OPTIONS = [
        ("convert_formats", "Convert to BMP / PNG / JPEG where the player needs it"),
        ("to_srgb", "Convert colour profiles to sRGB (phone photos, Adobe RGB, CMYK)"),
        ("bake_exif", "Apply EXIF rotation to the pixels"),
        ("detect_rotation", "Suggest rotations from faces (you review)"),
        ("detect_crop", "Suggest cropping black borders (you review)"),
        ("downscale", f"Downscale to fit {N.MAX_WIDTH} × {N.MAX_HEIGHT}"),
    ]

    def gather(self, folder: Path) -> list[Path]:
        return N.gather(folder)

    def options(self) -> N.Options:
        return N.Options(**{k: box.isChecked() for k, box in self.checks.items()})

    def make_run(self, files, opts, out: Path):
        return NormalizeRun(files, opts, out, self)

    def _prepare_run(self, run) -> None:
        if run.detector is not None and not run.detector.load():
            self._log(f"Face check unavailable, so no rotation suggestions: {run.detector.error}")


class VideoPanel(FolderToolPanel):
    KEY = "video"
    TITLE = "Normalize videos for the LED player"
    DESCRIPTION = (
        "Makes every clip in a folder play on the BrightSign XT1145 (H.264, H.265 or VP9, 4:2:0, up to "
        "4096 × 2160 at 60 fps, AAC sound). Clips that already play are copied untouched; the rest become "
        "H.264 MP4 with the sound kept. Your originals are never changed.")
    NOUN = ("clip", "clips")
    HINT = "Black-bar crop suggestions appear here for you to check. Other clips convert in the background."
    CROP_WORD = "bars"
    OPTIONS = [
        ("convert_unplayable", "Convert clips the player can't take (codec, container, sound, frame rate)"),
        ("hdr_to_sdr", "Convert HDR (iPhone, HDR10) to standard range"),
        ("bake_rotation", "Fix phone clips stored sideways"),
        ("detect_crop", "Suggest cropping black bars (you review)"),
    ]

    def _extra_options(self, grid: QGridLayout, rows: int) -> None:
        self.size_box = QComboBox()
        self.size_box.addItem("Largest size: 4K (4096 × 2160)", "4k")
        self.size_box.addItem("Largest size: HD (1920 × 1080), faster and smaller", "hd")
        i = self.size_box.findData(self.settings.value(f"batch/{self.KEY}/max_size", "4k", str))
        self.size_box.setCurrentIndex(max(0, i))
        self.size_box.currentIndexChanged.connect(
            lambda _i: self.settings.setValue(f"batch/{self.KEY}/max_size", self.size_box.currentData()))
        grid.addWidget(self.size_box, rows, 0)

    def _extra_widgets(self) -> list:
        return [self.size_box] if hasattr(self, "size_box") else []

    def _always_runs(self) -> bool:
        return True  # the size limit always applies

    def gather(self, folder: Path) -> list[Path]:
        return V.gather(folder)

    def options(self) -> V.Options:
        return V.Options(**{k: box.isChecked() for k, box in self.checks.items()},
                         max_size=self.size_box.currentData())

    def make_run(self, files, opts, out: Path):
        return VideoRun(files, opts, out, self)


class BatchPage(QWidget):
    """Tool list on the left, the chosen tool on the right."""
    openInBucket = Signal(str)

    def __init__(self, settings: QSettings, bucket_folder=lambda: "", layouts=None, parent=None):
        super().__init__(parent)
        from .carouselpage import CarouselPanel
        from .layout import builtin_layouts
        self.tools = QListWidget()
        self.tools.setFixedWidth(230)
        self.tools.setIconSize(QSize(0, 0))
        self.normalize = NormalizePanel(settings, bucket_folder)
        self.videos = VideoPanel(settings, bucket_folder)
        self.carousel = CarouselPanel(settings, layouts or builtin_layouts(), bucket_folder)
        self.stack = QStackedWidget()
        for title, tip, panel in [
            ("Normalize images", "Make a folder of images playable on the LED player", self.normalize),
            ("Normalize videos", "Make a folder of clips play on the BrightSign XT1145", self.videos),
            ("Photo carousel", "Move a folder of photos round the column (or any layout)", self.carousel),
        ]:
            panel.openInBucket.connect(self.openInBucket)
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

    @property
    def panels(self) -> list:
        return [self.normalize, self.videos, self.carousel]

    def open_folder(self, folder: str, kind: str = "images") -> None:
        panel = {"videos": self.videos, "carousel": self.carousel}.get(kind, self.normalize)
        self.tools.setCurrentRow(self.panels.index(panel))
        panel.set_folder(folder)

    def on_show(self) -> None:
        """Page shown: start from the bucket's folder if no folder is set yet."""
        for n in self.panels:
            if not n.folder() and n.bucket_folder():
                n.set_folder(n.bucket_folder())
            n.bucket_btn.setEnabled(bool(n.bucket_folder()) and not n.busy)

    def shutdown(self) -> None:
        for n in self.panels:
            n.shutdown()
