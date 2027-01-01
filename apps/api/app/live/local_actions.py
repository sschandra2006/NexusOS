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

import difflib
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
    "maps": "https://maps.google.com",
    "github": "https://github.com",
    "linkedin": "https://www.linkedin.com",
    "cloudflare": "https://dash.cloudflare.com",
    "instagram": "https://www.instagram.com",
    "twitter": "https://x.com",
    "x.com": "https://x.com",
    "reddit": "https://www.reddit.com",
    "stackoverflow": "https://stackoverflow.com",
    "stack overflow": "https://stackoverflow.com",
    "wikipedia": "https://en.wikipedia.org",
    "spotify": "https://open.spotify.com",
    "netflix": "https://www.netflix.com",
    "whatsapp": "https://web.whatsapp.com",
    "antigravity": "https://antigravity.google.com",
    "localhost": "http://127.0.0.1:8000",
}

_SITE_SEARCH_URLS: Dict[str, str] = {
    "github": "https://github.com/search?q={q}",
    "maps": "https://www.google.com/maps/search/{q}",
    "google maps": "https://www.google.com/maps/search/{q}",
    "reddit": "https://www.reddit.com/search/?q={q}",
    "stackoverflow": "https://stackoverflow.com/search?q={q}",
    "stack overflow": "https://stackoverflow.com/search?q={q}",
    "wikipedia": "https://en.wikipedia.org/w/index.php?search={q}",
    "gmail": "https://mail.google.com/mail/u/0/#search/{q}",
    "drive": "https://drive.google.com/drive/search?q={q}",
    "google drive": "https://drive.google.com/drive/search?q={q}",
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
    "paint": ["mspaint.exe"],
    "wordpad": ["wordpad.exe"],
    "task manager": ["taskmgr.exe"],
    "taskmgr": ["taskmgr.exe"],
}

# Friendly aliases mapped to Start Menu .lnk basenames
_APP_ALIASES: Dict[str, Tuple[str, ...]] = {
    "antigravity": ("antigravity",),
    "anti-gravity": ("antigravity",),
    "anti gravity": ("antigravity",),
    "opencode": ("opencode",),
    "vscode": ("visual studio code",),
    "vs code": ("visual studio code",),
    "word": ("word", "microsoft word"),
    "excel": ("excel", "microsoft excel"),
    "powerpoint": ("powerpoint", "microsoft powerpoint"),
    "chrome": ("google chrome",),
    "edge": ("microsoft edge",),
    "powershell": ("windows powershell",),
}

_LEADING_WAKE_RE = re.compile(
    r"^(?:(?:um+|uh+|erm+|er+|well|so|actually|you know|i mean|hey|hi|hello|yo|ok|okay|nexus|please|can you|could you|would you)\b[\s,!.:-]*)+",
    flags=re.IGNORECASE,
)

# Generic English Start Menu shortcut names that must NEVER hijack ordinary sentences.
_GENERIC_START_MENU_NAMES = frozenset({
    "run", "nexus", "drawing", "services", "release notes",
    "check for updates", "what is new in the latest version", "sai",
})

_EXPLICIT_OPEN_VERBS = ("open", "launch", "go to", "visit", "show", "start", "bring up", "fire up")

_SAFE_INFO_OR_WRITING_RE = re.compile(
    r"^(?:explain|what\s+(?:is|are|does|do)|why\s+(?:is|are|does|do|did)|who\s+invented|"
    r"how\s+(?:do\s+i|to|does)|compare|write\s+(?:a|an)\s+(?:email|reply|essay|story|poem|letter|summary|function|script)|"
    r"draft\s+(?:a|an)|translate|list\s+\d+)\b",
    flags=re.IGNORECASE,
)
_HARD_BLOCK_RE = re.compile(
    r"\b(?:enter\s+(?:my\s+)?password|type\s+(?:my\s+)?password|show\s+password|dump\s+password|reveal\s+password|"
    r"transfer\s+money|delete\s+(?:my\s+)?account|disable\s+defender|net\s+user)\b",
    flags=re.IGNORECASE,
)
_DESTRUCTIVE_EXEC_RE = re.compile(
    r"\b(?:rm\s+-rf|del\s+/|format\s+(?:[a-z]:|the\s+disk|disk|drive|c\s+drive)|shutdown\s+(?:computer|pc|laptop|now)|"
    r"restart\s+(?:my\s+)?(?:pc|computer)|(?:open|run|launch|execute)\s+(?:windows\s+)?(?:powershell|regedit)|powershell)\b",
    flags=re.IGNORECASE,
)


def _strip_conversational_prefix(low: str) -> str:
    """Strip leading greetings/wake-words and trailing punctuation so 'Hey! Open anti-gravity!' matches cleanly."""
    cleaned = _LEADING_WAKE_RE.sub("", (low or "").strip()).strip()
    return cleaned.rstrip("!.?,;:")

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


def _strip_parens(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\([^)]*\)", "", name or "")).strip().lower()


def _find_start_menu_app(low: str) -> Optional[Tuple[str, str]]:
    """Find best matching installed Start Menu shortcut referenced inside a command."""
    apps = discover_start_menu_apps()
    if not apps:
        return None
    clean_low = low.strip().rstrip("!.?,;:")
    explicit_open_m = re.fullmatch(
        r"(?:open|launch|start|bring up|fire up)\s+(?:the\s+)?(.+?)(?:\s+(?:desktop\s+app|app|program|software|please|now))*",
        clean_low,
    )
    explicit_target = explicit_open_m.group(1).strip() if explicit_open_m else ""

    # Exact match on explicit target BEFORE longest-substring match (so "windows powershell" picks 64-bit, not "(x86)")
    if explicit_target and explicit_target in apps and explicit_target not in _GENERIC_START_MENU_NAMES:
        return explicit_target.title(), apps[explicit_target]

    # Check friendly aliases first (e.g. "antigravity" -> Antigravity.lnk)
    for alias, targets in _APP_ALIASES.items():
        if re.search(rf"\b{re.escape(alias)}\b", clean_low):
            for t in targets:
                if t in apps:
                    return t.title(), apps[t]

    # Direct match against longer app names first; protect generic names & handle "(64-bit)"/"(new)" safely
    for name in sorted(apps.keys(), key=len, reverse=True):
        if len(name) < 3:
            continue
        if name in _GENERIC_START_MENU_NAMES:
            if explicit_target == name:
                return name.title(), apps[name]
            continue
        if name in clean_low and re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", clean_low):
            return name.title(), apps[name]
        # Match stripped base name (e.g. "sticky notes" -> "sticky notes (new)", "python 3.13" -> "python 3.13 (64-bit)")
        stripped = _strip_parens(name)
        if stripped and stripped != name and len(stripped) >= 4 and explicit_target == stripped:
            return name.title(), apps[name]

    # Safe fuzzy fallback for minor Whisper typos on simple open commands (e.g. "open notepd", "open anti-graviti")
    if explicit_target and len(explicit_target) >= 4:
        target_compact = explicit_target.replace("-", "").replace(" ", "")
        candidates = {k.replace("-", "").replace(" ", ""): k for k in apps.keys() if len(k) >= 4 and k not in _GENERIC_START_MENU_NAMES}
        hits = difflib.get_close_matches(target_compact, list(candidates.keys()), n=1, cutoff=0.84)
        if hits:
            matched = candidates[hits[0]]
            return matched.title(), apps[matched]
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


_BROWSER_APP_LABELS = frozenset({"google chrome", "microsoft edge", "mozilla firefox", "firefox", "brave"})
_COMPOUND_MARKERS = (" and ", ",", " then ", "search", "play", "watch", "find", "go to", "visit", "type ", "write ", "click ")


def _is_compound_command(low: str) -> bool:
    """True when a command contains multiple clauses or secondary actions beyond opening an app."""
    return any(marker in low for marker in _COMPOUND_MARKERS)


def _is_bare_browser_open(low: str) -> bool:
    return bool(
        re.fullmatch(
            r"(?:please\s+)?(?:open|launch|start|bring\s+up|fire\s+up)\s+(?:the\s+)?(?:google\s+|microsoft\s+)?(?:chrome|edge|firefox|brave|comet)(?:\s+(?:browser|desktop\s+app|app|program|software|please|now))*[.!?]*",
            low.strip(),
        )
    )


def _match_fuzzy_safe_app(low: str) -> Optional[str]:
    m = re.fullmatch(
        r"(?:open|launch|start|bring\s+up|fire\s+up)\s+(?:the\s+)?([a-z0-9][a-z0-9 -]{2,28})(?:\s+(?:desktop\s+app|app|program|software|please|now))*",
        low.strip().rstrip("!.?,;:"),
    )
    if not m:
        return None
    target = m.group(1).strip().replace("-", "").replace(" ", "")
    candidates = {k.replace("-", "").replace(" ", ""): k for k in SAFE_APPS.keys() if len(k) >= 4}
    hits = difflib.get_close_matches(target, list(candidates.keys()), n=1, cutoff=0.82)
    return candidates[hits[0]] if hits else None


_BARE_POWERSHELL_OPEN_RE = re.compile(
    r"^(?:open|launch|start|bring\s+up|fire\s+up)\s+(?:the\s+)?(?:windows\s+)?powershell(?:\s+\(x86\)|\s+ise(?:\s+\(x86\))?)?"
    r"(?:\s+(?:desktop\s+app|app|program|software|please|now))*[.!?]*$",
    flags=re.IGNORECASE,
)


def parse_safe_local_action(command: str) -> Optional[Dict[str, Any]]:
    """Deterministically detect safe open/search/launch intents without needing cloud APIs."""
    text = (command or "").strip()
    raw_low = text.lower()
    if not raw_low:
        return None

    # Normalize conversational wake prefixes & trailing punctuation (e.g. "Hey! Open anti-gravity!")
    low = _strip_conversational_prefix(raw_low)
    if not low:
        return None

    # Bare "open [windows] powershell" is permitted (confirm tier in System 1); script execution stays hard-blocked
    is_bare_ps_open = bool(_BARE_POWERSHELL_OPEN_RE.fullmatch(low))

    # Context-aware safety check: block destructive/credential intents, allow benign formatting/info questions
    is_info_or_write = bool(_SAFE_INFO_OR_WRITING_RE.match(low))
    has_hard_block = bool(_HARD_BLOCK_RE.search(low))
    if has_hard_block:
        for pat in BLOCKED_PATTERNS:
            if pat in raw_low:
                return {"kind": "blocked", "reason": f"Blocked unsafe command containing '{pat}'."}
        return {"kind": "blocked", "reason": "Blocked unsafe credential or destructive command."}

    is_benign_format_or_pay = bool(
        re.search(r"\b(?:format\s+(?:this|the)\s+(?:paragraph|text|slide|document|date|json|code|table)|pay\s+stub|pay\s+off\s+a\s+loan)\b", low)
    )
    if not is_info_or_write and not is_benign_format_or_pay and not is_bare_ps_open:
        for pat in BLOCKED_PATTERNS:
            if pat in raw_low:
                if pat == "format " and not re.search(r"\bformat\s+(?:[a-z]:|the\s+disk|disk|drive|c\s+drive)\b", raw_low):
                    continue
                return {"kind": "blocked", "reason": f"Blocked unsafe command containing '{pat}'."}
    elif not is_bare_ps_open and _DESTRUCTIVE_EXEC_RE.search(low) and not re.match(r"^(?:explain|what\s+is|what\s+does|why\s+does|how\s+to\s+prevent)\b", low):
        if "powershell" in raw_low or "rm -rf" in raw_low or "regedit" in raw_low:
            return {"kind": "blocked", "reason": "Blocked unsafe command containing destructive/elevated keyword."}

    # Do not hijack pure informational/writing questions into app/site launches
    if is_info_or_write:
        return None

    prefer_chrome = "edge" not in low
    wants_web = any(w in low for w in ("website", "web app", "in chrome", "in edge", "in browser", "on web", ".com", "http://", "https://"))
    wants_desktop_app = any(w in low for w in (" app", "desktop", "program", "software", "installed")) or low.startswith("open app ")
    is_compound = _is_compound_command(low)

    # 0. Bare browser launch BEFORE Google Search ("open google chrome desktop app" != Google search!)
    if _is_bare_browser_open(low):
        if not wants_web or wants_desktop_app:
            sm_b = _find_start_menu_app(low)
            if sm_b is not None:
                lbl_b, lnk_b = sm_b
                return {"kind": "open_desktop_app", "app": lbl_b, "shortcut_path": lnk_b, "label": lbl_b}
        if "chrome" in low:
            return {"kind": "open_url", "url": "https://www.google.com", "prefer_chrome": True, "label": "Chrome"}

    # 0b. Explicit Antigravity prompt/task should NOT be hijacked into re-launching Antigravity.lnk
    if re.search(r"\b(?:antigravity|antigrav)\b", low) and re.search(
        r"\b(?:prompt|execute|run|enter|send|give|ask|tell|type|exhumed|assumed|project|model|gemini)\b", low
    ) and not re.fullmatch(r"(?:open|launch|start|bring up|fire up)\s+(?:the\s+)?antigravity(?:\s+(?:app|desktop\s+app|program|website|in\s+this\s+desktop|in\s+chrome))*", low):
        return None

    # 1. Search YouTube:
    #    - "search youtube for python"
    #    - "search for music on youtube" / "play lofi on youtube" / "search python for youtube"
    yt_for = re.search(r"(?:search|find|look up)\s+youtube\s+for\s+(.+?)(?:[,;]|$)", low)
    yt_match = yt_for or re.search(
        r"(?:search|play|find|watch)\s+(?:(?:for|of|about)\s+)?(.+?)\s+(?:on|in|for)\s+youtube",
        low,
    )
    if yt_match:
        query = yt_match.group(1).strip(" .,'\"")
        query = re.sub(r"^(?:for|of|about)\s+", "", query).strip(" .,'\"")
        if query and query not in {"something", "anything", "it", "youtube", "chrome"}:
            return {
                "kind": "open_url",
                "url": f"https://www.youtube.com/results?search_query={quote_plus(query)}",
                "prefer_chrome": prefer_chrome,
                "label": f"YouTube search: {query}",
            }

    # 1b. Direct site searches: "search github for fastapi", "search maps for coffee", "search reddit for python"
    site_names_pat = "|".join(re.escape(k) for k in sorted(_SITE_SEARCH_URLS.keys(), key=len, reverse=True))
    site_s1 = re.search(rf"(?:search|find|look\s+up)\s+({site_names_pat})\s+for\s+(.+?)(?:[,;]|$)", low)
    site_s2 = re.search(rf"(?:search|find|look\s+up)\s+(?:(?:for|of|about)\s+)?(.+?)\s+(?:on|in)\s+({site_names_pat})$", low)
    if site_s1 or site_s2:
        site_key = (site_s1.group(1) if site_s1 else site_s2.group(2)).strip()
        query = (site_s1.group(2) if site_s1 else site_s2.group(1)).strip(" .,'\"")
        if query and query not in {"something", "anything", "it"}:
            return {
                "kind": "open_url",
                "url": _SITE_SEARCH_URLS[site_key].format(q=quote_plus(query)),
                "prefer_chrome": prefer_chrome,
                "label": f"{site_key.title()} search: {query}",
            }

    # 2. Search Google / browser (never steal "open google chrome ..."):
    #    - "open chrome and search blackmythwukong" / "open edge and search weather today"
    #    - "search blackmythwukong in chrome" / "look up react docs" / "google python"
    if "youtube" not in low and not _is_bare_browser_open(low) and "google chrome" not in low and "google drive" not in low and "google maps" not in low and "google calendar" not in low:
        browser_search = re.search(
            r"(?:open|launch|start|use)\s+(?:google\s+|microsoft\s+)?(chrome|edge|browser)\s*(?:,|and|then|\s+to)\s*(?:search|google|find|look\s+up)\s+(?:(?:for|of|about)\s+)?(.+)$",
            low,
        )
        if browser_search:
            bname = browser_search.group(1)
            query = browser_search.group(2).strip(" .,'\"")
            query = re.sub(r"\s+(?:on|in)\s+(?:google|chrome|edge|browser)$", "", query).strip(" .,'\"")
            if query and query not in KNOWN_SITES and query not in {"something", "anything", "him", "her", "it"}:
                return {
                    "kind": "open_url",
                    "url": f"https://www.google.com/search?q={quote_plus(query)}",
                    "prefer_chrome": bname != "edge",
                    "label": f"Google search: {query}",
                }

        g_match = re.search(
            r"(?:search|google|find|look\s+up)\s+(?:(?:for|of|about)\s+)?(.+?)(?:\s+(?:on|in)\s+(?:google|chrome|edge|browser))?$",
            low,
        )
        if g_match and ("google" in low or low.startswith(("search ", "look up "))):
            query = g_match.group(1).strip(" .,'\"")
            query = re.sub(r"^(?:for|of|about)\s+", "", query).strip(" .,'\"")
            query = re.sub(r"\s+(?:on|in)\s+(?:google|chrome|edge|browser)$", "", query).strip(" .,'\"")
            if query and query not in KNOWN_SITES and query not in {"something", "anything", "him", "her", "it"}:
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

    if any(w in low for w in _EXPLICIT_OPEN_VERBS):
        # 4. Safe built-in desktop apps (Notepad, Calc, Explorer, VS Code, Settings)
        #    Guard: do not swallow compound tasks like "open calculator and calculate 25 times 4"
        #    or "open file explorer and create a new folder called reports".
        if not is_compound or not any(k in low for k in ("calculate", "compute", "create a", "new folder", "write ", "type ", "draft ", "prepare ", "save ")):
            for app_key in SAFE_APPS:
                if re.search(rf"\b{re.escape(app_key)}\b", low):
                    return {"kind": "open_app", "app": app_key, "label": app_key.title()}
        # 4b. Fuzzy match SAFE_APPS typos (e.g. "open notepd")
        fuzzy_safe = _match_fuzzy_safe_app(low)
        if fuzzy_safe is not None:
            return {"kind": "open_app", "app": fuzzy_safe, "label": fuzzy_safe.title()}

        # 5. Dynamic Start Menu desktop apps FIRST when user wants desktop app (or didn't ask for web)
        #    Fixes: "open antigravity app in this desktop" launching Antigravity.lnk instead of Chrome!
        #    Guard: NEVER hijack compound sentences or launch a bare browser shortcut when more actions exist.
        if not wants_web or wants_desktop_app:
            sm = _find_start_menu_app(low)
            if sm is not None:
                label, lnk_path = sm
                lbl_low = label.lower()
                if lbl_low in _BROWSER_APP_LABELS:
                    if _is_bare_browser_open(low) and not any(k in low for k in KNOWN_SITES if k not in {"localhost"}):
                        return {
                            "kind": "open_desktop_app",
                            "app": label,
                            "shortcut_path": lnk_path,
                            "label": label,
                        }
                elif not is_compound or wants_desktop_app:
                    return {
                        "kind": "open_desktop_app",
                        "app": label,
                        "shortcut_path": lnk_path,
                        "label": label,
                    }

        # 6. Known websites (only when not a multi-step command carrying an unparsed search/play intent)
        if not is_compound or not any(w in low for w in ("search", "play", "watch", "find", "click", "type")):
            for key, url in KNOWN_SITES.items():
                if re.search(rf"\b{re.escape(key)}\b", low):
                    return {"kind": "open_url", "url": url, "prefer_chrome": prefer_chrome, "label": key.title()}
        # 6b. Common split/brand alias shortcuts (e.g. "open chat gpt")
        if re.search(r"\bchatgpt\b", low):
            return {"kind": "open_url", "url": "https://chatgpt.com", "prefer_chrome": prefer_chrome, "label": "ChatGPT"}

        # 7. Only bare "open chrome" (never short-circuit compound sentences like "open chrome for X and do Y")
        if _is_bare_browser_open(low) and "chrome" in low:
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


def build_classifier_prompt(
    command: str,
    active_title: str = "",
    installed_sample: Optional[List[str]] = None,
) -> str:
    """
    Build a KV-prefix-stable classifier prompt.
    Static rules, known sites, safe built-in apps, and safe hotkeys ALWAYS come first
    so repeated calls reuse the exact same KV cache prefix on Ollama / llama.cpp.
    Dynamic per-turn fields (installed sample, active window, user command) go last.
    """
    from app.desktop.app_agent import SAFE_HOTKEY_MAP

    static_prefix = (
        f"Known sites: {sorted(KNOWN_SITES.keys())}\n"
        f"Safe built-in apps: {sorted(SAFE_APPS.keys())}\n"
        f"Safe hotkeys: {sorted(SAFE_HOTKEY_MAP.keys())}\n"
        "Return ONLY ONE JSON object matching one of:\n"
        '- {"kind":"open_url","url":"https://...","label":"short name"}\n'
        '- {"kind":"open_app","app":"one from safe built-in apps","label":"short name"}\n'
        '- {"kind":"open_desktop_app","app":"exact name from installed desktop apps","label":"short name"}\n'
        '- {"kind":"uia_click","label":"exact button/menu text in active window"}\n'
        '- {"kind":"hotkey","hotkey":"one from safe hotkeys"}\n'
        '- {"kind":"clarify","message":"one concise question asking what app/project/target the user meant"}\n'
        '- {"kind":"none"}\n'
    )
    apps_line = f"Installed desktop apps: {list(installed_sample or [])}\n"
    ctx_line = f'Active window title: "{active_title[:80]}"\n' if active_title else ""
    return f'{static_prefix}{apps_line}{ctx_line}User command: "{command}"'


def classify_action_with_ollama(llm, command: str, active_title: str = "") -> Optional[Dict[str, Any]]:
    """Fast single-pass structured JSON classifier (no thinking stall, KV-prefix stable, schema-constrained)."""
    from app.desktop.app_agent import SAFE_HOTKEY_MAP
    from app.llm.schemas import action_classifier_schema

    installed = discover_start_menu_apps()
    # Keep prompt compact for 4 GB VRAM budget, prioritizing apps lexically matching the command
    cmd_tokens = {t for t in re.findall(r"[a-z0-9]+", (command or "").lower()) if len(t) >= 2}
    eligible = [k for k in installed.keys() if 3 <= len(k) <= 32]
    eligible.sort(
        key=lambda k: (
            -sum(1 for t in cmd_tokens if t in k or k in t),
            k,
        )
    )
    installed_sample = eligible[:36]
    prompt = build_classifier_prompt(
        command=command,
        active_title=active_title,
        installed_sample=installed_sample,
    )
    schema = action_classifier_schema(
        safe_apps=list(SAFE_APPS.keys()),
        safe_hotkeys=list(SAFE_HOTKEY_MAP.keys()),
    )
    try:
        fast_fn = getattr(llm, "generate_fast_json", None)
        if callable(fast_fn):
            try:
                raw = fast_fn(
                    prompt=prompt,
                    system_prompt="Output strict JSON only. No explanations, no markdown.",
                    json_schema=schema,
                )
            except TypeError:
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
