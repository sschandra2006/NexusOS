from __future__ import annotations

"""
Native Windows SendInput driver (normal user privileges only — never elevates).
Supports:
- Single click, double click, right click, drag, vertical scroll
- Clipboard-free Unicode text typing (KEYEVENTF_UNICODE)
- Safe allowlisted hotkey combinations (with reverse-order release)
- Cooperative emergency-stop abort & TakeoverGuard notification
"""

import ctypes
import sys
import time
from ctypes import wintypes
from typing import Callable, List, Optional

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

# Magic tag stamped into dwExtraInfo so low-level hooks / takeover guards can distinguish
# NEXUS's own synthetic SendInput events from real physical human input (lesson from DeskDive).
NEXUS_INPUT_MARKER = 0x4E58_5331  # 'NXS1'

# Win11 Notepad drops or repeats characters under <10 ms VK_PACKET bursts; 15 ms adds safe margin.
WIN11_TYPING_DELAY_SEC = 0.015

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

_VK_MAP = {
    "ctrl": 0x11,
    "control": 0x11,
    "alt": 0x12,
    "shift": 0x10,
    "win": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "escape": 0x1B,
    "esc": 0x1B,
    "tab": 0x09,
    "backspace": 0x08,
    "space": 0x20,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "plus": 0xBB,
    "equal": 0xBB,
    "=": 0xBB,
    "+": 0xBB,
    "minus": 0xBD,
    "-": 0xBD,
    "comma": 0xBC,
    ",": 0xBC,
    "period": 0xBE,
    ".": 0xBE,
    "/": 0xBF,
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", wintypes.DWORD),
        ("union", _INPUT_UNION),
    ]


def _send_inputs(*events: INPUT) -> int:
    arr = (INPUT * len(events))(*events)
    return int(ctypes.windll.user32.SendInput(len(events), arr, ctypes.sizeof(INPUT)))


def _assert_windows_and_focus(expected_hwnd: Optional[int] = None) -> None:
    if sys.platform != "win32":
        raise RuntimeError("Win32 SendInput is only available on Windows.")
    if expected_hwnd is not None:
        fg = int(ctypes.windll.user32.GetForegroundWindow())
        if fg != int(expected_hwnd):
            raise RuntimeError(
                f"Target window lost foreground focus (expected {expected_hwnd}, got {fg}). Input cancelled."
            )


def _to_virtual_abs(x: int, y: int) -> tuple[int, int]:
    user32 = ctypes.windll.user32
    vx = user32.GetSystemMetrics(SM_XVIRTUALSCREEN)
    vy = user32.GetSystemMetrics(SM_YVIRTUALSCREEN)
    vw = max(1, user32.GetSystemMetrics(SM_CXVIRTUALSCREEN) - 1)
    vh = max(1, user32.GetSystemMetrics(SM_CYVIRTUALSCREEN) - 1)
    abs_x = max(0, min(65535, int(round(((x - vx) * 65535) / vw))))
    abs_y = max(0, min(65535, int(round(((y - vy) * 65535) / vh))))
    return abs_x, abs_y


def _mouse_event(dx: int, dy: int, flags: int, mouse_data: int = 0) -> INPUT:
    return INPUT(
        type=INPUT_MOUSE,
        union=_INPUT_UNION(mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=mouse_data, dwFlags=flags, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)),
    )


def send_left_click(x: int, y: int, expected_hwnd: Optional[int] = None, guard=None) -> None:
    _assert_windows_and_focus(expected_hwnd)
    if guard is not None:
        guard.record_ai_move(x, y)
    abs_x, abs_y = _to_virtual_abs(x, y)
    sent = _send_inputs(
        _mouse_event(abs_x, abs_y, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK),
        _mouse_event(0, 0, MOUSEEVENTF_LEFTDOWN),
        _mouse_event(0, 0, MOUSEEVENTF_LEFTUP),
    )
    if sent != 3:
        raise RuntimeError(f"SendInput click only dispatched {sent}/3 events (target may be elevated/UIPI-blocked).")


def send_double_click(x: int, y: int, expected_hwnd: Optional[int] = None, guard=None) -> None:
    send_left_click(x, y, expected_hwnd=expected_hwnd, guard=guard)
    time.sleep(0.06)
    send_left_click(x, y, expected_hwnd=expected_hwnd, guard=guard)


def send_right_click(x: int, y: int, expected_hwnd: Optional[int] = None, guard=None) -> None:
    _assert_windows_and_focus(expected_hwnd)
    if guard is not None:
        guard.record_ai_move(x, y)
    abs_x, abs_y = _to_virtual_abs(x, y)
    sent = _send_inputs(
        _mouse_event(abs_x, abs_y, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK),
        _mouse_event(0, 0, MOUSEEVENTF_RIGHTDOWN),
        _mouse_event(0, 0, MOUSEEVENTF_RIGHTUP),
    )
    if sent != 3:
        raise RuntimeError(f"SendInput right-click only dispatched {sent}/3 events.")


def send_drag(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    steps: int = 12,
    expected_hwnd: Optional[int] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    guard=None,
) -> None:
    _assert_windows_and_focus(expected_hwnd)
    if guard is not None:
        guard.record_ai_move(x1, y1)
    ax1, ay1 = _to_virtual_abs(x1, y1)
    _send_inputs(
        _mouse_event(ax1, ay1, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK),
        _mouse_event(0, 0, MOUSEEVENTF_LEFTDOWN),
    )
    try:
        steps = max(2, min(40, steps))
        for i in range(1, steps + 1):
            if should_abort and should_abort():
                raise RuntimeError("Emergency stop triggered mid-drag; released mouse button.")
            nx = int(round(x1 + (x2 - x1) * (i / steps)))
            ny = int(round(y1 + (y2 - y1) * (i / steps)))
            if guard is not None:
                guard.record_ai_move(nx, ny)
            anx, any_ = _to_virtual_abs(nx, ny)
            _send_inputs(_mouse_event(anx, any_, MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK))
            time.sleep(0.012)
    finally:
        _send_inputs(_mouse_event(0, 0, MOUSEEVENTF_LEFTUP))


def send_hotkey(keys: List[str], expected_hwnd: Optional[int] = None) -> None:
    _assert_windows_and_focus(expected_hwnd)
    vks: List[int] = []
    for k in keys:
        low = k.strip().lower()
        if low in _VK_MAP:
            vks.append(_VK_MAP[low])
        elif len(low) == 1 and low.isalnum():
            vks.append(ord(low.upper()))
        else:
            raise ValueError(f"Unsupported key token: '{k}'")

    pressed: List[int] = []
    try:
        for vk in vks:
            ev = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=0, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)))
            _send_inputs(ev)
            pressed.append(vk)
            time.sleep(0.01)
    finally:
        for vk in reversed(pressed):
            ev = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)))
            _send_inputs(ev)


def send_unicode_text(
    text: str,
    expected_hwnd: Optional[int] = None,
    should_abort: Optional[Callable[[], bool]] = None,
    delay_sec: float = WIN11_TYPING_DELAY_SEC,
) -> int:
    _assert_windows_and_focus(expected_hwnd)
    if len(text) > 500:
        raise ValueError("Refusing to type more than 500 characters in one step.")

    typed = 0
    for ch in text:
        if should_abort and should_abort():
            raise RuntimeError("Emergency stop triggered mid-typing; aborted safely.")
        if expected_hwnd is not None:
            fg = int(ctypes.windll.user32.GetForegroundWindow())
            if fg != int(expected_hwnd):
                raise RuntimeError("Focus changed mid-typing; aborted safely.")

        if ch == "\n":
            vk_return = 0x0D
            ev_down = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk_return, wScan=0, dwFlags=0, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)))
            ev_up = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=vk_return, wScan=0, dwFlags=KEYEVENTF_KEYUP, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)))
            sent = _send_inputs(ev_down, ev_up)
            if sent != 2:
                if sent == 1:
                    _send_inputs(ev_up)
                raise RuntimeError(f"SendInput typing stopped at char {typed} (UIPI/elevated target?).")
        else:
            # Encode UTF-16LE code units so non-BMP characters (emojis) emit valid surrogate pairs instead of overflowing WORD
            utf16 = ch.encode("utf-16-le")
            for i in range(0, len(utf16), 2):
                code_unit = int.from_bytes(utf16[i : i + 2], "little")
                ev_down = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)))
                ev_up = INPUT(type=INPUT_KEYBOARD, union=_INPUT_UNION(ki=KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, time=0, dwExtraInfo=NEXUS_INPUT_MARKER)))
                sent = _send_inputs(ev_down, ev_up)
                if sent != 2:
                    if sent == 1:
                        _send_inputs(ev_up)
                    raise RuntimeError(f"SendInput typing stopped at char {typed} (UIPI/elevated target?).")
        typed += 1
        if delay_sec > 0:
            time.sleep(delay_sec)
    return typed


def send_scroll(delta: int, expected_hwnd: Optional[int] = None) -> None:
    _assert_windows_and_focus(expected_hwnd)
    if delta == 0 or abs(delta) > 10:
        raise ValueError("Scroll delta must be non-zero integer in [-10, 10].")
    wheel = _mouse_event(0, 0, MOUSEEVENTF_WHEEL, ctypes.c_uint32(delta * 120).value)
    sent = _send_inputs(wheel)
    if sent != 1:
        raise RuntimeError(f"SendInput scroll failed ({sent}/1 events).")
