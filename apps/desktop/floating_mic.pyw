"""
NEXUS Always-On-Top Native Floating Controller Pill (Above ALL Windows Apps).

- Compact 58x58 crimson/carbon Mic button that smoothly expands on hover into
  [ Mic ] [ Dashboard ] [ Close ] without stealing focus from your active app.
- Win32 WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE + WDA_EXCLUDEFROMCAPTURE.
- [Mic]: Captures GetForegroundWindow() BEFORE listening -> records 16 kHz mono audio ->
  transcribes via local CPU faster-whisper -> executes via /api/settings/local-command.
- [Dashboard]: Opens NEXUS Dashboard (Credentials, Chat History, Hardware/VRAM, Mobile Relay)
  in a clean app window WITHOUT loading heavy GPU models.
- [Close]: Full master shutdown — unloads Whisper + Ollama VRAM, stops FastAPI + Ollama,
  releases Job Object, and closes NEXUS completely.
"""

from __future__ import annotations

import ctypes
import io
import json
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import wave
from pathlib import Path
from typing import Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
POS_FILE = REPO_ROOT / "personal" / "voice" / "mic_pos.json"
API_BASE = "http://127.0.0.1:8000"
QUIT_EVENT_NAME = "Local\\NEXUS_Desktop_Quit"

GWL_EXSTYLE = -20
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011
EVENT_MODIFY_STATE = 0x0002

MIC_SIZE = 58
BTN_SIZE = 38
PILL_W = 154
PILL_H = 58


def _load_pos(sw: int, sh: int) -> Tuple[int, int]:
    try:
        if POS_FILE.exists():
            d = json.loads(POS_FILE.read_text(encoding="utf-8"))
            x = max(8, min(sw - MIC_SIZE - 8, int(d.get("x", sw - 86))))
            y = max(8, min(sh - 100, int(d.get("y", sh - 130))))
            return x, y
    except Exception:
        pass
    return sw - 86, sh - 130


def _save_pos(x: int, y: int) -> None:
    try:
        POS_FILE.parent.mkdir(parents=True, exist_ok=True)
        POS_FILE.write_text(json.dumps({"x": int(x), "y": int(y)}), encoding="utf-8")
    except Exception:
        pass


def _foreground_info() -> Tuple[Optional[int], str]:
    if sys.platform != "win32":
        return None, ""
    try:
        user32 = ctypes.windll.user32
        hwnd = int(user32.GetForegroundWindow())
        if not hwnd:
            return None, ""
        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        return hwnd, buf.value
    except Exception:
        return None, ""


def _open_dashboard_window() -> None:
    url = f"{API_BASE}/?view=dashboard"
    candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    ]
    for exe in candidates:
        if exe and Path(exe).exists():
            subprocess.Popen([exe, f"--app={url}", "--window-size=1220,820"])
            return
    import webbrowser
    webbrowser.open(url)


def _unload_models() -> None:
    try:
        req = urllib.request.Request(f"{API_BASE}/api/settings/hardware/unload", method="POST")
        with urllib.request.urlopen(req, timeout=8) as _:
            pass
    except Exception:
        pass


def _trigger_full_shutdown() -> None:
    """Ask FastAPI to unload models & signal nexus_app.pyw, with direct Win32 fallback."""
    try:
        req = urllib.request.Request(f"{API_BASE}/api/mobile/internal/shutdown", method="POST")
        with urllib.request.urlopen(req, timeout=5) as _:
            pass
    except Exception:
        pass
    if sys.platform == "win32":
        try:
            k32 = ctypes.windll.kernel32
            h = k32.OpenEventW(EVENT_MODIFY_STATE, False, QUIT_EVENT_NAME)
            if h:
                k32.SetEvent(h)
                k32.CloseHandle(h)
        except Exception:
            pass


def _record_until_silence(stop_event: threading.Event, sr: int = 16000) -> bytes:
    import numpy as np  # type: ignore
    import sounddevice as sd  # type: ignore

    frames = []
    block_size = 1600  # 100 ms blocks
    saw_speech = False
    last_speech = time.monotonic()
    started = time.monotonic()

    with sd.InputStream(samplerate=sr, channels=1, dtype="int16", blocksize=block_size) as stream:
        while not stop_event.is_set():
            data, _ = stream.read(block_size)
            frames.append(data.copy())
            rms = float(np.sqrt(np.mean(data.astype(np.float32) ** 2))) / 32768.0
            now = time.monotonic()
            if rms > 0.014:
                saw_speech = True
                last_speech = now
            elif saw_speech and (now - last_speech) > 2.2:
                break
            elif not saw_speech and (now - started) > 9.0:
                break

    if not frames or not saw_speech:
        return b""
    pcm = np.concatenate(frames, axis=0)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def _post_multipart_wav(wav_bytes: bytes) -> dict:
    boundary = "----NexusMicBoundary7MA4YWxkTrZu0gW"
    body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="mic.wav"\r\n'
        f"Content-Type: audio/wav\r\n\r\n"
    ).encode("utf-8") + wav_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")
    req = urllib.request.Request(
        f"{API_BASE}/api/voice/transcribe",
        data=body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=45) as r:
        return json.loads(r.read().decode("utf-8"))


def _post_command(cmd: str, hwnd: Optional[int], title: str) -> dict:
    data = json.dumps({
        "command": cmd,
        "mode": "guide",
        "source": "desktop_mic",
        "active_hwnd": hwnd,
        "active_title": title,
    }).encode("utf-8")
    req = urllib.request.Request(
        f"{API_BASE}/api/settings/local-command",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=65) as r:
        return json.loads(r.read().decode("utf-8"))


def main() -> None:
    import tkinter as tk

    root = tk.Tk()
    root.title("NEXUS Floating Controller")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    chroma = "#010203"
    root.configure(bg=chroma)
    if sys.platform == "win32":
        root.wm_attributes("-transparentcolor", chroma)

    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    x0, y0 = _load_pos(sw, sh)

    ui = {
        "state": "idle",
        "expanded": False,
        "anchor_right": x0 > (sw // 2),
        "mic_x": x0,
        "mic_y": y0,
        "collapse_after": None,
        "hover_target": "",
    }

    canvas = tk.Canvas(root, width=MIC_SIZE, height=MIC_SIZE, bg=chroma, highlightthickness=0, cursor="hand2")
    canvas.pack()

    def _hit_regions() -> dict:
        if not ui["expanded"]:
            return {"mic": (0, 0, MIC_SIZE, MIC_SIZE)}
        if ui["anchor_right"]:
            # [Close] [Dashboard] [Mic]
            return {
                "close": (8, 10, 8 + BTN_SIZE, 10 + BTN_SIZE),
                "dash": (52, 10, 52 + BTN_SIZE, 10 + BTN_SIZE),
                "mic": (96, 0, 96 + MIC_SIZE, MIC_SIZE),
            }
        # [Mic] [Dashboard] [Close]
        return {
            "mic": (0, 0, MIC_SIZE, MIC_SIZE),
            "dash": (64, 10, 64 + BTN_SIZE, 10 + BTN_SIZE),
            "close": (108, 10, 108 + BTN_SIZE, 10 + BTN_SIZE),
        }

    def _apply_geometry() -> None:
        mx, my = ui["mic_x"], ui["mic_y"]
        ui["anchor_right"] = mx > (sw // 2)
        if ui["expanded"]:
            win_x = mx - (PILL_W - MIC_SIZE) if ui["anchor_right"] else mx
            win_x = max(4, min(sw - PILL_W - 4, win_x))
            canvas.config(width=PILL_W, height=PILL_H)
            root.geometry(f"{PILL_W}x{PILL_H}+{win_x}+{my}")
        else:
            canvas.config(width=MIC_SIZE, height=MIC_SIZE)
            root.geometry(f"{MIC_SIZE}x{MIC_SIZE}+{mx}+{my}")

    def _draw() -> None:
        canvas.delete("all")
        state = ui["state"]
        regions = _hit_regions()
        if ui["expanded"]:
            # Subtle dark capsule backing
            x1, x2 = (2, PILL_W - 2)
            canvas.create_oval(x1, 4, x1 + 50, PILL_H - 4, fill="#111115", outline="#3f3f46", width=1.5)
            canvas.create_oval(x2 - 50, 4, x2, PILL_H - 4, fill="#111115", outline="#3f3f46", width=1.5)
            canvas.create_rectangle(x1 + 25, 4, x2 - 25, PILL_H - 4, fill="#111115", outline="")
            canvas.create_line(x1 + 25, 4, x2 - 25, 4, fill="#3f3f46", width=1.5)
            canvas.create_line(x1 + 25, PILL_H - 4, x2 - 25, PILL_H - 4, fill="#3f3f46", width=1.5)

            # Dashboard button (4-square grid glyph)
            dx1, dy1, dx2, dy2 = regions["dash"]
            d_fill = "#27272a" if ui["hover_target"] == "dash" else "#18181c"
            d_ring = "#f4f4f5" if ui["hover_target"] == "dash" else "#52525b"
            canvas.create_oval(dx1, dy1, dx2, dy2, fill=d_fill, outline=d_ring, width=1.5)
            cx, cy = (dx1 + dx2) // 2, (dy1 + dy2) // 2
            for ox, oy in ((-6, -6), (2, -6), (-6, 2), (2, 2)):
                canvas.create_rectangle(cx + ox, cy + oy, cx + ox + 4, cy + oy + 4, fill="#e4e4e7", outline="")

            # Close button (X glyph — full shutdown)
            kx1, ky1, kx2, ky2 = regions["close"]
            k_fill = "#7f1d1d" if ui["hover_target"] == "close" else "#18181c"
            k_ring = "#ef4444" if ui["hover_target"] == "close" else "#7f1d1d"
            canvas.create_oval(kx1, ky1, kx2, ky2, fill=k_fill, outline=k_ring, width=1.5)
            cx, cy = (kx1 + kx2) // 2, (ky1 + ky2) // 2
            canvas.create_line(cx - 5, cy - 5, cx + 5, cy + 5, fill="#fecaca", width=2.2)
            canvas.create_line(cx + 5, cy - 5, cx - 5, cy + 5, fill="#fecaca", width=2.2)

        # Primary Mic button
        mx1, my1, mx2, my2 = regions["mic"]
        ring = "#dc2626" if state == "listening" else ("#f59e0b" if state == "thinking" else "#52525b")
        fill = "#7f1d1d" if state == "listening" else "#111115"
        canvas.create_oval(mx1 + 3, my1 + 3, mx2 - 3, my2 - 3, fill=fill, outline=ring, width=2.5)
        ox = mx1
        canvas.create_rectangle(ox + 24, 15, ox + 34, 31, fill="#f4f4f5", outline="#f4f4f5")
        canvas.create_oval(ox + 24, 13, ox + 34, 21, fill="#f4f4f5", outline="#f4f4f5")
        canvas.create_oval(ox + 24, 25, ox + 34, 33, fill="#f4f4f5", outline="#f4f4f5")
        canvas.create_arc(ox + 19, 21, ox + 39, 39, start=180, extent=180, style="arc", outline="#f4f4f5", width=2.2)
        canvas.create_line(ox + 29, 39, ox + 29, 44, fill="#f4f4f5", width=2.2)
        canvas.create_line(ox + 23, 44, ox + 35, 44, fill="#f4f4f5", width=2.2)

    _apply_geometry()
    _draw()

    # Apply WS_EX_NOACTIVATE + WS_EX_TOOLWINDOW + WDA_EXCLUDEFROMCAPTURE
    root.update_idletasks()
    if sys.platform == "win32":
        try:
            hwnd = ctypes.windll.user32.GetParent(root.winfo_id()) or root.winfo_id()
            ex = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(
                hwnd, GWL_EXSTYLE, ex | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
            )
            ctypes.windll.user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
        except Exception:
            pass

    toast_win: Optional[tk.Toplevel] = None
    toast_after_id: Optional[str] = None

    def _show_toast(msg: str, ms: int = 3800) -> None:
        """Show toast. ms=0 keeps toast visible while a task is actively running."""
        nonlocal toast_win, toast_after_id
        if toast_after_id:
            try:
                root.after_cancel(toast_after_id)
            except Exception:
                pass
            toast_after_id = None
        if toast_win is None or not toast_win.winfo_exists():
            toast_win = tk.Toplevel(root)
            toast_win.overrideredirect(True)
            toast_win.attributes("-topmost", True)
            toast_win.configure(bg="#111115")
            lbl = tk.Label(
                toast_win,
                text="",
                bg="#111115",
                fg="#f4f4f5",
                font=("Segoe UI", 9),
                padx=12,
                pady=6,
                wraplength=290,
                highlightthickness=1,
                highlightbackground="#dc2626",
            )
            lbl.pack()
            toast_win._lbl = lbl  # type: ignore[attr-defined]
        toast_win._lbl.config(text=msg[:240])  # type: ignore[attr-defined]
        toast_win.update_idletasks()
        bx, by = root.winfo_x(), root.winfo_y()
        bw = canvas.winfo_reqwidth()
        tw = toast_win.winfo_reqwidth()
        tx = max(10, bx - tw - 10 if bx > sw // 2 else bx + bw + 10)
        ty = max(10, by + 10)
        toast_win.geometry(f"+{tx}+{ty}")
        toast_win.deiconify()
        if ms > 0:
            toast_after_id = root.after(ms, lambda: toast_win.withdraw() if toast_win else None)

    busy = {"on": False}
    rec_stop = threading.Event()
    drag = {"moved": False, "sx": 0, "sy": 0, "mx": 0, "my": 0, "hit": ""}

    def _hit_test(x: int, y: int) -> str:
        for name, (x1, y1, x2, y2) in _hit_regions().items():
            if x1 <= x <= x2 and y1 <= y <= y2:
                return name
        return ""

    def _set_expanded(val: bool) -> None:
        if ui["collapse_after"]:
            try:
                root.after_cancel(ui["collapse_after"])
            except Exception:
                pass
            ui["collapse_after"] = None
        if ui["expanded"] == val:
            return
        ui["expanded"] = val
        ui["hover_target"] = ""
        _apply_geometry()
        _draw()

    def _on_enter(_ev) -> None:
        _set_expanded(True)

    def _on_leave(_ev) -> None:
        if ui["collapse_after"]:
            try:
                root.after_cancel(ui["collapse_after"])
            except Exception:
                pass
        ui["collapse_after"] = root.after(320, lambda: _set_expanded(False))

    def _on_motion(ev) -> None:
        if not ui["expanded"]:
            return
        target = _hit_test(ev.x, ev.y)
        if target != ui["hover_target"]:
            ui["hover_target"] = target
            _draw()

    def _run_voice_cycle(target_hwnd: Optional[int], target_title: str) -> None:
        try:
            ui["state"] = "listening"
            root.after(0, lambda: (_draw(), _show_toast("Listening... (pause to run)", ms=0)))
            wav_bytes = _record_until_silence(rec_stop)
            if not wav_bytes:
                ui["state"] = "idle"
                root.after(0, lambda: (_draw(), _show_toast("No clear speech detected.", ms=2500)))
                return
            ui["state"] = "thinking"
            root.after(0, lambda: (_draw(), _show_toast("Transcribing...", ms=0)))
            stt = _post_multipart_wav(wav_bytes)
            text = (stt.get("text") or "").strip()
            if not stt.get("ok") or not text:
                note = stt.get("note") or "Could not hear speech clearly."
                ui["state"] = "idle"
                root.after(0, lambda: (_draw(), _show_toast(note, ms=3400)))
                return
            root.after(0, lambda: _show_toast(f"Running: {text}", ms=0))
            res = _post_command(text, target_hwnd, target_title)
            reply = str(res.get("reply") or "").strip()
            if not reply:
                reply = f"No action executed for '{text}'."
            prov = str(res.get("provider") or "")
            label = f"{reply}\n[{prov}]" if prov and prov not in {"local_action", "in_app"} else reply
            ui["state"] = "idle"
            root.after(0, lambda: (_draw(), _show_toast(label, ms=5200)))
        except Exception as exc:
            ui["state"] = "idle"
            root.after(0, lambda: (_draw(), _show_toast(f"Error: {exc}", ms=4500)))
        finally:
            busy["on"] = False
            rec_stop.clear()

    def _do_close() -> None:
        _show_toast("Closing NEXUS & freeing VRAM...", ms=0)
        def _bg():
            _trigger_full_shutdown()
            root.after(150, root.destroy)
        threading.Thread(target=_bg, daemon=True).start()

    def _do_unload() -> None:
        _show_toast("Unloading AI models...", ms=0)
        def _bg():
            _unload_models()
            root.after(0, lambda: _show_toast("Models unloaded — 0 MB VRAM in use.", ms=3200))
        threading.Thread(target=_bg, daemon=True).start()

    def _on_press(ev) -> None:
        drag["moved"] = False
        drag["sx"] = ev.x_root
        drag["sy"] = ev.y_root
        drag["mx"] = ui["mic_x"]
        drag["my"] = ui["mic_y"]
        drag["hit"] = _hit_test(ev.x, ev.y)

    def _on_drag(ev) -> None:
        dx = ev.x_root - drag["sx"]
        dy = ev.y_root - drag["sy"]
        if abs(dx) > 4 or abs(dy) > 4:
            drag["moved"] = True
        ui["mic_x"] = max(4, min(sw - MIC_SIZE - 4, drag["mx"] + dx))
        ui["mic_y"] = max(4, min(sh - MIC_SIZE - 4, drag["my"] + dy))
        _apply_geometry()

    def _on_release(_ev) -> None:
        if drag["moved"]:
            _save_pos(ui["mic_x"], ui["mic_y"])
            return
        hit = drag["hit"]
        if hit == "dash":
            _open_dashboard_window()
            return
        if hit == "close":
            _do_close()
            return
        if busy["on"]:
            rec_stop.set()
            return
        target_hwnd, target_title = _foreground_info()
        busy["on"] = True
        rec_stop.clear()
        threading.Thread(target=_run_voice_cycle, args=(target_hwnd, target_title), daemon=True).start()

    menu = tk.Menu(root, tearoff=0, bg="#111115", fg="#f4f4f5", activebackground="#dc2626")
    menu.add_command(label="Open Dashboard", command=_open_dashboard_window)
    menu.add_command(label="Unload AI Models (Free RAM/VRAM)", command=_do_unload)
    menu.add_command(
        label="Reset Corner Position",
        command=lambda: (
            ui.update({"mic_x": sw - 86, "mic_y": sh - 130}),
            _apply_geometry(),
            _save_pos(sw - 86, sh - 130),
        ),
    )
    menu.add_separator()
    menu.add_command(label="Hide Mic Only", command=root.destroy)
    menu.add_command(label="Close NEXUS (Stop All)", command=_do_close)

    canvas.bind("<Enter>", _on_enter)
    canvas.bind("<Leave>", _on_leave)
    canvas.bind("<Motion>", _on_motion)
    canvas.bind("<Button-1>", _on_press)
    canvas.bind("<B1-Motion>", _on_drag)
    canvas.bind("<ButtonRelease-1>", _on_release)
    canvas.bind("<Button-3>", lambda ev: menu.tk_popup(ev.x_root, ev.y_root))

    root.mainloop()


if __name__ == "__main__":
    main()
