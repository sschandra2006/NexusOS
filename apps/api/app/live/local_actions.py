from __future__ import annotations

"""
Safe local voice/text action router for NEXUS (zero shell=True, strict allowlist + dynamic Start Menu).

Priority rules:
1. Block destructive, elevated, or credential-exposing commands immediately.
2. YouTube/Google explicit searches and explicit http/https URLs open in Chrome/Edge.
3. Installed desktop apps (Start Menu .lnk shortcuts + SAFE_APPS) are checked BEFORE
   KNOWN_SITES whenever the prompt mentions 'app', 'desktop', 'program', 'installed',
   or does NOT explicitly ask for a website/browser ('website', 'in chrome', 'on web').
   This fixes "open antigravity app in this desktop" redirecting to Chrome.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus

KNOWN_SITES: Dict[str, str] = {
    "youtube": "https://www.youtube.com",
    "gmail": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "google": "https://www.google.com",
    "drive": "https://drive.google.com",
    "calendar": "https://calendar.google.com",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "cloudflare": "https://dash.cloudflare.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://x.com",
    "x.com": "https://x.com",
    "reddit": "https://www.reddit.com",
    "whatsapp": "https://web.whatsapp.com",
    "antigravity": "https://antigravity.google.com",
    "localhost": "http://127.0.0.1:8000",
}

SAFE_APPS: Dict[str, List[str]] = {
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "file explorer": ["explorer.exe"],
    "explorer": ["explorer.exe"],
    "files": ["explorer.exe"],
    "settings": ["cmd.exe", "/c", "start", "ms-settings:"],
    "vscode": ["code"],
    "vs code": ["code"],
    "visual studio code": ["code"],
}

# Friendly aliases mapped to Start Menu .lnk basenames
_APP_ALIASES: Dict[str, Tuple[str, ...]] = {
    "antigravity": ("antigravity",),
    "opencode": ("opencode",),
    "vscode": ("visual studio code",),
    "vs code": ("visual studio code",),
    "word": ("word", "microsoft word"),
    "excel": ("excel", "microsoft excel"),
    "powerpoint": ("powerpoint", "microsoft powerpoint"),
    "chrome": ("google chrome",),
    "edge": ("microsoft edge",),
}

BLOCKED_PATTERNS = [
    "rm -rf",
    "del /",
    "format ",
    "shutdown",
    "restart",
    "regedit",
    "powershell",
    "net user",
    "password",
    "credit card",
    "transfer money",
    "delete account",
    "disable defender",
]

_START_MENU_CACHE: Optional[Dict[str, str]] = None


def discover_start_menu_apps(force_refresh: bool = False) -> Dict[str, str]:
    """Index installed Windows Start Menu .lnk shortcuts safely (read-only)."""
    global _START_MENU_CACHE
    if _START_MENU_CACHE is not None and not force_refresh:
        return _START_MENU_CACHE
    apps: Dict[str, str] = {}
    if sys.platform == "win32":
        roots = [
            Path(os.environ.get("APPDATA", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
            Path(os.environ.get("ProgramData", "")) / "Microsoft" / "Windows" / "Start Menu" / "Programs",
        ]
        for root in roots:
            if not root.exists():
                continue
            for lnk in root.rglob("*.lnk"):
                name = lnk.stem.lower().strip()
                if not name or any(skip in name for skip in ("uninstall", "help", "readme", "website", "documentation")):
                    continue
                apps.setdefault(name, str(lnk))
    _START_MENU_CACHE = apps
    return apps


def _find_start_menu_app(low: str) -> Optional[Tuple[str, str]]:
    """Find best matching installed Start Menu shortcut referenced inside a command."""
    apps = discover_start_menu_apps()
    if not apps:
        return None
    # Check friendly aliases first (e.g. "antigravity" -> Antigravity.lnk)
    for alias, targets in _APP_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", low):
            for t in targets:
                if t in apps:
                    return t.title(), apps[t]
    # Direct match against longer app names first so "visual studio code" wins over "code"
    for name in sorted(apps.keys(), key=len, reverse=True):
        if len(name) < 3:
            continue
        if re.search(rf"\b{re.escape(name)}\b", low):
            return name.title(), apps[name]
    return None


def _find_chrome() -> Optional[str]:
    candidates = [
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return str(path)
    return None


def _open_url(url: str, prefer_chrome: bool = True) -> Dict[str, Any]:
    if not url.startswith(("https://", "http://")):
        return {"executed": False, "error": "Only http/https URLs are allowed."}
    if prefer_chrome:
        chrome = _find_chrome()
        if chrome:
            subprocess.Popen([chrome, url], close_fds=True)
            return {"executed": True, "browser": "chrome", "url": url}
    webbrowser.open_new_tab(url)
    return {"executed": True, "browser": "default", "url": url}


def _launch_app(app_key: str) -> Dict[str, Any]:
    args = SAFE_APPS.get(app_key)
    if not args:
        return {"executed": False, "error": f"App '{app_key}' is not in the safe launch allowlist."}
    if sys.platform != "win32":
        return {"executed": False, "error": "App launching is only supported on Windows."}
    exe = shutil.which(args[0]) or args[0]
    subprocess.Popen([exe, *args[1:]], close_fds=True)
    return {"executed": True, "app": app_key}


def _launch_shortcut(shortcut_path: str, label: str) -> Dict[str, Any]:
    p = Path(shortcut_path)
    if not p.exists() or p.suffix.lower() != ".lnk":
        return {"executed": False, "error": f"Desktop shortcut not found: {label}"}
    if sys.platform != "win32":
        return {"executed": False, "error": "Shortcut launching is only supported on Windows."}
    os.startfile(str(p))  # type: ignore[attr-defined]
    return {"executed": True, "app": label, "shortcut": str(p)}


def parse_safe_local_action(command: str) -> Optional[Dict[str, Any]]:
    """Deterministically detect safe open/search/launch intents without needing cloud APIs."""
    text = (command or "").strip()
    low = text.lower()
    if not low:
        return None

    for pat in BLOCKED_PATTERNS:
        if pat in low:
            return {"kind": "blocked", "reason": f"Blocked unsafe command containing '{pat}'."}

    prefer_chrome = "edge" not in low
    wants_web = any(w in low for w in ("website", "web app", "in chrome", "in edge", "in browser", "on web", ".com", "http://", "https://"))
    wants_desktop_app = any(w in low for w in (" app", "desktop", "program", "software", "installed")) or low.startswith("open app ")

    # 1. Search YouTube: "search python on youtube" / "play lofi on youtube"
    yt_match = re.search(r"(?:search|play|find|watch)\s+(.+?)\s+(?:on|in)\s+youtube", low)
    if yt_match:
        query = yt_match.group(1).strip(" .,'\"")
        return {
            "kind": "open_url",
            "url": f"https://www.youtube.com/results?search_query={quote_plus(query)}",
            "prefer_chrome": prefer_chrome,
            "label": f"YouTube search: {query}",
        }

    # 2. Search Google: "search X on google"
    g_match = re.search(r"(?:search|google|find|look up)\s+(.+?)(?:\s+(?:on|in)\s+google)?$", low)
    if g_match and ("google" in low or low.startswith("search ")):
        query = g_match.group(1).strip(" .,'\"")
        if query and query not in KNOWN_SITES:
            return {
                "kind": "open_url",
                "url": f"https://www.google.com/search?q={quote_plus(query)}",
                "prefer_chrome": prefer_chrome,
                "label": f"Google search: {query}",
            }

    # 3. Explicit URL: "open https://example.com"
    url_match = re.search(r"(https?://\S+)", text)
    if url_match and any(w in low for w in ("open", "go to", "visit", "launch", "browse")):
        url = url_match.group(1).rstrip(".,;)")
        return {"kind": "open_url", "url": url, "prefer_chrome": prefer_chrome, "label": url}

    if any(w in low for w in ("open", "launch", "go to", "visit", "show", "start")):
        # 4. Safe built-in desktop apps (Notepad, Calc, Explorer, VS Code, Settings)
        for app_key in SAFE_APPS:
            if re.search(rf"\b{re.escape(app_key)}\b", low):
                return {"kind": "open_app", "app": app_key, "label": app_key.title()}

        # 5. Dynamic Start Menu desktop apps FIRST when user wants desktop app (or didn't ask for web)
        #    Fixes: "open antigravity app in this desktop" launching Antigravity.lnk instead of Chrome!
        if not wants_web or wants_desktop_app:
            sm = _find_start_menu_app(low)
            if sm is not None:
                label, lnk_path = sm
                # Never hijack bare "open chrome" / "open edge" when a site like youtube is named
                if label.lower() in {"google chrome", "microsoft edge"} and any(
                    k in low for k in KNOWN_SITES if k not in {"localhost"}
                ):
                    pass
                else:
                    return {
                        "kind": "open_desktop_app",
                        "app": label,
                        "shortcut_path": lnk_path,
                        "label": label,
                    }

        # 6. Known websites (only when not targeting a native installed desktop app)
        for key, url in KNOWN_SITES.items():
            if re.search(rf"\b{re.escape(key)}\b", low):
                return {"kind": "open_url", "url": url, "prefer_chrome": prefer_chrome, "label": key.title()}

        # 7. Only bare "open chrome" (never short-circuit compound sentences like "open chrome for X and do Y")
        if re.fullmatch(r"(?:please\s+)?(?:open|launch|start)\s+(?:google\s+)?chrome(?:\s+browser)?[.!?]*", low):
            return {"kind": "open_url", "url": "https://www.google.com", "prefer_chrome": True, "label": "Chrome"}

    return None


def _extract_json_object(raw: str) -> Optional[Dict[str, Any]]:
    text = (raw or "").strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        pass
    start = text.find("{")
    if start == -1:
        return None
    depth = 0
    for idx in range(start, len(text)):
        ch = text[idx]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                try:
                    parsed = json.loads(text[start : idx + 1])
                    return parsed if isinstance(parsed, dict) else None
                except Exception:
                    return None
    return None


def classify_action_with_ollama(llm, command: str, active_title: str = "") -> Optional[Dict[str, Any]]:
    """Fast single-pass structured JSON classifier (no thinking stall, supports Start Menu + in-app actions)."""
    from app.desktop.app_agent import SAFE_HOTKEY_MAP

    installed = discover_start_menu_apps()
    # Keep prompt compact for 4 GB VRAM budget
    installed_sample = sorted(k for k in installed.keys() if 3 <= len(k) <= 28)[:36]
    ctx_line = f'Active window title: "{active_title[:80]}"\n' if active_title else ""
    prompt = (
        f'{ctx_line}User command: "{command}"\n'
        f"Known sites: {list(KNOWN_SITES.keys())}\n"
        f"Safe built-in apps: {list(SAFE_APPS.keys())}\n"
        f"Installed desktop apps: {installed_sample}\n"
        f"Safe hotkeys: {list(SAFE_HOTKEY_MAP.keys())}\n"
        "Return ONLY ONE JSON object matching one of:\n"
        '- {"kind":"open_url","url":"https://...","label":"short name"}\n'
        '- {"kind":"open_app","app":"one from safe built-in apps","label":"short name"}\n'
        '- {"kind":"open_desktop_app","app":"exact name from installed desktop apps","label":"short name"}\n'
        '- {"kind":"uia_click","label":"exact button/menu text in active window"}\n'
        '- {"kind":"hotkey","hotkey":"one from safe hotkeys"}\n'
        '- {"kind":"clarify","message":"one concise question asking what app/project/target the user meant"}\n'
        '- {"kind":"none"}'
    )
    try:
        fast_fn = getattr(llm, "generate_fast_json", None)
        if callable(fast_fn):
            raw = fast_fn(prompt=prompt, system_prompt="Output strict JSON only. No explanations, no markdown.")
        else:
            if llm.active_provider() != "ollama":
                return None
            res = llm.generate(prompt=prompt, system_prompt="Output strict JSON only. No explanations.", fallback_text='{"kind":"none"}')
            raw = res.get("text", "")
        data = _extract_json_object(raw or "")
        if not data:
            return None
        kind = str(data.get("kind") or "").strip()
        if kind == "open_url" and str(data.get("url", "")).startswith(("https://", "http://")):
            return {"kind": "open_url", "url": str(data["url"]), "prefer_chrome": True, "label": str(data.get("label") or data["url"])}
        if kind == "open_app" and str(data.get("app", "")).lower() in SAFE_APPS:
            app_key = str(data["app"]).lower()
            return {"kind": "open_app", "app": app_key, "label": str(data.get("label") or app_key.title())}
        if kind == "open_desktop_app":
            app_key = str(data.get("app", "")).lower().strip()
            if app_key in installed:
                return {"kind": "open_desktop_app", "app": app_key.title(), "shortcut_path": installed[app_key], "label": str(data.get("label") or app_key.title())}
        if kind == "uia_click" and str(data.get("label", "")).strip():
            return {"kind": "uia_click", "label": str(data["label"]).strip()[:60]}
        if kind == "hotkey":
            hk = str(data.get("hotkey", "")).lower().strip()
            if hk in SAFE_HOTKEY_MAP:
                return {"kind": "hotkey", "keys": SAFE_HOTKEY_MAP[hk], "label": hk}
        if kind == "clarify" and str(data.get("message", "")).strip():
            return {"kind": "clarify", "message": str(data["message"]).strip()[:240]}
    except Exception:
        pass
    return None


def execute_safe_local_action(action: Dict[str, Any], dry_run: bool = False) -> Dict[str, Any]:
    kind = action.get("kind")
    if kind == "blocked":
        return {"executed": False, "blocked": True, "message": action.get("reason", "Blocked.")}
    if dry_run:
        return {"executed": False, "dry_run": True, "action": action, "message": f"Would execute {kind}: {action.get('label')}"}
    if kind == "open_url":
        res = _open_url(str(action["url"]), prefer_chrome=bool(action.get("prefer_chrome", True)))
        if res.get("executed"):
            res["message"] = f"Opened {action.get('label', res['url'])} in {res['browser'].title()}."
        return res
    if kind == "open_desktop_app":
        res = _launch_shortcut(str(action["shortcut_path"]), str(action.get("label", "App")))
        if res.get("executed"):
            res["message"] = f"Opened desktop app {action.get('label', 'App')}."
        return res
    if kind == "open_app":
        res = _launch_app(str(action["app"]))
        if res.get("executed"):
            res["message"] = f"Launched {action.get('label', res['app'])}."
        return res
    return {"executed": False, "message": "No local action matched."}
