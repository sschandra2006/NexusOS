from __future__ import annotations

"""
Unified 3-Mode Workflow Schema (`delegate` | `once` | `watch`).

Replaces NexusOS's fragmented legacy schemas (`classify`, standalone `youtube_graph`,
free-form QA essays) with ONE strict Pydantic schema enforced by code before any action runs.
"""

from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.core.hooks import BLOCKED_EXTENSIONS


class _Strict(BaseModel):
    model_config = ConfigDict(extra="ignore")


class StepSpec(_Strict):
    tool: str = Field(min_length=1, max_length=64)
    args: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("tool")
    @classmethod
    def _reject_shell_tools(cls, v: str) -> str:
        cleaned = v.strip().lower()
        if cleaned in {"shell", "exec", "bash", "powershell", "cmd", "eval"}:
            raise ValueError(f"Arbitrary shell tool '{cleaned}' is forbidden in workflow schemas.")
        return cleaned

    @model_validator(mode="after")
    def _canonicalize_args(self) -> "StepSpec":
        """Fix known 1.5B arg-name drift cleanly without retraining."""
        a = dict(self.args or {})
        if self.tool == "system_media":
            act = str(a.get("action") or "").strip().lower()
            if act in {"pause_track", "pause", "resume", "resume_track", "toggle_play"}:
                a["action"] = "play_pause"
            elif not act:
                if a.get("mute") is True:
                    a["action"] = "mute"
                    a.pop("mute", None)
                elif "volume_up" in a:
                    a["action"] = "volume_up"
                    a.pop("volume_up", None)
                elif "volume_down" in a:
                    a["action"] = "volume_down"
                    a.pop("volume_down", None)
        elif self.tool == "window_manage":
            if "query" in a and "title_query" not in a:
                a["title_query"] = a.pop("query")
        elif self.tool == "ui_act":
            txt = str(a.get("text") or "").strip().lower()
            if a.get("action") == "type_text" and txt.startswith("ctrl+") and "+" in txt:
                parts = [p.strip() for p in txt.split("+") if p.strip()]
                if 2 <= len(parts) <= 3:
                    a = {"action": "hotkey", "keys": parts}
        self.args = a
        return self


class TriggerSpec(_Strict):
    type: Literal["dom_new_message", "folder_new_file", "interval_sec", "window_event"]
    site: str = ""
    folder: str = ""
    poll_sec: int = Field(default=5, ge=2, le=3600)
    filter: Dict[str, Any] = Field(default_factory=dict)

    @field_validator("filter")
    @classmethod
    def _reject_blocked_exts(cls, v: Dict[str, Any]) -> Dict[str, Any]:
        exts = v.get("extensions") or []
        if isinstance(exts, list):
            for e in exts:
                norm = str(e).lower()
                norm = norm if norm.startswith(".") else f".{norm}"
                if norm in BLOCKED_EXTENSIONS:
                    raise ValueError(f"Blocked dangerous extension '{norm}' in trigger filter.")
        return v


class GuardSpec(_Strict):
    require_confirm_start: bool = True
    confirm_printer: bool = True
    dedupe_sha256: bool = True
    max_events_per_hour: int = Field(default=10, ge=1, le=30)
    stop_hotkey: str = "ctrl+shift+x"
    block_extensions: List[str] = Field(
        default_factory=lambda: [".exe", ".bat", ".cmd", ".ps1", ".js", ".msi", ".scr", ".zip"]
    )


class WorkflowPlan(_Strict):
    mode: Literal["delegate", "once", "watch"]
    title: str = Field(default="", max_length=120)
    # mode == "delegate"
    target: Optional[str] = Field(default=None, max_length=64)
    task: Optional[str] = Field(default=None, max_length=1200)
    handoff: Optional[str] = Field(default=None, max_length=64)
    # mode == "once"
    steps: List[StepSpec] = Field(default_factory=list)
    # mode == "watch"
    browser_tier: Literal["blood_browser", "obscura", "chrome_cdp", "auto"] = "auto"
    trigger: Optional[TriggerSpec] = None
    setup_steps: List[StepSpec] = Field(default_factory=list)
    on_event_steps: List[StepSpec] = Field(default_factory=list)
    guards: GuardSpec = Field(default_factory=GuardSpec)

    @model_validator(mode="after")
    def _validate_mode_contract(self) -> "WorkflowPlan":
        if self.mode == "delegate":
            if not (self.target and self.target.strip()):
                raise ValueError("mode='delegate' requires non-empty 'target'.")
            if not (self.task and self.task.strip()):
                raise ValueError("mode='delegate' requires non-empty 'task'.")
        elif self.mode == "once":
            if not self.steps:
                raise ValueError("mode='once' requires at least 1 step in 'steps'.")
            if len(self.steps) > 12:
                raise ValueError("mode='once' exceeds max 12 steps.")
        elif self.mode == "watch":
            if self.trigger is None:
                raise ValueError("mode='watch' requires a 'trigger' definition.")
            if not self.on_event_steps:
                raise ValueError("mode='watch' requires at least 1 step in 'on_event_steps'.")
            if len(self.on_event_steps) > 8:
                raise ValueError("mode='watch' exceeds max 8 on_event_steps.")
            # WhatsApp Web / authenticated SPAs require Chrome CDP (Blood Browser is public-only)
            if self.trigger.site.lower() in {"whatsapp_web", "whatsapp", "gmail", "linkedin", "github"}:
                if self.browser_tier == "blood_browser":
                    raise ValueError(f"Authenticated site '{self.trigger.site}' must use browser_tier='chrome_cdp', not 'blood_browser'.")
                self.browser_tier = "chrome_cdp"
        return self
