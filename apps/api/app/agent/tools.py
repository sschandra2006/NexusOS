from __future__ import annotations

"""
Unified 12-Tool Registry for the NEXUS General-Purpose Agent Loop.
Schemas follow standard OpenAI/Ollama JSON function-calling format (zero extra deps)
and are validated with Pydantic before execution through NEXUS policy gates.
"""

from typing import Any, Dict, List, Optional, Tuple
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core.security import SENSITIVE_TEXT_KEYWORDS, redact_dict

_WRITE_RISK_KEYWORDS = (
    "submit", "send email", "publish", "delete repo", "delete account",
    "checkout", "purchase", "payment", "wire transfer", "billing",
)


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="ignore")


class BrowserOpenArgs(_StrictModel):
    url: str = Field(min_length=1, max_length=500)
    new_tab: bool = False


class BrowserSnapshotArgs(_StrictModel):
    pass


class BrowserActArgs(_StrictModel):
    action: str = Field(description="click|fill|type|press|scroll|back|forward|refresh|new_tab|close_tab|pause_media")
    ref: Optional[str] = None
    text: Optional[str] = None
    key: Optional[str] = None
    delta: int = 0


class BrowserExtractArgs(_StrictModel):
    pass


class ResearchFetchArgs(_StrictModel):
    url: str = Field(min_length=8, max_length=500)
    max_chars: int = Field(default=2200, ge=200, le=4800)


class AppLaunchArgs(_StrictModel):
    name: str = Field(min_length=1, max_length=80)


class WindowManageArgs(_StrictModel):
    action: str = Field(description="list|focus|minimize|maximize|restore|close")
    title_query: str = ""


class UISnapshotArgs(_StrictModel):
    max_elements: int = Field(default=60, ge=5, le=100)


class UIActArgs(_StrictModel):
    action: str = Field(description="click|type_text|hotkey|scroll|drag")
    ref: Optional[str] = None
    text: Optional[str] = None
    keys: Optional[List[str]] = None
    delta: int = 0
    x1: Optional[int] = None
    y1: Optional[int] = None
    x2: Optional[int] = None
    y2: Optional[int] = None


class CreateDocumentArgs(_StrictModel):
    topic: str = Field(min_length=1, max_length=300)
    doc_kind: str = Field(default="document", max_length=40)
    filename: str = Field(default="", max_length=80)
    open_after: bool = True


class CreateDrawingArgs(_StrictModel):
    subject: str = Field(min_length=1, max_length=200)
    color: str = Field(default="", max_length=30)
    filename: str = Field(default="", max_length=80)
    open_after: bool = True


class SystemMediaArgs(_StrictModel):
    action: str = Field(description="volume_up|volume_down|mute|play_pause|next_track|prev_track|screenshot")


class EmptyArgs(_StrictModel):
    pass


class RunAgyArgs(_StrictModel):
    prompt: str = Field(min_length=1, max_length=1000)
    project: Optional[str] = Field(default=None, max_length=120)
    model: Optional[str] = Field(default=None, max_length=80)


class AskUserArgs(_StrictModel):
    question: str = Field(min_length=1, max_length=300)


class DoneArgs(_StrictModel):
    summary: str = Field(min_length=1, max_length=500)


_TOOL_SPECS: List[Tuple[str, str, type[BaseModel]]] = [
    ("browser_open", "Open an http(s) URL in the persistent Chrome browser.", BrowserOpenArgs),
    ("browser_snapshot", "Read a compact ARIA accessibility tree of the active webpage with clickable [e1],[e2] refs.", BrowserSnapshotArgs),
    ("browser_act", "Interact with the active webpage: click/fill/type by [ref], press key, scroll, back, forward, refresh, new_tab, close_tab, pause_media.", BrowserActArgs),
    ("browser_extract_text", "Extract visible readable text from the active webpage (for summarizing or reading).", BrowserExtractArgs),
    ("research_fetch", "Fast read-only web research fetch via lightweight headless Obscura (docs, articles, public job boards). Falls back to Chrome CDP if JS-heavy.", ResearchFetchArgs),
    ("app_launch", "Launch an installed Windows desktop app (Notepad, Calculator, VS Code, Chrome, Edge, Antigravity, etc.).", AppLaunchArgs),
    ("window_manage", "Manage Windows app windows: list, focus, minimize, maximize, restore, or close.", WindowManageArgs),
    ("ui_snapshot", "Inspect the active desktop window's Windows UI Automation controls with [u1],[u2] refs.", UISnapshotArgs),
    ("ui_act", "Act inside the active desktop window: click [ref], type_text, press safe hotkey (ctrl+s/c/v/z/t/w, enter, tab, esc), scroll, or drag (x1,y1,x2,y2).", UIActArgs),
    ("create_document", "Generate a formatted Word (.docx) document (essay, report, resume, letter) inside personal/documents/generated/ and optionally open it.", CreateDocumentArgs),
    ("create_drawing", "Generate a PNG drawing (house, smiley, circle, square, triangle, star, heart, line, tree, flower, stick figure, car) via Pillow and optionally open it.", CreateDrawingArgs),
    ("system_media", "Control media/audio or capture screenshot: volume_up, volume_down, mute, play_pause, next_track, prev_track, screenshot.", SystemMediaArgs),
    ("get_datetime", "Get the current local date, time, weekday, and timezone.", EmptyArgs),
    ("run_antigravity", "Delegate a coding/project task to the local Antigravity agy.exe CLI.", RunAgyArgs),
    ("ask_user", "Ask the user one short clarifying question when the target or intent is ambiguous.", AskUserArgs),
    ("done", "Finish the task and return a concise factual summary to the user.", DoneArgs),
]

_MODEL_MAP: Dict[str, type[BaseModel]] = {name: model for name, _desc, model in _TOOL_SPECS}


def build_ollama_tools(allowed_names: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """Export tool definitions in OpenAI/Ollama JSON function-calling schema (optionally filtered)."""
    allow = set(allowed_names) if allowed_names else None
    tools: List[Dict[str, Any]] = []
    for name, desc, model in _TOOL_SPECS:
        if allow is not None and name not in allow:
            continue
        schema = model.model_json_schema()
        schema.pop("title", None)
        props = schema.get("properties")
        if isinstance(props, dict):
            for p_meta in props.values():
                if isinstance(p_meta, dict):
                    p_meta.pop("title", None)
                    p_meta.pop("minLength", None)
                    p_meta.pop("maxLength", None)
        tools.append(
            {
                "type": "function",
                "function": {
                    "name": name,
                    "description": desc,
                    "parameters": schema,
                },
            }
        )
    return tools


def select_tools_for_command(command: str, active_title: str = "") -> List[str]:
    """
    Dynamically slice the tool list to 5-7 relevant tools per command.
    Command intent ALWAYS takes precedence over `active_title` so an open app
    (e.g. Antigravity, Chrome, VLC, Spotify) never strips needed tools such as
    `system_media`, `window_manage`, `browser_open`, or `ui_act`.
    """
    cmd_low = (command or "").lower()
    title_low = (active_title or "").lower()
    import re as _re

    is_deictic = any(
        w in cmd_low
        for w in ("this", "here", "current", "active", "selected", "page", "tab", "screen", "window", "buttons", "controls")
    )
    wants_media = bool(
        _re.search(
            r"\b(?:volume|mute|unmute|louder|quieter|audio|sound|silence|screen\s*shot|"
            r"next\s+track|prev(?:ious)?\s+track|next\s+song|prev(?:ious)?\s+song|"
            r"(?:play|pause|resume)\s+(?:the\s+)?(?:music|song|track|audio|media))\b",
            cmd_low,
        )
    )
    is_tab_close = bool(_re.search(r"\bclose\s+(?:this\s+|the\s+|active\s+|current\s+)?tab\b", cmd_low))
    is_app_launch_windows = bool(_re.search(r"\b(?:open|launch|start)\s+windows\s+\w+", cmd_low))
    wants_window = (
        not is_tab_close
        and not is_app_launch_windows
        and bool(
            _re.search(
                r"\b(?:switch\s+to|focus|minimize|maximize|restore\s+window|close\s+(?:the\s+)?(?:\w+\s+)?window|window|hide|tuck\s+away)\b",
                cmd_low,
            )
        )
    )
    wants_agy = any(k in cmd_low for k in ("antigravity", "anti-gravity", "anti gravity", "antigrav", "agy", "codebase", "run tests", "pytest"))
    if wants_agy and not any(k in cmd_low for k in ("switch to", "minimize", "maximize", "close window")):
        tools = ["run_antigravity", "app_launch", "window_manage", "ask_user", "done"]
        return tools
    if _re.search(r"\b(?:create|write|make|prepare|draft|generate)\s+(?:a|an|the)?\s*(?:docx\s+|word\s+)?(?:document|doc|report|essay|resume|cover\s+letter)\b", cmd_low) or "docx" in cmd_low:
        return ["create_document", "app_launch", "window_manage", "ask_user", "done"]
    if _re.search(r"\b(?:draw|sketch|create\s+(?:a\s+)?drawing|generate\s+(?:an?\s+)?image)\b", cmd_low) or (
        "paint " in cmd_low and not _re.search(r"\b(?:open|launch|start)\s+(?:ms\s+)?paint\b", cmd_low)
    ):
        return ["create_drawing", "app_launch", "window_manage", "ask_user", "done"]
    if _re.search(
        r"\b(?:what\s+time|current\s+(?:clock\s+)?time|clock\s+time|what\s+(?:is\s+the\s+)?date|today'?s?\s+date|what\s+day\s+is\s+(?:it|today)|day\s+of\s+the\s+week|date\s+and\s+time)\b",
        cmd_low,
    ):
        return ["get_datetime", "ask_user", "done"]

    is_web_cmd = not wants_window and any(
        k in cmd_low
        for k in (
            "chrome", "edge", "firefox", "comet", "browser", "youtube", "gmail", "github", "reddit",
            "stackoverflow", "stack overflow", "wikipedia", "maps", "drive", "linkedin", "calendar",
            "netflix", "spotify", "amazon", "chatgpt",
            "website", "webpage", "http://", "https://", ".com", "tab", "search",
            "play ", "watch ", "article", "page", "summarize", "read this", "extract",
        )
    )
    explicit_desk_app = any(
        k in cmd_low
        for k in ("notepad", "word", "excel", "powerpoint", "vscode", "vs code", "explorer", "calculator", "desktop")
    )
    title_is_browser = any(b in title_low for b in ("chrome", "edge", "firefox", "comet", "youtube"))
    is_desk_cmd = explicit_desk_app or (
        not title_is_browser
        and any(
            k in cmd_low
            for k in (
                "button", "menu", "type ", "write ", "click ", "save", "undo", "redo",
                "copy", "paste", "select all", "find ", "buttons", "controls", "inspect window",
            )
        )
    )
    title_is_desk = is_deictic and any(b in title_low for b in ("notepad", "word", "excel", "visual studio code", "cursor", "windsurf", "antigravity"))

    is_web = is_web_cmd or (title_is_browser and not explicit_desk_app and not wants_window)
    is_desktop = is_desk_cmd or (title_is_desk and not is_web_cmd and not wants_media and not wants_window)

    if wants_media and not is_web and not is_desktop:
        return ["system_media", "window_manage", "ui_act", "app_launch", "ask_user", "done"]
    if wants_window and not is_web_cmd:
        return ["window_manage", "app_launch", "ui_snapshot", "ui_act", "system_media", "ask_user", "done"]
    if is_web and not is_desktop:
        wants_research = any(
            k in cmd_low
            for k in (
                "research", "fetch", "read url", "docs", "documentation",
                "job description", "greenhouse", "lever.co", "ashbyhq", "article",
            )
        )
        if wants_media:
            return ["browser_open", "browser_act", "browser_extract_text", "system_media", "ask_user", "done"]
        base = ["browser_open", "browser_snapshot", "browser_act", "browser_extract_text"]
        if wants_research:
            base = ["research_fetch", "browser_open", "browser_extract_text"]
        elif wants_window:
            base = ["browser_open", "browser_act", "browser_extract_text", "window_manage"]
        base.extend(["ask_user", "done"])
        return base[:6]
    if is_desktop and not is_web:
        base = ["ui_snapshot", "ui_act", "window_manage", "app_launch"]
        if wants_media:
            base.append("system_media")
        base.extend(["ask_user", "done"])
        return base[:7]
    # Balanced compact subset — always keep browser_open + ui_act + needed media/window tool
    base = ["browser_open", "browser_snapshot", "browser_act", "ui_snapshot", "ui_act"]
    if wants_media:
        base.append("system_media")
    elif wants_window:
        base.append("window_manage")
    else:
        base.append("app_launch")
    base.extend(["ask_user", "done"])
    return base


def _policy_gate(name: str, args: Dict[str, Any], mode: str) -> Optional[Dict[str, Any]]:
    """Block sensitive credential entry and require confirmation for risky external writes."""
    if name in {"done", "ask_user", "get_datetime", "browser_snapshot", "browser_extract_text", "ui_snapshot"}:
        return None
    if name == "research_fetch":
        url_low = str(args.get("url") or "").lower()
        if any(kw in url_low for kw in ("password=", "token=", "api_key=", "secret=", "otp=")):
            return {
                "ok": False,
                "blocked": True,
                "status": "awaiting_user_approval",
                "error": "Blocked URL containing sensitive query parameter.",
            }
        return None
    if name == "window_manage" and str(args.get("action", "")).lower() == "list":
        return None
    # Check sensitive values inside typed text / URLs / prompts
    check_str = " ".join(str(args.get(k) or "") for k in ("text", "prompt", "url")).lower()
    if any(kw in check_str for kw in ("enter password", "type password", "otp", "credit card", "cvv", "wire transfer")):
        return {
            "ok": False,
            "blocked": True,
            "status": "awaiting_user_approval",
            "error": "Blocked sensitive credential/payment content — requires manual user action.",
        }
    if any(kw in check_str for kw in _WRITE_RISK_KEYWORDS) and mode != "copilot":
        return {
            "ok": False,
            "blocked": True,
            "status": "awaiting_user_approval",
            "error": "Action looks like an external write/destructive operation — confirm manually.",
        }
    if name == "ui_act" and mode == "guide" and str(args.get("action", "")).lower() in {"click", "type_text", "hotkey", "scroll", "drag"}:
        return None  # Local explicit user-requested desktop commands run through DesktopUIEngine elevation/focus guards
    return None


def dispatch_tool(
    name: str,
    raw_args: Dict[str, Any],
    *,
    browser_engine,
    desktop_engine,
    active_hwnd: Optional[int] = None,
    mode: str = "guide",
    max_chars_override: Optional[int] = None,
) -> Dict[str, Any]:
    """Validate tool arguments, enforce policy gates, and execute against BrowserEngine/DesktopUIEngine."""
    model_cls = _MODEL_MAP.get(name)
    if model_cls is None:
        return {"ok": False, "error": f"Unknown tool '{name}'."}
    try:
        parsed = model_cls.model_validate(raw_args or {}).model_dump()
    except ValidationError as exc:
        msg = exc.errors()[0].get("msg", "invalid arguments") if exc.errors() else "invalid arguments"
        return {"ok": False, "error": f"Invalid arguments for '{name}': {msg}"}

    blocked = _policy_gate(name, parsed, mode=mode)
    if blocked is not None:
        return blocked

    try:
        if name == "browser_open":
            res = browser_engine.open_url(parsed["url"], new_tab=bool(parsed.get("new_tab", False)))
        elif name == "browser_snapshot":
            res = browser_engine.snapshot(max_chars=int(max_chars_override or 4500))
        elif name == "browser_act":
            res = browser_engine.act(
                parsed["action"],
                ref=parsed.get("ref"),
                text=parsed.get("text"),
                key=parsed.get("key"),
                delta=int(parsed.get("delta", 0)),
            )
        elif name == "browser_extract_text":
            res = browser_engine.extract_text(max_chars=int(max_chars_override or 4000))
        elif name == "research_fetch":
            from app.agent.obscura_fetcher import research_fetch
            from app.core.config import get_settings

            cfg = get_settings()
            res = research_fetch(
                parsed["url"],
                max_chars=int(parsed.get("max_chars", 2200)),
                obscura_bin=cfg.obscura_bin or None,
                timeout_sec=float(cfg.obscura_timeout_sec),
            )
        elif name == "app_launch":
            res = desktop_engine.app_launch(parsed["name"])
        elif name == "window_manage":
            res = desktop_engine.window_manage(parsed["action"], title_query=str(parsed.get("title_query") or ""))
        elif name == "ui_snapshot":
            res = desktop_engine.ui_snapshot(hwnd=active_hwnd, max_elements=int(parsed.get("max_elements", 60)))
        elif name == "ui_act":
            res = desktop_engine.ui_act(
                parsed["action"],
                ref=parsed.get("ref"),
                text=parsed.get("text"),
                keys=parsed.get("keys"),
                delta=int(parsed.get("delta", 0)),
                hwnd=active_hwnd,
                x1=parsed.get("x1"),
                y1=parsed.get("y1"),
                x2=parsed.get("x2"),
                y2=parsed.get("y2"),
            )
        elif name == "create_document":
            from app.desktop.doc_gen import generate_docx

            res = generate_docx(
                parsed["topic"],
                doc_kind=parsed.get("doc_kind", "document"),
                filename=parsed.get("filename", ""),
                open_after=bool(parsed.get("open_after", True)),
            )
        elif name == "create_drawing":
            from app.desktop.image_gen import generate_drawing

            res = generate_drawing(
                parsed["subject"],
                color=parsed.get("color", ""),
                filename=parsed.get("filename", ""),
                open_after=bool(parsed.get("open_after", True)),
            )
        elif name == "system_media":
            res = desktop_engine.system_media(parsed["action"])
        elif name == "get_datetime":
            res = desktop_engine.get_datetime()
        elif name == "run_antigravity":
            prompt_text = parsed["prompt"]
            extras = []
            if parsed.get("project"):
                extras.append(f"[project: {parsed['project']}]")
            if parsed.get("model"):
                extras.append(f"[model: {parsed['model']}]")
            if extras:
                prompt_text = f"{' '.join(extras)} {prompt_text}"
            res = desktop_engine.run_antigravity(prompt_text)
        elif name == "ask_user":
            res = {"ok": True, "terminal": "ask_user", "question": parsed["question"]}
        elif name == "done":
            res = {"ok": True, "terminal": "done", "summary": parsed["summary"]}
        else:
            res = {"ok": False, "error": f"Unhandled tool '{name}'."}
    except Exception as exc:
        res = {"ok": False, "error": str(exc)[:240]}

    if name in {"browser_snapshot", "browser_extract_text", "research_fetch", "ui_snapshot"} and isinstance(res, dict):
        from app.core.security import sanitize_untrusted_text

        for k in ("snapshot", "text", "content"):
            if isinstance(res.get(k), str) and res[k]:
                res[k] = sanitize_untrusted_text(res[k])
    return redact_dict(res)
