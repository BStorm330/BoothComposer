"""Play / pause, scrub bar, time and frame rate, shown under the editor when
any zone holds a video."""
from __future__ import annotations

from fractions import Fraction

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QSlider, QToolButton, QWidget

from .video import DEFAULT_FPS, FRAME_RATES, format_time


class TransportBar(QWidget):
    playToggled = Signal()
    scrubbed = Signal(float)   # seconds, when the user drags or clicks the bar
    rateChanged = Signal(str)  # frame-rate label, e.g. "30"

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self._length = 0.0
        self._fps = Fraction(30)
        self._setting = False

        self.play_btn = QToolButton()
        self.play_btn.setObjectName("primary")
        self.play_btn.setFixedWidth(84)
        self.play_btn.setToolTip("Play / pause (Space)")
        self.play_btn.clicked.connect(self.playToggled)
        self.time_label = QLabel()
        self.time_label.setMinimumWidth(118)
        self.time_label.setToolTip("Current time / length of the export (the longest clip; shorter clips loop)")
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setToolTip("Drag to scrub. Home jumps back to the start.")
        self.slider.valueChanged.connect(self._on_slider)
        self.rate = QComboBox()
        for label, _fps in FRAME_RATES:
            self.rate.addItem(f"{label} fps", label)
        self.rate.setToolTip("Frame rate of the exported MP4")
        self.rate.currentIndexChanged.connect(self._on_rate)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4, 10, 8)
        lay.setSpacing(10)
        lay.addWidget(self.play_btn)
        lay.addWidget(self.time_label)
        lay.addWidget(self.slider, 1)
        lay.addWidget(self.rate)
        self.set_rate(DEFAULT_FPS)
        self.set_playing(False)
        self.set_time(0.0)

    # ------------------------------------------------------------------ state
    @property
    def rate_label(self) -> str:
        return self.rate.currentData()

    def set_rate(self, label: str) -> None:
        i = self.rate.findData(label)
        self.rate.setCurrentIndex(i if i >= 0 else self.rate.findData(DEFAULT_FPS))

    def frames(self) -> int:
        return max(1, round(self._length * self._fps))

    def set_length(self, seconds: float, fps: Fraction) -> None:
        self._length, self._fps = max(0.0, seconds), Fraction(fps)
        self._setting = True
        self.slider.setRange(0, self.frames() - 1)
        self._setting = False

    def set_playing(self, on: bool) -> None:
        self.play_btn.setText("❚❚  Pause" if on else "▶  Play")

    def set_time(self, t: float) -> None:
        self.time_label.setText(f"{format_time(t)} / {format_time(self._length)}")
        self._setting = True
        self.slider.setValue(min(self.frames() - 1, int(t * self._fps + 1e-6)))
        self._setting = False

    # -------------------------------------------------------------- internals
    def _on_slider(self, value: int) -> None:
        if not self._setting:
            self.scrubbed.emit(float(value / self._fps))

    def _on_rate(self, _i: int) -> None:
        self.rateChanged.emit(self.rate_label)
