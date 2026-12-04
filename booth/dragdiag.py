"""Drag-and-drop diagnostics.

Real drags on Windows go through OLE, which tests can't simulate. When a drag
fails on someone's PC, this log (and the status-bar message after a failed
drag) shows how far the drag got: did the zones see it, why it was refused,
and where it was released.

Log file: %APPDATA%\\BoothComposer\\drag_log.txt (kept under ~256 KB).
"""
from __future__ import annotations

import os
import time

from .layout import user_config_dir

MAX_BYTES = 256 * 1024


class DragLog:
    def __init__(self) -> None:
        self.path = os.path.join(user_config_dir(), "drag_log.txt")
        self.reset()

    def reset(self) -> None:
        self.enters = 0
        self.refused = 0
        self.moves = 0
        self.accepted_moves = 0
        self.drops = 0
        self.last_reason = ""
        self.last_target = None

    def write(self, msg: str) -> None:
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            if os.path.exists(self.path) and os.path.getsize(self.path) > MAX_BYTES:
                with open(self.path, "r", encoding="utf-8", errors="replace") as fh:
                    tail = fh.read()[-MAX_BYTES // 2:]
                with open(self.path, "w", encoding="utf-8") as fh:
                    fh.write(tail)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(time.strftime("%Y-%m-%d %H:%M:%S ") + msg + "\n")
        except OSError:
            pass

    def summary(self) -> str:
        return (f"zones saw {self.enters} drag-enter(s), {self.moves} move(s) "
                f"({self.accepted_moves} accepted), {self.drops} drop(s)"
                + (f"; last refusal: {self.last_reason}" if self.last_reason else ""))

    def failure_message(self) -> str:
        if self.enters == 0:
            return ("Drop didn't land: the zones never received the drag. "
                    "Details are in the drag log (⋯ menu)")
        if self.accepted_moves == 0:
            return f"Drop didn't land: the zones refused it ({self.last_reason or 'unknown reason'})"
        return f"Drop didn't land ({self.summary()})"


LOG = DragLog()
