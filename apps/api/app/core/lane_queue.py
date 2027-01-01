from __future__ import annotations

"""
L0 Control Plane — Serial Lane Queues (OpenClaw-inspired concurrency safety).

- `gui_lane` (concurrency = 1): serializes mouse/keyboard/Chrome CDP/window actions so
  voice, desktop UI, and mobile commands never fight over focus or cursor.
- `background_lane` (bounded concurrency): runs Blood Browser fetches, delegation handoffs,
  and read-only watchers without blocking instant controls.
- Global `cancel_event` triggered by voice "stop" or Ctrl+Shift+X kill switch.
"""

import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Dict, Optional


class LaneQueueManager:
    def __init__(self, background_workers: int = 3) -> None:
        self._gui_lock = threading.Lock()
        self._bg_pool = ThreadPoolExecutor(max_workers=max(1, background_workers), thread_name_prefix="nexus-bg")
        self._stop_event = threading.Event()
        self._active_gui_label: str = ""
        self._gui_completed = 0
        self._bg_completed = 0
        self._lock = threading.Lock()

    @property
    def stop_event(self) -> threading.Event:
        return self._stop_event

    def reset_stop(self) -> None:
        self._stop_event.clear()

    def cancel_all(self, reason: str = "user_stop") -> Dict[str, Any]:
        """Signal cooperative cancellation across all active lanes and watchers."""
        self._stop_event.set()
        with self._lock:
            active = self._active_gui_label
        return {"cancelled": True, "reason": reason, "was_running_gui": active}

    def run_gui(
        self,
        fn: Callable[..., Any],
        *args: Any,
        label: str = "gui_task",
        timeout_sec: float = 30.0,
        **kwargs: Any,
    ) -> Any:
        """Execute a GUI/browser action serially on the single-owner GUI lane."""
        acquired = self._gui_lock.acquire(timeout=max(0.5, timeout_sec))
        if not acquired:
            raise TimeoutError(f"GUI lane busy (running: {self._active_gui_label or 'unknown'}).")
        t0 = time.perf_counter()
        try:
            with self._lock:
                self._active_gui_label = label
            if self._stop_event.is_set():
                return {"ok": False, "status": "stopped", "message": "Stopped by kill switch."}
            return fn(*args, **kwargs)
        finally:
            with self._lock:
                self._active_gui_label = ""
                self._gui_completed += 1
            self._gui_lock.release()
            _ = t0

    def submit_background(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Future:
        """Submit a non-GUI task to the bounded background lane."""
        def _wrapped() -> Any:
            try:
                return fn(*args, **kwargs)
            finally:
                with self._lock:
                    self._bg_completed += 1

        return self._bg_pool.submit(_wrapped)

    def status(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "gui_busy": self._gui_lock.locked(),
                "active_gui_label": self._active_gui_label,
                "gui_completed": self._gui_completed,
                "bg_completed": self._bg_completed,
                "stop_signaled": self._stop_event.is_set(),
            }

    def close(self) -> None:
        self._stop_event.set()
        self._bg_pool.shutdown(wait=False, cancel_futures=True)
