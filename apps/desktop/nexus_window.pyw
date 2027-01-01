"""
NEXUS Native Desktop Window (WebView2 / pywebview — NOT a browser).

- Runs as a standalone Windows desktop app window with its own AppUserModelID and nexus.ico icon.
- Single-instance mutex (Local\\NEXUS_Desktop_Window): subsequent calls from the floating Mic pill
  or Alt+Space bring the existing native window to the foreground and navigate it to the requested view.
- Stores persistent app data (localStorage preferences) inside personal/webview/ (gitignored).
- Never spawns msedge.exe, chrome.exe, or the user's default browser.
"""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

REPO_ROOT = Path(__file__).resolve().parents[2]
ICON_PATH = Path(__file__).resolve().parent / "nexus.ico"
PROFILE_DIR = REPO_ROOT / "personal" / "webview"
NAV_FILE = REPO_ROOT / "personal" / "voice" / "window_nav.txt"
LOG_FILE = REPO_ROOT / "personal" / "logs" / "launcher.log"

WINDOW_TITLE = "NEXUS — Personal AI Operating System"
APP_USER_MODEL_ID = "NEXUS.PersonalAI.Desktop"
DEFAULT_URL = f"http://127.0.0.1:{os.environ.get('NEXUS_API_PORT', '8000')}/?view=dashboard"

MUTEX_NAME = "Local\\NEXUS_Desktop_Window"
NAV_EVENT_NAME = "Local\\NEXUS_Desktop_Window_Nav"
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
WAIT_OBJECT_0 = 0x00000000
SW_RESTORE = 9


def _log(msg: str) -> None:
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%d %H:%M:%S')}] [window] {msg}\n")
    except Exception:
        pass


def _is_allowed_local_url(url: str) -> bool:
    try:
        parsed = urlparse(url)
        if parsed.scheme not in {"http", "https"}:
            return False
        host = parsed.hostname or ""
        if host in {"127.0.0.1", "localhost"}:
            return True
        # Allow RFC1918 LAN IP strictly for the read-only /mobile remote preview path
        if parsed.path.startswith("/mobile"):
            import ipaddress

            try:
                ip = ipaddress.ip_address(host)
                return bool(ip.is_private and not ip.is_unspecified)
            except ValueError:
                return False
        return False
    except Exception:
        return False


def _sanitize_url(raw: str) -> str:
    url = (raw or "").strip()
    if _is_allowed_local_url(url):
        return url
    return DEFAULT_URL


def _force_repaint(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        # RDW_INVALIDATE | RDW_UPDATENOW | RDW_ALLCHILDREN | RDW_FRAME
        user32.RedrawWindow(wt.HWND(hwnd), None, None, 0x0001 | 0x0100 | 0x0080 | 0x0400)
    except Exception:
        pass


def _focus_existing_window() -> bool:
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        user32.FindWindowW.argtypes = [wt.LPCWSTR, wt.LPCWSTR]
        user32.FindWindowW.restype = wt.HWND
        user32.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        user32.SetForegroundWindow.argtypes = [wt.HWND]
        user32.IsIconic.argtypes = [wt.HWND]
        user32.IsIconic.restype = wt.BOOL

        hwnd = user32.FindWindowW(None, WINDOW_TITLE)
        if not hwnd:
            return False
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, 5)  # SW_SHOW
        user32.SetForegroundWindow(hwnd)
        _force_repaint(int(hwnd))
        return True
    except Exception as exc:
        _log(f"focus_existing_error: {exc}")
        return False


def _signal_existing_instance(url: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        NAV_FILE.parent.mkdir(parents=True, exist_ok=True)
        NAV_FILE.write_text(url, encoding="utf-8")
    except Exception:
        pass
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.OpenEventW.argtypes = [wt.DWORD, wt.BOOL, wt.LPCWSTR]
    k32.OpenEventW.restype = wt.HANDLE
    k32.SetEvent.argtypes = [wt.HANDLE]
    k32.CloseHandle.argtypes = [wt.HANDLE]
    h = k32.OpenEventW(EVENT_MODIFY_STATE, False, NAV_EVENT_NAME)
    signaled = False
    if h:
        try:
            signaled = bool(k32.SetEvent(h))
        finally:
            k32.CloseHandle(h)
    focused = _focus_existing_window()
    return signaled or focused


def main() -> None:
    url = _sanitize_url(sys.argv[1] if len(sys.argv) > 1 else DEFAULT_URL)

    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
        except Exception:
            pass
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateMutexW.argtypes = [wt.LPVOID, wt.BOOL, wt.LPCWSTR]
        k32.CreateMutexW.restype = wt.HANDLE
        k32.CreateEventW.argtypes = [wt.LPVOID, wt.BOOL, wt.BOOL, wt.LPCWSTR]
        k32.CreateEventW.restype = wt.HANDLE
        k32.WaitForSingleObject.argtypes = [wt.HANDLE, wt.DWORD]
        k32.WaitForSingleObject.restype = wt.DWORD
        k32.CloseHandle.argtypes = [wt.HANDLE]

        mutex = k32.CreateMutexW(None, False, MUTEX_NAME)
        if mutex and ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            k32.CloseHandle(mutex)
            _log(f"focusing_existing_window url={url}")
            _signal_existing_instance(url)
            return
        nav_event = k32.CreateEventW(None, False, False, NAV_EVENT_NAME)
    else:
        k32 = None
        mutex = None
        nav_event = None

    if sys.platform == "win32":
        # Prevent WebView2 dual-GPU black swapchain & keep 0 MB GPU VRAM reserved for NEXUS models.
        # CalculateNativeWinOcclusion disable prevents black frames when restored via Alt+Space.
        os.environ.setdefault(
            "WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS",
            "--disable-gpu-compositing --disable-features=CalculateNativeWinOcclusion,ElasticOverscroll",
        )

    import json as _json
    import urllib.request as _urllib_req
    import webview  # type: ignore

    def _wait_backend(timeout_sec: float = 10.0) -> bool:
        parsed = urlparse(url)
        health = f"{parsed.scheme}://{parsed.netloc}/api/health"
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline:
            try:
                with _urllib_req.urlopen(health, timeout=1.5) as r:
                    if r.status == 200:
                        return True
            except Exception:
                time.sleep(0.25)
        return False

    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    stop_event = threading.Event()
    _wait_backend(timeout_sec=10.0)
    _log(f"opening_native_window url={url}")

    window = webview.create_window(
        WINDOW_TITLE,
        url=url,
        width=1220,
        height=820,
        min_size=(900, 620),
        background_color="#070709",
        text_select=True,
        confirm_close=False,
    )

    def _nav_watcher() -> None:
        while not stop_event.is_set():
            if sys.platform == "win32" and k32 is not None and nav_event:
                rc = k32.WaitForSingleObject(nav_event, 500)
                if stop_event.is_set():
                    break
                if rc != WAIT_OBJECT_0:
                    continue
            else:
                if stop_event.wait(0.5):
                    break
                continue
            try:
                target = _sanitize_url(NAV_FILE.read_text(encoding="utf-8")) if NAV_FILE.exists() else DEFAULT_URL
                _log(f"navigate_existing_window url={target}")
                try:
                    window.restore()
                except Exception:
                    pass
                _focus_existing_window()
                # Prefer instant in-app SPA view switch over full reload (avoids WebView2 blank flashes!)
                switched = False
                try:
                    cur = str(window.get_current_url() or "")
                    tp = urlparse(target)
                    cp = urlparse(cur)
                    if cp.netloc and cp.netloc == tp.netloc and not tp.path.startswith("/mobile") and not cp.path.startswith("/mobile"):
                        qs = f"?{tp.query}" if tp.query else ""
                        js = (
                            f"(() => {{ if (window.__NEXUS_APP_READY) {{ "
                            f"window.history.replaceState(null, '', {_json.dumps(tp.path + qs)}); "
                            f"window.dispatchEvent(new CustomEvent('nexus:navigate', {{ detail: {{ search: {_json.dumps(qs)} }} }})); "
                            f"return true; }} return false; }})()"
                        )
                        switched = bool(window.evaluate_js(js))
                except Exception:
                    switched = False
                if not switched:
                    _wait_backend(timeout_sec=8.0)
                    window.load_url(target)
                _focus_existing_window()
            except Exception as exc:
                _log(f"nav_watcher_error: {exc}")

    threading.Thread(target=_nav_watcher, daemon=True).start()

    try:
        icon_arg = str(ICON_PATH) if ICON_PATH.exists() else None
        webview.start(
            gui="edgechromium" if sys.platform == "win32" else None,
            icon=icon_arg,
            private_mode=False,
            storage_path=str(PROFILE_DIR),
        )
    except Exception as exc:
        _log(f"webview_start_error: {exc}")
        raise
    finally:
        stop_event.set()
        if sys.platform == "win32" and k32 is not None:
            for h in (nav_event, mutex):
                if h:
                    try:
                        k32.CloseHandle(h)
                    except Exception:
                        pass
        _log("native_window_closed")


if __name__ == "__main__":
    try:
        main()
    except Exception as _exc:
        import traceback
        _log(f"fatal_error: {_exc}\n{traceback.format_exc()}")
        raise
