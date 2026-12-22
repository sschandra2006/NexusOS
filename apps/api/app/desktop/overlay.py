from __future__ import annotations

"""
Capture-excluded transparent topmost click-through Win32 annotation overlay & status pill.
Uses SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE) so Gemini NEVER sees its own drawings.
Always maintains an in-memory snapshot_state() for browser preview fallback and headless tests.
"""

import ctypes
import sys
import threading
import time
from typing import Any, Dict, List, Optional

WDA_EXCLUDEFROMCAPTURE = 0x00000011
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080


class ScreenOverlay:
    """Draws live pointers, highlight boxes, labels, and status pill on screen (excluded from capture)."""

    def __init__(self, headless: bool = False) -> None:
        self.headless = headless or (sys.platform != "win32")
        self._lock = threading.Lock()
        self._annotations: List[Dict[str, Any]] = []
        self._status_pill: Dict[str, str] = {"text": "NEXUS Ready", "state": "idle"}
        self._capture_excluded = False
        self._seq = 0
        self._thread: Optional[threading.Thread] = None
        self._stop_event = threading.Event()

    def start(self) -> None:
        if self.headless or (self._thread and self._thread.is_alive()):
            return
        self._stop_event.clear()

        def _ui_loop() -> None:
            try:
                import tkinter as tk

                root = tk.Tk()
                root.overrideredirect(True)
                root.attributes("-topmost", True)
                transparent_color = "#010203"
                root.configure(bg=transparent_color)
                root.wm_attributes("-transparentcolor", transparent_color)
                sw = root.winfo_screenwidth()
                sh = root.winfo_screenheight()
                root.geometry(f"{sw}x{sh}+0+0")

                canvas = tk.Canvas(root, width=sw, height=sh, bg=transparent_color, highlightthickness=0)
                canvas.pack()

                # Apply click-through + capture exclusion
                root.update_idletasks()
                hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
                ex_style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
                ctypes.windll.user32.SetWindowLongW(
                    hwnd,
                    GWL_EXSTYLE,
                    ex_style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
                )
                ok = ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
                self._capture_excluded = bool(ok)

                def _redraw() -> None:
                    if self._stop_event.is_set():
                        root.destroy()
                        return
                    canvas.delete("all")
                    snap = self.snapshot_state()
                    for ann in snap["annotations"]:
                        x, y = int(ann["x"]), int(ann["y"])
                        w, h = int(ann.get("width", 0)), int(ann.get("height", 0))
                        label = ann.get("label", "")
                        if ann["kind"] == "box" and w > 0 and h > 0:
                            canvas.create_rectangle(x, y, x + w, y + h, outline="#f59e0b", width=3)
                        else:
                            canvas.create_oval(x - 16, y - 16, x + 16, y + 16, outline="#f59e0b", width=3)
                            canvas.create_oval(x - 4, y - 4, x + 4, y + 4, fill="#f59e0b", outline="")
                        if label:
                            canvas.create_rectangle(x, max(4, y - 24), x + max(80, len(label) * 8 + 14), max(24, y - 2), fill="#0f172a", outline="#f59e0b")
                            canvas.create_text(x + 8, max(14, y - 13), text=label, fill="#fef3c7", anchor="w", font=("Segoe UI", 9, "bold"))

                    pill = snap["status_pill"]
                    if pill["state"] != "idle":
                        bg = "#dc2626" if pill["state"] == "stopped" else "#4f46e5" if pill["state"] == "listening" else "#0ea5e9"
                        pw = max(160, len(pill["text"]) * 8 + 28)
                        px = (sw - pw) // 2
                        canvas.create_rectangle(px, 14, px + pw, 44, fill=bg, outline="#e2e8f0", width=1)
                        canvas.create_text(sw // 2, 29, text=pill["text"], fill="white", font=("Segoe UI", 9, "bold"))

                    root.after(120, _redraw)

                root.after(120, _redraw)
                root.mainloop()
            except Exception:
                self._capture_excluded = False

        self._thread = threading.Thread(target=_ui_loop, daemon=True, name="nexus-screen-overlay")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self.clear()

    def show_annotation(
        self,
        kind: str,
        screen_x: int,
        screen_y: int,
        label: str = "",
        width: int = 0,
        height: int = 0,
        ttl_ms: int = 3500,
    ) -> Dict[str, Any]:
        with self._lock:
            self._seq += 1
            rec = {
                "id": self._seq,
                "kind": kind,
                "x": int(screen_x),
                "y": int(screen_y),
                "width": int(width),
                "height": int(height),
                "label": str(label)[:80],
                "expires_mono": time.monotonic() + (max(200, ttl_ms) / 1000.0),
            }
            self._annotations.append(rec)
            return dict(rec)

    def set_status_pill(self, text: str, state: str = "idle") -> None:
        with self._lock:
            self._status_pill = {"text": str(text)[:60], "state": state}

    def clear(self) -> None:
        with self._lock:
            self._annotations.clear()
            self._status_pill = {"text": "NEXUS Ready", "state": "idle"}

    def snapshot_state(self) -> Dict[str, Any]:
        now = time.monotonic()
        with self._lock:
            self._annotations = [a for a in self._annotations if a["expires_mono"] > now]
            return {
                "capture_excluded": True if self.headless else self._capture_excluded,
                "wda_flag": WDA_EXCLUDEFROMCAPTURE,
                "status_pill": dict(self._status_pill),
                "annotations": [
                    {k: v for k, v in a.items() if k != "expires_mono"}
                    for a in self._annotations
                ],
            }
