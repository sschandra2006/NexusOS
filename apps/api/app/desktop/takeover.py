from __future__ import annotations

"""
System-wide physical takeover guard & global double-Esc / Ctrl+Shift+Space emergency stop.
Prevents false self-triggers by tracking last AI-dispatched cursor moves.
"""

import ctypes
import math
import sys
import threading
import time
from typing import Callable, Optional, Tuple

VK_ESCAPE = 0x1B
VK_CONTROL = 0x11
VK_SHIFT = 0x10
VK_SPACE = 0x20


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class TakeoverGuard:
    """Monitors physical mouse takeover & global double-Esc / Ctrl+Shift+Space across all Windows apps."""

    def __init__(
        self,
        *,
        mouse_delta_px: float = 25.0,
        ai_grace_sec: float = 0.14,
        double_esc_window_sec: float = 0.45,
    ) -> None:
        self.mouse_delta_px = mouse_delta_px
        self.ai_grace_sec = ai_grace_sec
        self.double_esc_window_sec = double_esc_window_sec

        self._last_ai_pos: Optional[Tuple[int, int, float]] = None
        self._last_esc_ts: Optional[float] = None
        self._esc_was_down = False
        self._stop_event = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.last_reason: str = ""

    def record_ai_move(self, x: int, y: int, now_mono: Optional[float] = None) -> None:
        ts = time.monotonic() if now_mono is None else now_mono
        self._last_ai_pos = (int(x), int(y), ts)

    def should_ignore_cursor_delta(self, x: int, y: int, now_mono: Optional[float] = None) -> bool:
        if self._last_ai_pos is None:
            return False
        ts = time.monotonic() if now_mono is None else now_mono
        ax, ay, ats = self._last_ai_pos
        if (ts - ats) <= self.ai_grace_sec:
            if math.hypot(x - ax, y - ay) <= 12.0:
                return True
            return True  # brief grace window right after AI dispatched move
        return False

    def is_human_takeover(
        self,
        x: int,
        y: int,
        *,
        last_pos: Tuple[int, int],
        now_mono: Optional[float] = None,
    ) -> bool:
        ts = time.monotonic() if now_mono is None else now_mono
        if self.should_ignore_cursor_delta(x, y, now_mono=ts):
            return False
        dist = math.hypot(x - last_pos[0], y - last_pos[1])
        return dist >= self.mouse_delta_px

    def check_double_esc(self, now_mono: Optional[float] = None) -> bool:
        ts = time.monotonic() if now_mono is None else now_mono
        if self._last_esc_ts is not None and (ts - self._last_esc_ts) <= self.double_esc_window_sec:
            self._last_esc_ts = None
            return True
        self._last_esc_ts = ts
        return False

    def start(self, on_takeover: Callable[[str], None]) -> None:
        if sys.platform != "win32" or (self._thread and self._thread.is_alive()):
            return
        self._stop_event.clear()
        self.last_reason = ""

        def _loop() -> None:
            user32 = ctypes.windll.user32
            pt = _POINT()
            user32.GetCursorPos(ctypes.byref(pt))
            last_pos = (int(pt.x), int(pt.y))

            while not self._stop_event.is_set():
                time.sleep(0.04)
                # 1. Global double-Esc
                esc_down = bool(user32.GetAsyncKeyState(VK_ESCAPE) & 0x8000)
                if esc_down and not self._esc_was_down:
                    if self.check_double_esc():
                        self.last_reason = "double_esc"
                        on_takeover("double_esc")
                        return
                self._esc_was_down = esc_down

                # 2. Global Ctrl+Shift+Space
                if (
                    (user32.GetAsyncKeyState(VK_CONTROL) & 0x8000)
                    and (user32.GetAsyncKeyState(VK_SHIFT) & 0x8000)
                    and (user32.GetAsyncKeyState(VK_SPACE) & 0x8000)
                ):
                    self.last_reason = "ctrl_shift_space"
                    on_takeover("ctrl_shift_space")
                    return

                # 3. Physical mouse movement takeover
                user32.GetCursorPos(ctypes.byref(pt))
                curr = (int(pt.x), int(pt.y))
                if self.is_human_takeover(curr[0], curr[1], last_pos=last_pos):
                    self.last_reason = "mouse_move"
                    on_takeover("mouse_move")
                    return
                last_pos = curr

        self._thread = threading.Thread(target=_loop, daemon=True, name="nexus-takeover-guard")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=0.5)
        self._thread = None
