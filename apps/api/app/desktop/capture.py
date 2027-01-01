from __future__ import annotations

import base64
import io
import platform
import sys
from typing import Any, Dict, List, Optional, Tuple
from PIL import Image, ImageDraw, ImageFont

from app.core.security import compute_bytes_sha256


def render_practice_window_image(field_text: str = "", save_count: int = 0) -> Tuple[bytes, Dict[str, Any]]:
    """Render an offline synthetic image of the built-in NEXUS Practice Window (PDF Page 2 & 8)."""
    w, h = 640, 360
    img = Image.new("RGB", (w, h), (15, 23, 42))
    draw = ImageDraw.Draw(img)

    # Window border & title bar
    draw.rectangle([0, 0, w - 1, h - 1], outline=(71, 85, 105), width=2)
    draw.rectangle([0, 0, w, 40], fill=(30, 41, 59))
    draw.text((16, 12), "NEXUS Practice Window (Local Safe Sandbox)", fill=(226, 232, 240))

    # Label + blank text field
    draw.text((40, 90), "Practice field (leave Save untouched):", fill=(148, 163, 184))
    draw.rectangle([40, 120, 600, 175], fill=(255, 255, 255), outline=(99, 102, 241), width=3)
    if field_text:
        draw.text((54, 138), field_text[:80], fill=(15, 23, 42))
    else:
        draw.text((54, 138), "(empty field — click here to focus)", fill=(148, 163, 184))

    # Local Save button (must stay untouched during Page 8 test)
    draw.rectangle([40, 220, 180, 268], fill=(51, 65, 85), outline=(100, 116, 139), width=2)
    draw.text((88, 236), "Save", fill=(226, 232, 240))
    draw.text((200, 236), f"Save clicks: {save_count}", fill=(148, 163, 184))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    meta = {
        "hwnd": "practice://window",
        "title": "NEXUS Practice Window",
        "width": w,
        "height": h,
        "dpi_scale": 1.0,
        "monitor_origin": [0, 0],
        "crop_rect": {"left": 0, "top": 0, "width": w, "height": h},
        "frame_sha256": compute_bytes_sha256(raw),
        "is_elevated": False,
        "is_focused": True,
        "capture_method": "nexus_practice_sandbox",
    }
    return raw, meta


def apply_crop_and_masks(
    image_bytes: bytes,
    crop_rect: Optional[Dict[str, int]] = None,
    masks: Optional[List[Dict[str, float]]] = None,
) -> Tuple[bytes, Dict[str, int]]:
    """Locally crop the outgoing frame and blackout masked private regions before any LLM upload."""
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    w, h = img.size
    applied = {"left": 0, "top": 0, "width": w, "height": h}

    if crop_rect:
        left = max(0, min(w - 1, int(crop_rect.get("left", 0))))
        top = max(0, min(h - 1, int(crop_rect.get("top", 0))))
        cw = max(1, min(w - left, int(crop_rect.get("width", w - left))))
        ch = max(1, min(h - top, int(crop_rect.get("height", h - top))))
        img = img.crop((left, top, left + cw, top + ch))
        applied = {"left": left, "top": top, "width": cw, "height": ch}

    if masks:
        draw = ImageDraw.Draw(img)
        mw, mh = img.size
        for m in masks:
            x0 = max(0, min(mw, int(float(m.get("x", 0.0)) * mw)))
            y0 = max(0, min(mh, int(float(m.get("y", 0.0)) * mh)))
            x1 = max(0, min(mw, int((float(m.get("x", 0.0)) + float(m.get("w", 0.0))) * mw)))
            y1 = max(0, min(mh, int((float(m.get("y", 0.0)) + float(m.get("h", 0.0))) * mh)))
            if x1 > x0 and y1 > y0:
                draw.rectangle([x0, y0, x1, y1], fill=(0, 0, 0))

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), applied


def is_blank_image(image_bytes: bytes) -> bool:
    """Reject blank/all-black/all-white captures (PDF Item 12 & 18)."""
    img = Image.open(io.BytesIO(image_bytes)).convert("L")
    extrema = img.getextrema()
    return extrema[0] == extrema[1]


def encode_frame_jpeg(image_bytes: bytes, max_width: int = 1280, quality: int = 70) -> bytes:
    """Resize and compress a captured frame to JPEG for low-latency Gemini 4 Live streaming."""
    img = Image.open(io.BytesIO(image_bytes)).convert("RGB")
    if img.width > max_width:
        img.thumbnail((max_width, max_width), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def capture_window_jpeg(
    hwnd: str,
    *,
    practice_renderer=None,
    max_width: int = 1280,
    quality: int = 70,
) -> Tuple[bytes, Dict[str, Any]]:
    """Capture a single window client area and return JPEG bytes + metadata."""
    if hwnd == "practice://window" and practice_renderer is not None:
        raw, meta = practice_renderer()
    else:
        raw, meta = capture_window_client_area(hwnd)
    jpg = encode_frame_jpeg(raw, max_width=max_width, quality=quality)
    meta["mime_type"] = "image/jpeg"
    meta["frame_sha256"] = compute_bytes_sha256(jpg)
    return jpg, meta


def is_hwnd_elevated(hwnd: int) -> bool:
    """Check whether the process owning `hwnd` is running elevated (admin integrity)."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        pid = wintypes.DWORD(0)
        ctypes.windll.user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
        if not pid.value:
            return False
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        TOKEN_QUERY = 0x0008
        TokenElevation = 20

        proc = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not proc:
            return False
        token = wintypes.HANDLE()
        try:
            if not ctypes.windll.advapi32.OpenProcessToken(proc, TOKEN_QUERY, ctypes.byref(token)):
                return False
            try:
                elev = wintypes.DWORD(0)
                ret_len = wintypes.DWORD(0)
                if ctypes.windll.advapi32.GetTokenInformation(
                    token, TokenElevation, ctypes.byref(elev), ctypes.sizeof(elev), ctypes.byref(ret_len)
                ):
                    return bool(elev.value)
            finally:
                ctypes.windll.kernel32.CloseHandle(token)
        finally:
            ctypes.windll.kernel32.CloseHandle(proc)
    except Exception:
        pass
    return False


def list_native_windows() -> List[Dict[str, Any]]:
    """List visible ordinary desktop windows on Windows (always includes NEXUS Practice Window)."""
    windows: List[Dict[str, Any]] = [
        {
            "hwnd": "practice://window",
            "title": "NEXUS Practice Window (Built-in Sandbox)",
            "process": "nexus-practice",
            "is_practice": True,
            "is_elevated": False,
        }
    ]
    if sys.platform != "win32":
        return windows

    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length == 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title or title.lower() in {"program manager", "settings"}:
                return True
            windows.append(
                {
                    "hwnd": str(int(hwnd)),
                    "title": title[:120],
                    "process": "win32",
                    "is_practice": False,
                    "is_elevated": is_hwnd_elevated(int(hwnd)),
                }
            )
            return True

        user32.EnumWindows(EnumWindowsProc(callback), 0)
    except Exception:
        pass
    return windows[:40]


def image_bytes_to_data_url(image_bytes: bytes) -> str:
    return "data:image/png;base64," + base64.b64encode(image_bytes).decode("ascii")


def capture_window_client_area(hwnd: str) -> Tuple[bytes, Dict[str, Any]]:
    """Capture ONLY the selected window's client area via PrintWindow (no full-desktop fallback)."""
    if hwnd == "practice://window":
        raise ValueError("Use practice state renderer for practice://window.")
    if sys.platform != "win32":
        raise RuntimeError(f"Native PrintWindow capture is only available on Windows (current: {platform.system()}).")

    try:
        import win32gui  # type: ignore
        import win32ui  # type: ignore
        import ctypes
    except ImportError as exc:
        raise RuntimeError(
            "pywin32 is required for live Windows PrintWindow client-area capture. "
            "Use the built-in Practice Window or install pywin32 in apps/api/.venv."
        ) from exc

    handle = int(hwnd)
    if not win32gui.IsWindow(handle):
        raise ValueError("Selected window handle is no longer valid.")

    left, top, right, bottom = win32gui.GetClientRect(handle)
    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        raise ValueError("Selected window has empty/minimized client area.")

    origin_x, origin_y = win32gui.ClientToScreen(handle, (0, 0))
    hwnd_dc = win32gui.GetWindowDC(handle)
    mfc_dc = None
    save_dc = None
    bitmap = None
    try:
        mfc_dc = win32ui.CreateDCFromHandle(hwnd_dc)
        save_dc = mfc_dc.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(mfc_dc, width, height)
        save_dc.SelectObject(bitmap)

        # PW_CLIENTONLY (1) | PW_RENDERFULLCONTENT (2) = 3
        res = ctypes.windll.user32.PrintWindow(handle, save_dc.GetSafeHdc(), 3)
        if res != 1:
            raise RuntimeError("PrintWindow failed to capture the selected window (blank or protected window).")

        bmpinfo = bitmap.GetInfo()
        bmpstr = bitmap.GetBitmapBits(True)
        img = Image.frombuffer("RGB", (bmpinfo["bmWidth"], bmpinfo["bmHeight"]), bmpstr, "raw", "BGRX", 0, 1)
    finally:
        if bitmap is not None:
            try:
                win32gui.DeleteObject(bitmap.GetHandle())
            except Exception:
                pass
        if save_dc is not None:
            try:
                save_dc.DeleteDC()
            except Exception:
                pass
        if mfc_dc is not None:
            try:
                mfc_dc.DeleteDC()
            except Exception:
                pass
        try:
            win32gui.ReleaseDC(handle, hwnd_dc)
        except Exception:
            pass

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    raw = buf.getvalue()
    if is_blank_image(raw):
        raise RuntimeError("Captured window frame is blank/black; refusing to send to Gemini.")

    dpi_scale = 1.0
    try:
        dpi = ctypes.windll.user32.GetDpiForWindow(handle)
        if dpi > 0:
            dpi_scale = round(dpi / 96.0, 2)
    except Exception:
        pass

    fg_hwnd = str(int(win32gui.GetForegroundWindow()))
    meta = {
        "hwnd": hwnd,
        "title": win32gui.GetWindowText(handle)[:120],
        "width": width,
        "height": height,
        "dpi_scale": dpi_scale,
        "monitor_origin": [origin_x, origin_y],
        "crop_rect": {"left": 0, "top": 0, "width": width, "height": height},
        "frame_sha256": compute_bytes_sha256(raw),
        "is_elevated": is_hwnd_elevated(handle),
        "is_focused": fg_hwnd == hwnd,
        "capture_method": "win32_printwindow_clientonly",
    }
    return raw, meta
