from __future__ import annotations

"""
NEXUS Native In-App Task Executor (100% Local, 0 MB Extra VRAM).

Routes tasks INSIDE desktop apps without brittle pixel-guessing:
1. Antigravity tasks -> dispatches via local `agy.exe` CLI.
2. Native Windows UI Automation (pywinauto UIA backend) -> inspects controls &
   clicks real buttons/menus by accessible name inside `active_hwnd`.
3. Safe SendInput actions (win_input.py) -> types text (15 ms Win11 Notepad fix),
   sends allowlisted hotkeys (Ctrl+S/C/V/A/Z, Enter, Tab, Esc), and scrolls.
"""

import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional

SAFE_HOTKEY_MAP: Dict[str, List[str]] = {
    "save": ["ctrl", "s"],
    "ctrl+s": ["ctrl", "s"],
    "select all": ["ctrl", "a"],
    "ctrl+a": ["ctrl", "a"],
    "copy": ["ctrl", "c"],
    "ctrl+c": ["ctrl", "c"],
    "paste": ["ctrl", "v"],
    "ctrl+v": ["ctrl", "v"],
    "undo": ["ctrl", "z"],
    "ctrl+z": ["ctrl", "z"],
    "new tab": ["ctrl", "t"],
    "ctrl+t": ["ctrl", "t"],
    "close tab": ["ctrl", "w"],
    "ctrl+w": ["ctrl", "w"],
    "find": ["ctrl", "f"],
    "ctrl+f": ["ctrl", "f"],
    "enter": ["enter"],
    "tab": ["tab"],
    "escape": ["esc"],
    "esc": ["esc"],
}


def parse_in_app_command(command: str) -> Optional[Dict[str, Any]]:
    """Detect structured in-app actions targeting either the active window or a named app."""
    text = (command or "").strip()
    low = text.lower()
    if not low:
        return None

    # 1. Antigravity CLI task: "in antigravity <prompt>" / "ask antigravity to <prompt>"
    agy_m = re.match(r"^(?:in|with|ask|tell)\s+antigravity\s*(?:to|,|:)?\s+(.+)$", text, flags=re.IGNORECASE)
    if agy_m:
        task_prompt = agy_m.group(1).strip()
        if task_prompt:
            return {"kind": "agy_task", "prompt": task_prompt}

    # 2. Type text into named app ("in notepad type hello world") or active window ("type hello world")
    type_named = re.match(
        r"^(?:open|in)\s+(notepad|word|vscode|vs code|this app|current window)\s*(?:and|,|:)?\s*(?:type|write)\s+(.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if type_named:
        target = type_named.group(1).lower().strip()
        content = type_named.group(2).strip().strip('"\'')
        return {"kind": "type_text", "target": target, "text": content}

    type_active = re.match(r"^(?:type|write)\s+(?:text\s+)?(.+)$", text, flags=re.IGNORECASE)
    if type_active and not any(w in low for w in ("essay", "email", "resume", "letter", "poem", "story", "summary", "code for")):
        return {"kind": "type_text", "target": "active", "text": type_active.group(1).strip().strip('"\'')}

    # 3. Click named button/control via Windows UI Automation
    click_m = re.match(r"^click\s+(?:the\s+|on\s+)?(.+?)(?:\s+button|\s+menu|\s+tab)?$", text, flags=re.IGNORECASE)
    if click_m and "practice" not in low:
        label = click_m.group(1).strip(" .,'\"")
        if label and len(label) <= 60:
            return {"kind": "uia_click", "label": label}

    # 4. Safe allowlisted hotkey ("press ctrl+s" / "save file" / "copy that" / "paste")
    hk_m = re.match(r"^(?:press|hit)\s+([a-z0-9+ ]+)$", low)
    if hk_m:
        key_phrase = hk_m.group(1).strip()
        if key_phrase in SAFE_HOTKEY_MAP:
            return {"kind": "hotkey", "keys": SAFE_HOTKEY_MAP[key_phrase], "label": key_phrase}
    if low in {"save", "save file", "press enter", "scroll down", "scroll up"}:
        if low.startswith("scroll"):
            return {"kind": "scroll", "delta": -4 if "down" in low else 4}
        return {"kind": "hotkey", "keys": SAFE_HOTKEY_MAP["save" if "save" in low else "enter"], "label": low}

    # 5. Inspect controls inside the active window
    if any(p in low for p in ("list buttons", "inspect window", "what buttons", "controls in this app")):
        return {"kind": "uia_inspect"}

    return None


def _focus_hwnd(hwnd: int) -> None:
    if sys.platform != "win32" or not hwnd:
        return
    import ctypes

    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)


def _find_window_by_keyword(keyword: str) -> Optional[int]:
    if sys.platform != "win32":
        return None
    import win32gui  # type: ignore

    kw = keyword.lower().strip()
    found: Optional[int] = None

    def _enum(hwnd: int, _extra) -> bool:
        nonlocal found
        if not win32gui.IsWindowVisible(hwnd):
            return True
        title = (win32gui.GetWindowText(hwnd) or "").lower()
        if kw in title:
            found = hwnd
            return False
        return True

    win32gui.EnumWindows(_enum, None)
    return found


def execute_in_app_command(
    action: Dict[str, Any],
    active_hwnd: Optional[int] = None,
    active_title: str = "",
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Execute a parsed native in-app command safely using agy, pywinauto UIA, or SendInput."""
    kind = action.get("kind")
    if dry_run:
        return {"ok": True, "dry_run": True, "action": action, "message": f"Would run in-app action: {kind}"}

    # 1. Antigravity task via local agy.exe
    if kind == "agy_task":
        agy_bin = shutil.which("agy")
        if not agy_bin:
            return {"ok": False, "message": "agy.exe CLI not found on PATH."}
        prompt = str(action["prompt"])
        try:
            proc = subprocess.run(
                [agy_bin, "-p", prompt, "--output-format", "text"],
                capture_output=True,
                text=True,
                timeout=60,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            out = (proc.stdout or proc.stderr or "").strip()[:1200]
            return {
                "ok": proc.returncode == 0,
                "provider": "agy_cli",
                "message": out or f"Dispatched to Antigravity (exit {proc.returncode}).",
            }
        except Exception as exc:
            return {"ok": False, "message": f"Antigravity dispatch failed: {exc}"}

    if sys.platform != "win32":
        return {"ok": False, "message": "Native UI Automation is only available on Windows."}

    target_hwnd = active_hwnd
    if kind == "type_text":
        target = str(action.get("target") or "active")
        if target == "notepad":
            found = _find_window_by_keyword("notepad")
            if not found:
                subprocess.Popen(["notepad.exe"], close_fds=True)
                import time

                for _ in range(20):
                    time.sleep(0.15)
                    found = _find_window_by_keyword("notepad")
                    if found:
                        break
            target_hwnd = found
        elif target not in {"active", "this app", "current window"}:
            target_hwnd = _find_window_by_keyword(target) or active_hwnd

        if not target_hwnd:
            return {"ok": False, "message": "No target window focused. Click the target app or use the floating Mic button."}
        try:
            from app.desktop.win_input import send_unicode_text

            _focus_hwnd(int(target_hwnd))
            import time

            time.sleep(0.2)
            count = send_unicode_text(str(action["text"]), expected_hwnd=int(target_hwnd))
            return {"ok": True, "provider": "win_input", "message": f"Typed {count} characters into target window."}
        except Exception as exc:
            return {"ok": False, "message": f"Typing failed: {exc}"}

    if kind == "hotkey":
        if not target_hwnd:
            import ctypes

            target_hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        try:
            from app.desktop.win_input import send_hotkey

            _focus_hwnd(int(target_hwnd))
            send_hotkey(list(action["keys"]), expected_hwnd=int(target_hwnd))
            return {"ok": True, "provider": "win_input", "message": f"Pressed hotkey: {action.get('label', action['keys'])}"}
        except Exception as exc:
            return {"ok": False, "message": f"Hotkey failed: {exc}"}

    if kind == "scroll":
        if not target_hwnd:
            import ctypes

            target_hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        try:
            from app.desktop.win_input import send_scroll

            _focus_hwnd(int(target_hwnd))
            send_scroll(int(action["delta"]), expected_hwnd=int(target_hwnd))
            return {"ok": True, "provider": "win_input", "message": "Scrolled active window."}
        except Exception as exc:
            return {"ok": False, "message": f"Scroll failed: {exc}"}

    if kind in {"uia_click", "uia_inspect"}:
        if not target_hwnd:
            return {"ok": False, "message": "No target app window captured. Click inside the app and tap the floating Mic."}
        try:
            from pywinauto import Application  # type: ignore

            app = Application(backend="uia").connect(handle=int(target_hwnd))
            win = app.window(handle=int(target_hwnd))
            if kind == "uia_inspect":
                controls = []
                for ctrl in win.descendants()[:60]:
                    name = (ctrl.window_text() or "").strip()
                    ctype = ctrl.element_info.control_type or ""
                    if name and ctype in {"Button", "MenuItem", "TabItem", "Hyperlink", "Edit"}:
                        controls.append(f"{ctype}:{name[:40]}")
                dedup = list(dict.fromkeys(controls))[:20]
                return {
                    "ok": True,
                    "provider": "pywinauto_uia",
                    "controls": dedup,
                    "message": f"Controls in '{active_title or win.window_text()}': " + (", ".join(dedup) or "none visible"),
                }

            want = str(action["label"]).lower()
            for ctrl in win.descendants():
                name = (ctrl.window_text() or "").strip()
                ctype = ctrl.element_info.control_type or ""
                if ctype in {"Button", "MenuItem", "TabItem", "Hyperlink", "ListItem"} and want in name.lower():
                    try:
                        ctrl.invoke()
                    except Exception:
                        ctrl.click_input()
                    return {"ok": True, "provider": "pywinauto_uia", "message": f"Clicked '{name}' ({ctype})."}
            return {"ok": False, "message": f"No visible control matching '{action['label']}' in that window."}
        except Exception as exc:
            return {"ok": False, "message": f"UI Automation error: {exc}"}

    return {"ok": False, "message": "Unknown in-app action."}
