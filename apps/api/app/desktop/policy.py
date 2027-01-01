from __future__ import annotations

import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.security import SENSITIVE_TEXT_KEYWORDS, compute_payload_hash

ALLOWED_ACTIONS = {
    "click",
    "double_click",
    "right_click",
    "drag",
    "type_text",
    "scroll",
    "hotkey",
    "annotate",
    "wait",
    "done",
    "ask_user",
}
INPUT_ACTIONS = {"click", "double_click", "right_click", "drag", "type_text", "scroll", "hotkey"}
MAX_TEXT_LEN = 500
MAX_SCROLL_DELTA = 10

SAFE_HOTKEYS = {
    "ctrl+c",
    "ctrl+v",
    "ctrl+x",
    "ctrl+z",
    "ctrl+y",
    "ctrl+a",
    "ctrl+f",
    "ctrl+s",
    "ctrl+tab",
    "ctrl+shift+tab",
    "alt+tab",
    "enter",
    "escape",
    "esc",
    "tab",
    "backspace",
    "up",
    "down",
    "left",
    "right",
    "home",
    "end",
    "pageup",
    "pagedown",
}

CONFIRM_REQUIRED_KEYWORDS = [
    "submit",
    "send",
    "publish",
    "delete",
    "purchase",
    "pay",
    "checkout",
    "transfer",
    "confirm order",
    "post comment",
]

_EXTRA_BLOCKED = [
    "powershell -enc",
    "cmd /c del",
    "sudo ",
    "regedit",
    "net user",
    "schtasks",
    "disable defender",
]


class DesktopActionContract(BaseModel):
    """Strict single-step JSON response contract (PDF + Skydive parity). Rejects unknown fields."""

    model_config = ConfigDict(extra="forbid")

    action: str
    target: str = Field(min_length=1, max_length=200)
    expected_change: str = Field(min_length=1, max_length=300)
    reason: str = Field(min_length=1, max_length=240)
    x: Optional[float] = None
    y: Optional[float] = None
    to_x: Optional[float] = None
    to_y: Optional[float] = None
    width: Optional[float] = None
    height: Optional[float] = None
    text: Optional[str] = None
    delta: Optional[int] = None
    keys: Optional[List[str]] = None
    label: Optional[str] = None


def locate_rust_policy_binary(configured: str = "") -> Optional[Path]:
    if configured:
        p = Path(configured)
        if p.exists():
            return p
    found = shutil.which("nexus-policy")
    if found:
        return Path(found)
    candidate = Path(__file__).resolve().parents[4] / "crates" / "nexus-policy" / "target" / "release" / "nexus-policy.exe"
    if candidate.exists():
        return candidate
    return None


def locate_rust_desktop_binary() -> Optional[Path]:
    found = shutil.which("nexus-desktop")
    if found:
        return Path(found)
    candidate = Path(__file__).resolve().parents[4] / "crates" / "nexus-desktop" / "target" / "release" / "nexus-desktop.exe"
    if candidate.exists():
        return candidate
    return None


class RustDesktopClient:
    """
    Thread-safe persistent JSON-L client for `crates/nexus-desktop` (Rust).
    Provides sub-millisecond `nexus-policy` verification across all 11 actions,
    atomic `ExecutionEpoch` revocation on Stop/takeover, and `xxh3_64` frame hashing
    without spawning a subprocess per action.
    """

    def __init__(self, binary: Optional[Path] = None) -> None:
        self.binary = binary if binary is not None else locate_rust_desktop_binary()
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self._epoch: int = 1

    @property
    def available(self) -> bool:
        return self.binary is not None and self.binary.exists()

    @property
    def epoch(self) -> int:
        return self._epoch

    def _ensure_proc(self) -> Optional[subprocess.Popen]:
        if not self.available or self.binary is None:
            return None
        if self._proc is None or self._proc.poll() is not None:
            creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            try:
                self._proc = subprocess.Popen(
                    [str(self.binary)],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    text=True,
                    encoding="utf-8",
                    bufsize=1,
                    creationflags=creation,
                )
            except Exception:
                self._proc = None
        return self._proc

    def _call(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        with self._lock:
            for _attempt in range(2):
                proc = self._ensure_proc()
                if proc is None or proc.stdin is None or proc.stdout is None:
                    return None
                try:
                    proc.stdin.write(json.dumps(payload) + "\n")
                    proc.stdin.flush()
                    line = proc.stdout.readline()
                    if not line:
                        self._kill_locked()
                        continue
                    data = json.loads(line.strip())
                    if isinstance(data, dict) and isinstance(data.get("epoch"), int):
                        self._epoch = int(data["epoch"])
                    return data if isinstance(data, dict) else None
                except Exception:
                    self._kill_locked()
            return None

    def _kill_locked(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None:
            try:
                proc.terminate()
            except Exception:
                pass

    def close(self) -> None:
        with self._lock:
            self._kill_locked()

    def revoke_epoch(self) -> Optional[int]:
        res = self._call({"op": "revoke_epoch"})
        return int(res["epoch"]) if (res and isinstance(res.get("epoch"), int)) else None

    def hash_bytes(self, data: bytes) -> Optional[str]:
        res = self._call({"op": "hash_bytes", "data": list(data)})
        return str(res["frame_hash"]) if (res and res.get("frame_hash")) else None

    def verify_action(
        self,
        raw_action: Dict[str, Any],
        *,
        target_is_elevated: bool = False,
        window_focused: bool = True,
        epoch: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        payload: Dict[str, Any] = {
            "op": "verify_action",
            "action": raw_action,
            "target_is_elevated": target_is_elevated,
            "window_focused": window_focused,
        }
        if epoch is not None:
            payload["epoch"] = int(epoch)
        res = self._call(payload)
        if not res or not isinstance(res.get("verdict"), dict):
            return None
        verdict = dict(res["verdict"])
        verdict["engine"] = "rust_nexus_desktop"
        verdict["epoch"] = res.get("epoch", self._epoch)
        return verdict


_DEFAULT_RUST_CLIENT: Optional[RustDesktopClient] = None
_CLIENT_LOCK = threading.Lock()


def get_rust_desktop_client() -> RustDesktopClient:
    global _DEFAULT_RUST_CLIENT
    with _CLIENT_LOCK:
        if _DEFAULT_RUST_CLIENT is None:
            _DEFAULT_RUST_CLIENT = RustDesktopClient()
        return _DEFAULT_RUST_CLIENT


def _normalize_hotkey(keys: List[str]) -> str:
    return "+".join(k.strip().lower() for k in keys if k.strip())


def _is_coord_valid(val: Optional[float]) -> bool:
    return val is not None and 0.0 <= float(val) <= 1.0


def verify_desktop_action(
    raw_action: Dict[str, Any],
    *,
    mode: str = "step_approve",
    target_is_elevated: bool = False,
    window_focused: bool = True,
    rust_binary: Optional[Path] = None,
    rust_client: Optional[RustDesktopClient] = None,
    epoch: Optional[int] = None,
) -> Dict[str, Any]:
    """Validate an AI-proposed action against strict Rattle-inspired requires/ensures contracts."""
    if not isinstance(raw_action, dict):
        return {
            "allowed": False,
            "requires_confirmation": True,
            "reason": "Action must be a single JSON object (multiple actions rejected).",
            "blocked_rule": "single_action_object",
            "payload_sha256": "",
            "engine": "python_contract",
        }

    # Guide mode always forbids OS input actions immediately
    if mode == "guide" and raw_action.get("action") in INPUT_ACTIONS:
        return {
            "allowed": False,
            "requires_confirmation": True,
            "reason": "Guide Mode only allows visual annotations and voice guidance (no OS input).",
            "blocked_rule": "guide_mode_no_input",
            "payload_sha256": compute_payload_hash(raw_action),
            "engine": "python_contract",
        }

    # 1. Prefer persistent Rust `nexus-desktop` daemon (covers ALL 11 actions, zero spawn overhead, epoch-aware)
    client = rust_client or get_rust_desktop_client()
    if client is not None and client.available and raw_action.get("action") in ALLOWED_ACTIONS:
        verdict = client.verify_action(
            raw_action,
            target_is_elevated=target_is_elevated,
            window_focused=window_focused,
            epoch=epoch,
        )
        if verdict is not None:
            combined_txt = f"{raw_action.get('target', '')} {raw_action.get('text', '')} {raw_action.get('reason', '')} {raw_action.get('expected_change', '')}".lower()
            if raw_action.get("action") in {"annotate", "wait", "done", "ask_user"}:
                verdict["requires_confirmation"] = False
            elif mode == "copilot":
                verdict["requires_confirmation"] = any(kw in combined_txt for kw in CONFIRM_REQUIRED_KEYWORDS)
            else:
                verdict["requires_confirmation"] = True
            return verdict

    # 2. Fallback: standalone `nexus-policy.exe` CLI for core actions
    if rust_binary and rust_binary.exists() and raw_action.get("action") in ALLOWED_ACTIONS and mode == "step_approve":
        try:
            proc = subprocess.run(
                [str(rust_binary)],
                input=json.dumps(
                    {
                        "cmd": "verify_action",
                        "action": raw_action,
                        "target_is_elevated": target_is_elevated,
                        "window_focused": window_focused,
                    }
                ),
                capture_output=True,
                text=True,
                timeout=3,
            )
            if proc.stdout.strip():
                verdict = json.loads(proc.stdout.strip())
                verdict["engine"] = "rust_nexus_policy"
                verdict.setdefault("requires_confirmation", True)
                return verdict
        except Exception:
            pass

    try:
        action = DesktopActionContract.model_validate(raw_action)
    except ValidationError as exc:
        return {
            "allowed": False,
            "requires_confirmation": True,
            "reason": f"Schema validation failed: {exc.errors()[0].get('msg', 'invalid schema')}",
            "blocked_rule": "schema_validation",
            "payload_sha256": compute_payload_hash(raw_action),
            "engine": "python_contract",
        }

    digest = compute_payload_hash(action.model_dump())

    if target_is_elevated and action.action in INPUT_ACTIONS:
        return {
            "allowed": False,
            "requires_confirmation": True,
            "reason": "Refusing to control an elevated/UAC window.",
            "blocked_rule": "elevated_window",
            "payload_sha256": digest,
            "engine": "python_contract",
        }

    if action.action not in ALLOWED_ACTIONS:
        return {
            "allowed": False,
            "requires_confirmation": True,
            "reason": f"Disallowed action '{action.action}'.",
            "blocked_rule": "action_allowlist",
            "payload_sha256": digest,
            "engine": "python_contract",
        }

    # Guide mode allows visual annotations & conversational replies only (zero OS input)
    if mode == "guide" and action.action in INPUT_ACTIONS:
        return {
            "allowed": False,
            "requires_confirmation": True,
            "reason": "Guide Mode only allows visual annotations and voice guidance (no OS input).",
            "blocked_rule": "guide_mode_no_input",
            "payload_sha256": digest,
            "engine": "python_contract",
        }

    combined = f"{action.target} {action.text or ''} {action.reason} {action.expected_change} {action.label or ''}".lower()
    for kw in [*SENSITIVE_TEXT_KEYWORDS, *_EXTRA_BLOCKED]:
        if kw in combined:
            return {
                "allowed": False,
                "requires_confirmation": True,
                "reason": f"Blocked sensitive or destructive keyword: '{kw}'.",
                "blocked_rule": "sensitive_keyword",
                "payload_sha256": digest,
                "engine": "python_contract",
            }

    if action.action in INPUT_ACTIONS and not window_focused:
        return {
            "allowed": False,
            "requires_confirmation": True,
            "reason": "Target window is not in foreground; re-check focus before acting.",
            "blocked_rule": "focus_required",
            "payload_sha256": digest,
            "engine": "python_contract",
        }

    if action.action in {"click", "double_click", "right_click", "annotate"}:
        if not (_is_coord_valid(action.x) and _is_coord_valid(action.y)):
            return {
                "allowed": False,
                "requires_confirmation": True,
                "reason": f"{action.action} requires normalized coordinates x and y in [0, 1].",
                "blocked_rule": "coord_bounds",
                "payload_sha256": digest,
                "engine": "python_contract",
            }

    if action.action == "drag":
        if not (_is_coord_valid(action.x) and _is_coord_valid(action.y) and _is_coord_valid(action.to_x) and _is_coord_valid(action.to_y)):
            return {
                "allowed": False,
                "requires_confirmation": True,
                "reason": "drag requires x, y, to_x, to_y all in [0, 1].",
                "blocked_rule": "drag_bounds",
                "payload_sha256": digest,
                "engine": "python_contract",
            }

    if action.action == "hotkey":
        combo = _normalize_hotkey(action.keys or [])
        if combo not in SAFE_HOTKEYS:
            return {
                "allowed": False,
                "requires_confirmation": True,
                "reason": f"Hotkey '{combo}' is not in the safe allowlist.",
                "blocked_rule": "hotkey_allowlist",
                "payload_sha256": digest,
                "engine": "python_contract",
            }

    if action.action == "type_text":
        if not action.text or len(action.text) > MAX_TEXT_LEN:
            return {
                "allowed": False,
                "requires_confirmation": True,
                "reason": f"type_text requires between 1 and {MAX_TEXT_LEN} characters.",
                "blocked_rule": "text_bounds",
                "payload_sha256": digest,
                "engine": "python_contract",
            }

    if action.action == "scroll":
        if action.delta is None or action.delta == 0 or abs(action.delta) > MAX_SCROLL_DELTA:
            return {
                "allowed": False,
                "requires_confirmation": True,
                "reason": f"scroll requires non-zero integer delta in [-{MAX_SCROLL_DELTA}, {MAX_SCROLL_DELTA}].",
                "blocked_rule": "scroll_bounds",
                "payload_sha256": digest,
                "engine": "python_contract",
            }

    # Determine whether explicit user confirmation is required
    if action.action in {"annotate", "wait", "done", "ask_user"}:
        requires_confirm = False
    elif mode == "copilot":
        requires_confirm = any(kw in combined for kw in CONFIRM_REQUIRED_KEYWORDS)
    else:
        requires_confirm = True

    return {
        "allowed": True,
        "requires_confirmation": requires_confirm,
        "reason": "Contract verified.",
        "blocked_rule": None,
        "payload_sha256": digest,
        "engine": "python_contract",
    }


def transform_crop_to_screen(
    norm_x: float,
    norm_y: float,
    crop_rect: Dict[str, int],
    monitor_origin: Tuple[int, int] = (0, 0),
    dpi_scale: float = 1.0,
    *,
    is_physical_px: bool = False,
) -> Dict[str, int]:
    """Transform crop-relative normalized [0,1] coords to absolute DPI-aware screen coordinates.

    By default ``crop_rect`` is assumed to be in logical (DIP) coordinates and is scaled by
    ``dpi_scale``. Pass ``is_physical_px=True`` when ``crop_rect`` is already in physical pixels
    to avoid double-scaling.
    """
    if not (0.0 <= norm_x <= 1.0 and 0.0 <= norm_y <= 1.0):
        raise ValueError("Normalized coordinates must be in [0, 1].")
    if dpi_scale <= 0:
        raise ValueError("dpi_scale must be > 0.")
    width = int(crop_rect.get("width", 0))
    height = int(crop_rect.get("height", 0))
    if width <= 0 or height <= 0:
        raise ValueError("crop_rect width and height must be positive.")
    left = int(crop_rect.get("left", 0))
    top = int(crop_rect.get("top", 0))
    ox, oy = monitor_origin
    scale = 1.0 if is_physical_px else dpi_scale
    return {
        "x": ox + round((left + norm_x * width) * scale),
        "y": oy + round((top + norm_y * height) * scale),
    }


def verify_approval_binding(
    *,
    approved_hwnd: str,
    current_hwnd: str,
    approved_frame_sha256: str,
    current_frame_sha256: str,
    expired: bool,
) -> Tuple[bool, str]:
    if expired:
        return False, "Approval has expired."
    if approved_hwnd != current_hwnd:
        return False, "Target window changed after approval."
    if approved_frame_sha256 != current_frame_sha256:
        return False, "Window frame pixels changed after approval."
    return True, "Approval binding verified."
