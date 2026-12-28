from __future__ import annotations

"""
NEXUS DesktopUIEngine — Compact Windows UI Automation tree + OS utilities (0 MB VRAM).

Mirrors the `windows-mcp` pattern using already-installed `pywinauto`:
- Serializes any active Windows app into a compact ref-indexed text tree (`u1`, `u2`, ...).
- Executes click, safe text typing (15 ms Win11 Notepad fix), allowlisted hotkeys,
  scroll, window management, media/volume keys, screenshots, local clock, and `agy.exe`.
- Enforces elevation blocking, focus guards, and password-field protection.
"""

import ctypes
import shutil
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.core.vault import VaultManager
from app.desktop.app_agent import SAFE_HOTKEY_MAP, _find_window_by_keyword, _focus_hwnd
from app.desktop.capture import is_hwnd_elevated, list_native_windows
from app.live.local_actions import SAFE_APPS, _find_start_menu_app, _launch_app, _launch_shortcut

_UIA_CONTROL_TYPES = frozenset({
    "Button", "Edit", "ComboBox", "TabItem", "MenuItem",
    "Hyperlink", "CheckBox", "RadioButton", "ListItem",
})

_PROTECTED_WINDOW_TOKENS = ("nexus —", "task manager", "windows security", "uac")

_MEDIA_VK_MAP = {
    "volume_up": 0xAF,
    "volume_down": 0xAE,
    "mute": 0xAD,
    "play_pause": 0xB3,
    "next_track": 0xB0,
    "prev_track": 0xB1,
}


def serialize_uia_controls(
    raw_items: List[Tuple[str, str, Any]],
    max_elements: int = 60,
) -> Tuple[str, Dict[str, Dict[str, Any]]]:
    """Build compact `[u1] Button "Save"` text and ref lookup map."""
    refs: Dict[str, Dict[str, Any]] = {}
    lines: List[str] = []
    seen: set[Tuple[str, str]] = set()
    idx = 0

    for ctype, name, ctrl in raw_items:
        clean_name = (name or "").strip()[:60]
        if ctype not in _UIA_CONTROL_TYPES:
            continue
        if not clean_name and ctype != "Edit":
            continue
        key = (ctype, clean_name.lower())
        if key in seen:
            continue
        seen.add(key)
        idx += 1
        ref_id = f"u{idx}"
        refs[ref_id] = {"control_type": ctype, "name": clean_name, "ctrl": ctrl}
        lines.append(f"[{ref_id}] {ctype}" + (f' "{clean_name}"' if clean_name else ""))
        if idx >= max_elements:
            break

    return "\n".join(lines), refs


def _send_media_vk(vk: int, repeat: int = 1) -> None:
    if sys.platform != "win32":
        raise RuntimeError("Media keys are only supported on Windows.")
    from app.desktop.win_input import INPUT, INPUT_KEYBOARD, KEYBDINPUT, KEYEVENTF_KEYUP, NEXUS_INPUT_MARKER, _INPUT_UNION, _send_inputs

    for _ in range(max(1, min(10, repeat))):
        down = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)))
        up = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)))
        _send_inputs(down, up)
        time.sleep(0.02)


class DesktopUIEngine:
    def __init__(self, vault: VaultManager) -> None:
        self.vault = vault
        self._refs: Dict[str, Dict[str, Any]] = {}
        self._last_hwnd: Optional[int] = None

    def ui_snapshot(self, hwnd: Optional[int] = None, max_elements: int = 60) -> Dict[str, Any]:
        if sys.platform != "win32":
            return {"ok": False, "error": "Windows UI Automation is only available on Windows."}
        target_hwnd = hwnd or int(ctypes.windll.user32.GetForegroundWindow())
        if not target_hwnd:
            return {"ok": False, "error": "No active window found."}
        if is_hwnd_elevated(int(target_hwnd)):
            return {"ok": False, "blocked": True, "error": "Refusing to inspect elevated/admin window."}
        try:
            from pywinauto import Application  # type: ignore

            app = Application(backend="uia").connect(handle=int(target_hwnd))
            win = app.window(handle=int(target_hwnd))
            title = (win.window_text() or "")[:100]
            raw_items: List[Tuple[str, str, Any]] = []
            for ctrl in win.descendants()[:140]:
                try:
                    ctype = ctrl.element_info.control_type or ""
                    name = ctrl.window_text() or ""
                    raw_items.append((ctype, name, ctrl))
                except Exception:
                    continue
            text, refs = serialize_uia_controls(raw_items, max_elements=max_elements)
            self._refs = refs
            self._last_hwnd = int(target_hwnd)
            return {
                "ok": True,
                "hwnd": int(target_hwnd),
                "title": title,
                "control_count": len(refs),
                "snapshot": text or "(no labeled interactive controls)",
            }
        except Exception as exc:
            return {"ok": False, "error": f"UI snapshot error: {str(exc)[:200]}"}

    def ui_act(
        self,
        action: str,
        *,
        ref: Optional[str] = None,
        text: Optional[str] = None,
        keys: Optional[List[str]] = None,
        delta: int = 0,
        hwnd: Optional[int] = None,
        x1: Optional[int] = None,
        y1: Optional[int] = None,
        x2: Optional[int] = None,
        y2: Optional[int] = None,
    ) -> Dict[str, Any]:
        if sys.platform != "win32":
            return {"ok": False, "error": "Desktop actions are only supported on Windows."}
        act = (action or "").strip().lower()
        target_hwnd = hwnd or self._last_hwnd or int(ctypes.windll.user32.GetForegroundWindow())
        if not target_hwnd:
            return {"ok": False, "error": "No target window focused."}
        if is_hwnd_elevated(int(target_hwnd)):
            return {"ok": False, "blocked": True, "error": "Refusing to send input to an elevated/admin window."}

        if act == "click":
            entry = self._refs.get(ref or "")
            if not entry:
                return {"ok": False, "error": f"Unknown UI ref '{ref}'. Call ui_snapshot first."}
            if "password" in (entry.get("name") or "").lower():
                return {"ok": False, "blocked": True, "error": "Blocked interaction with password control."}
            ctrl = entry["ctrl"]
            try:
                ctrl.invoke()
            except Exception:
                ctrl.click_input()
            return {"ok": True, "message": f"Clicked '{entry['name']}' ({entry['control_type']})."}

        if act == "type_text":
            txt = str(text or "")
            if not txt or len(txt) > 500:
                return {"ok": False, "error": "Text length must be between 1 and 500 characters."}
            if ref and ref in self._refs:
                entry = self._refs[ref]
                if "password" in (entry.get("name") or "").lower():
                    return {"ok": False, "blocked": True, "error": "Blocked typing into password control."}
                try:
                    entry["ctrl"].set_focus()
                except Exception:
                    pass
            _focus_hwnd(int(target_hwnd))
            time.sleep(0.15)
            from app.desktop.win_input import send_unicode_text

            count = send_unicode_text(txt, expected_hwnd=int(target_hwnd))
            return {"ok": True, "message": f"Typed {count} characters."}

        if act == "hotkey":
            if not keys:
                return {"ok": False, "error": "keys list is required."}
            norm_list = [str(k).strip().lower() for k in keys if str(k).strip()]
            joined = "+".join(norm_list)
            mapped = SAFE_HOTKEY_MAP.get(joined)
            if mapped is None:
                if norm_list in list(SAFE_HOTKEY_MAP.values()):
                    mapped = norm_list
                else:
                    return {"ok": False, "blocked": True, "error": f"Hotkey '{joined}' is not in the safe allowlist."}
            _focus_hwnd(int(target_hwnd))
            time.sleep(0.08)
            from app.desktop.win_input import send_hotkey

            send_hotkey(mapped, expected_hwnd=int(target_hwnd))
            return {"ok": True, "message": f"Pressed hotkey: {'+'.join(mapped)}"}

        if act == "scroll":
            amt = max(-10, min(10, int(delta or -4)))
            if amt == 0:
                amt = -4
            _focus_hwnd(int(target_hwnd))
            from app.desktop.win_input import send_scroll

            send_scroll(amt, expected_hwnd=int(target_hwnd))
            return {"ok": True, "message": f"Scrolled ({amt})."}

        if act == "drag":
            if None in (x1, y1, x2, y2):
                return {"ok": False, "error": "x1, y1, x2, and y2 coordinates are required for drag."}
            _focus_hwnd(int(target_hwnd))
            time.sleep(0.08)
            from app.desktop.win_input import send_drag

            send_drag(int(x1), int(y1), int(x2), int(y2), expected_hwnd=int(target_hwnd))
            return {"ok": True, "message": f"Dragged from ({x1},{y1}) to ({x2},{y2})."}

        return {"ok": False, "error": f"Unsupported UI action: '{act}'."}

    def window_manage(self, action: str, title_query: str = "") -> Dict[str, Any]:
        act = (action or "").strip().lower()
        if act == "list":
            return {"ok": True, "windows": list_native_windows()}
        if sys.platform != "win32":
            return {"ok": False, "error": "Window management is only supported on Windows."}

        user32 = ctypes.windll.user32
        hwnd = _find_window_by_keyword(title_query) if title_query else int(user32.GetForegroundWindow())
        if not hwnd:
            return {"ok": False, "error": f"No visible window matching '{title_query}'."}
        if is_hwnd_elevated(int(hwnd)):
            return {"ok": False, "blocked": True, "error": "Refusing to modify an elevated/admin window."}

        length = user32.GetWindowTextLengthW(hwnd)
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        title = buf.value or ""
        if act == "close" and any(tok in title.lower() for tok in _PROTECTED_WINDOW_TOKENS):
            return {"ok": False, "blocked": True, "error": f"Refusing to close protected window '{title}'."}

        if act == "focus":
            _focus_hwnd(int(hwnd))
        elif act == "minimize":
            user32.ShowWindow(hwnd, 6)  # SW_MINIMIZE
        elif act == "maximize":
            user32.ShowWindow(hwnd, 3)  # SW_MAXIMIZE
        elif act == "restore":
            user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        elif act == "close":
            user32.PostMessageW(hwnd, 0x0010, 0, 0)  # WM_CLOSE
        else:
            return {"ok": False, "error": f"Unsupported window action: '{act}'."}
        return {"ok": True, "action": act, "title": title[:80]}

    def app_launch(self, name: str) -> Dict[str, Any]:
        low = (name or "").strip().lower()
        if not low:
            return {"ok": False, "error": "App name is required."}
        if low in SAFE_APPS:
            res = _launch_app(low)
            return {"ok": bool(res.get("executed")), "message": f"Launched {name}." if res.get("executed") else res.get("error", "")}
        sm = _find_start_menu_app(low)
        if sm is not None:
            label, lnk_path = sm
            res = _launch_shortcut(lnk_path, label)
            return {"ok": bool(res.get("executed")), "message": f"Opened {label}." if res.get("executed") else res.get("error", "")}
        return {"ok": False, "error": f"App '{name}' not found in safe allowlist or Start Menu."}

    def system_media(self, action: str) -> Dict[str, Any]:
        act = (action or "").strip().lower()
        if act == "screenshot":
            if sys.platform != "win32":
                return {"ok": False, "error": "Screenshot capture is only supported on Windows."}
            try:
                from PIL import ImageGrab

                out_dir = self.vault.desktop_artifacts_dir
                out_dir.mkdir(parents=True, exist_ok=True)
                out_path = out_dir / f"shot_{int(time.time())}.png"
                img = ImageGrab.grab()
                img.save(out_path)
                return {"ok": True, "path": str(out_path), "message": f"Saved screenshot to {out_path.name}."}
            except Exception as exc:
                return {"ok": False, "error": f"Screenshot failed: {exc}"}

        vk = _MEDIA_VK_MAP.get(act)
        if vk is None:
            return {"ok": False, "error": f"Unsupported media action '{act}'. Allowed: {', '.join([*_MEDIA_VK_MAP.keys(), 'screenshot'])}"}
        repeat = 3 if act in {"volume_up", "volume_down"} else 1
        try:
            _send_media_vk(vk, repeat=repeat)
            return {"ok": True, "message": f"Executed {act.replace('_', ' ')}."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}

    def get_datetime(self) -> Dict[str, Any]:
        now = datetime.now().astimezone()
        return {
            "ok": True,
            "iso": now.isoformat(),
            "date": now.strftime("%A, %B %d, %Y"),
            "time": now.strftime("%I:%M %p"),
            "timezone": now.tzname() or "local",
            "message": now.strftime("It is %I:%M %p on %A, %B %d, %Y."),
        }

    def run_antigravity(self, prompt: str) -> Dict[str, Any]:
        agy_bin = shutil.which("agy")
        if not agy_bin:
            return {"ok": False, "error": "agy.exe CLI not found on PATH."}
        try:
            proc = subprocess.run(
                [agy_bin, "-p", str(prompt or ""), "--output-format", "text"],
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            out = (proc.stdout or proc.stderr or "").strip()[:1200]
            return {"ok": proc.returncode == 0, "message": out or f"Exited with code {proc.returncode}."}
        except Exception as exc:
            return {"ok": False, "error": str(exc)}
