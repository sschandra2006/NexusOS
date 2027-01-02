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
    "redo": ["ctrl", "y"],
    "ctrl+y": ["ctrl", "y"],
    "new tab": ["ctrl", "t"],
    "ctrl+t": ["ctrl", "t"],
    "close tab": ["ctrl", "w"],
    "ctrl+w": ["ctrl", "w"],
    "reopen tab": ["ctrl", "shift", "t"],
    "ctrl+shift+t": ["ctrl", "shift", "t"],
    "next tab": ["ctrl", "tab"],
    "ctrl+tab": ["ctrl", "tab"],
    "previous tab": ["ctrl", "shift", "tab"],
    "ctrl+shift+tab": ["ctrl", "shift", "tab"],
    "refresh": ["ctrl", "r"],
    "ctrl+r": ["ctrl", "r"],
    "back": ["alt", "left"],
    "alt+left": ["alt", "left"],
    "forward": ["alt", "right"],
    "alt+right": ["alt", "right"],
    "address bar": ["ctrl", "l"],
    "ctrl+l": ["ctrl", "l"],
    "find": ["ctrl", "f"],
    "ctrl+f": ["ctrl", "f"],
    "scroll top": ["ctrl", "home"],
    "scroll bottom": ["ctrl", "end"],
    "copy url": ["ctrl", "c"],
    "zoom in": ["ctrl", "="],
    "zoom out": ["ctrl", "-"],
    "reset zoom": ["ctrl", "0"],
    "print": ["ctrl", "p"],
    "bookmark": ["ctrl", "d"],
    "hard reload": ["ctrl", "shift", "r"],
    "devtools": ["ctrl", "shift", "i"],
    "captions": ["c"],
    "theater mode": ["t"],
    "miniplayer": ["i"],
    "fullscreen": ["f"],
    "speed up": ["shift", "."],
    "slow down": ["shift", ","],
    "new slide": ["ctrl", "m"],
    "bold": ["ctrl", "b"],
    "enter": ["enter"],
    "tab": ["tab"],
    "escape": ["esc"],
    "esc": ["esc"],
    "space": ["space"],
}

_MEDIA_ALIASES: Dict[str, str] = {
    "play": "play_pause",
    "pause": "play_pause",
    "pause video": "play_pause",
    "pause song": "play_pause",
    "pause music": "play_pause",
    "pause it": "play_pause",
    "resume": "play_pause",
    "resume video": "play_pause",
    "resume song": "play_pause",
    "resume music": "play_pause",
    "play video": "play_pause",
    "play song": "play_pause",
    "play music": "play_pause",
    "stop music": "play_pause",
    "stop song": "play_pause",
    "mute": "mute",
    "unmute": "mute",
    "mute audio": "mute",
    "mute sound": "mute",
    "volume up": "volume_up",
    "louder": "volume_up",
    "increase volume": "volume_up",
    "turn up volume": "volume_up",
    "volume down": "volume_down",
    "quieter": "volume_down",
    "decrease volume": "volume_down",
    "turn down volume": "volume_down",
    "next track": "next_track",
    "next song": "next_track",
    "next video": "next_track",
    "previous track": "prev_track",
    "previous song": "prev_track",
    "take screenshot": "screenshot",
    "screenshot": "screenshot",
}

_LEADING_FILLER_RE = re.compile(
    r"^(?:(?:um+|uh+|erm+|er+|well|so|actually|you know|i mean|hey|hi|hello|yo|ok|okay|nexus|please|can you|could you|would you)\b[\s,!.:-]*)+",
    flags=re.IGNORECASE,
)

_KNOWN_SITE_SEARCH_NAMES = frozenset({
    "github", "maps", "google maps", "reddit", "stackoverflow",
    "stack overflow", "wikipedia", "gmail", "drive", "google drive", "youtube",
})
_KNOWN_WEB_NAMES = _KNOWN_SITE_SEARCH_NAMES | frozenset({
    "google", "calendar", "linkedin", "cloudflare", "instagram", "twitter",
    "x.com", "spotify", "netflix", "whatsapp", "chatgpt", "amazon", "localhost",
})
_SAFE_INFO_GUARD_RE = re.compile(
    r"^(?:explain|what\s+(?:is|are|does|do)|why\s+(?:is|are|does|do|did)|who\s+invented|"
    r"how\s+(?:do\s+i|to|does)|compare|write\s+(?:a|an)\s+(?:email|reply|essay|story|poem|letter|summary|function|script)|"
    r"draft\s+(?:a|an)|translate|list\s+\d+)\b",
    flags=re.IGNORECASE,
)
_TYPE_VERB_PAT = r"(?:type|write|enter|insert|put|dictate)"
_TYPE_TARGETS_PAT = r"(?:notepad|word|excel|powerpoint|vscode|vs code|chrome|antigravity|anti-gravity|anti gravity|this app|current window)"
_CREATIVE_TYPE_EXCLUSIONS = (
    "essay", "email", "resume", "letter", "poem", "story", "summary",
    "reply", "code for", "report", "document", "article", "presentation",
    "spreadsheet", "budget", "heading",
)


def _parse_antigravity_task(text: str, active_title: str = "") -> Optional[Dict[str, Any]]:
    """Parse Antigravity prompts, project switching, model switching, and STT-garbled forms."""
    low = text.lower().strip()
    title_low = (active_title or "").lower()
    norm = re.sub(r"\banti[\s-]+gravity\b", "antigravity", text, flags=re.IGNORECASE)
    norm = re.sub(r"\bantigrav\b", "antigravity", norm, flags=re.IGNORECASE)
    nlow = norm.lower().strip().rstrip("!.?,;:")

    # Don't steal bare app opens / window controls
    if re.fullmatch(
        r"(?:open|launch|start|bring up|fire up|switch to|focus|minimize|maximize|restore|close)\s+(?:the\s+)?antigravity(?:\s+(?:app|desktop\s+app|window|program|website|in\s+this\s+desktop|in\s+chrome))*",
        nlow,
    ):
        return None

    # 1. Model switching inside Antigravity ("switch model to gemini in antigravity")
    mm = re.search(r"(?:switch|change|set|select|use)\s+(?:the\s+)?model\s+(?:to\s+)?([a-z0-9 .-]+?)(?:\s+in\s+antigravity)?$", nlow)
    if mm and ("antigravity" in nlow or "antigravity" in title_low):
        return {"kind": "agy_task", "subkind": "switch_model", "model": mm.group(1).strip(), "prompt": f"Switch model to {mm.group(1).strip()}"}

    # 2. New conversation in Antigravity ("new conversation in antigravity for NexusOS")
    nc = re.search(r"^new\s+conversation\s+in\s+antigravity(?:\s+(?:for|in)\s+(?:the\s+)?(?:project\s+)?(.+))?$", norm, flags=re.IGNORECASE)
    if nc:
        proj = (nc.group(1) or "").strip(" .,'\"")
        return {"kind": "agy_task", "subkind": "new_conversation", "project": proj, "prompt": f"New conversation{f' for project {proj}' if proj else ''}"}

    # 3. Open / switch to / select project ("open project content-ai in antigravity", "select distributor project and prompt ...")
    pm_and = re.match(
        r"^(?:select|open|switch\s+to|go\s+to)\s+(?:the\s+)?(?:project\s+)?([a-z0-9 _-]+?)\s*(?:project)?\s+(?:and|then)\s+(?:prompt|execute|run|ask|tell|enter|type)\s+(.+)$",
        norm,
        flags=re.IGNORECASE,
    )
    if pm_and and ("antigravity" in nlow or "antigravity" in title_low or "project" in nlow):
        proj = pm_and.group(1).strip(" .,'\"")
        prompt = pm_and.group(2).strip(" .,'\"")
        return {"kind": "agy_task", "subkind": "project_prompt", "project": proj, "prompt": prompt}

    pm = re.match(
        r"^(?:open|switch\s+to|select|go\s+to)\s+(?:the\s+)?project\s+([a-z0-9 _-]+?)(?:\s+in\s+antigravity)?[.!?,]*$",
        norm,
        flags=re.IGNORECASE,
    )
    if pm:
        proj = pm.group(1).strip(" .,'\"")
        return {"kind": "agy_task", "subkind": "open_project", "project": proj, "prompt": f"Open project {proj}"}

    # 4. Direct "in/with/ask/tell antigravity ..."
    agy_m = re.match(r"^(?:in|with|ask|tell)\s+antigravity\s*(?:to|,|:)?\s+(.+)$", norm, flags=re.IGNORECASE)
    if agy_m:
        task_prompt = agy_m.group(1).strip().rstrip("!.?,;")
        if task_prompt:
            proj = ""
            # Handle "in antigravity open <proj> and execute <prompt>"
            mp = re.match(r"^(?:open|select|switch\s+to)\s+(?:project\s+)?([a-z0-9 _-]+?)\s+and\s+(?:execute|run|prompt)\s+(.+)$", task_prompt, flags=re.IGNORECASE)
            if mp:
                proj = mp.group(1).strip()
                task_prompt = mp.group(2).strip()
            return {"kind": "agy_task", "prompt": task_prompt, "project": proj}

    # 5. Mid-sentence / phrased / STT-garbled prompts targeting Antigravity or Gemini
    #    Handles: "I exhumed the prompt hello in anti gravity for the project NEXUS."
    #             "you prompt hello in the project NEXUS."
    #             "use gemini model and run show status in anti-gravity!"
    #             "execute check git status with gemini in Antigravity!"
    #             "run prompt hello using gemini for NexusOS"
    if "antigravity" in nlow or ("gemini" in nlow and re.search(r"\b(?:prompt|execute|run)\b", nlow)):
        # Extract optional model
        model = "gemini" if "gemini" in nlow else ""
        # Extract optional project
        proj = ""
        proj_m = re.search(
            r"\b(?:for|in|to)\s+(?:the\s+)?(?:opened\s+)?project\s+([a-z0-9 _-]+?)(?:\s+and\b|[.!?,]|$)",
            norm,
            flags=re.IGNORECASE,
        )
        if not proj_m:
            proj_m = re.search(
                r"\bproject\s+(?:to\s+(?:the\s+)?|is\s+|named\s+)?([a-z0-9 _-]+?)(?:\s+and\b|\s+then\b|[.!?,]|$)",
                norm,
                flags=re.IGNORECASE,
            )
        if proj_m:
            proj = proj_m.group(1).strip()
        elif re.search(r"\bin\s+(NEXUS|NexusOS)\b", norm, flags=re.IGNORECASE):
            proj = re.search(r"\bin\s+(NEXUS|NexusOS)\b", norm, flags=re.IGNORECASE).group(1)

        phrased_m = re.search(
            r"(?:(?:i\s+)?(?:exhumed|assumed|execute|tried\s+to\s+give|give|send|run|enter|you)\s+)?(?:the\s+|a\s+)?(?:prompt|command)\s+(.+?)(?:\s+(?:in|to|with|for)\s+(?:antigravity|the\s+project|project|using\s+gemini|with\s+gemini)|[.!?,]*$)",
            norm,
            flags=re.IGNORECASE,
        )
        if not phrased_m:
            phrased_m = re.search(
                r"(?:execute|run|type|enter|send)\s+(.+?)(?:\s+(?:with|using)\s+gemini|\s+(?:in|to)\s+antigravity|\s+for\s+(?:the\s+)?project\s+|[.!?,]*$)",
                norm,
                flags=re.IGNORECASE,
            )
        if phrased_m:
            task_prompt = phrased_m.group(1).strip(" .,'\"")
            task_prompt = re.sub(r"\s+(?:in|to|with)\s+antigravity.*$", "", task_prompt, flags=re.IGNORECASE).strip()
            task_prompt = re.sub(r"\s+(?:with|using)\s+gemini.*$", "", task_prompt, flags=re.IGNORECASE).strip()
            task_prompt = re.sub(r"\s+(?:for|in|on)\s+(?:the\s+)?(?:opened\s+)?project.*$", "", task_prompt, flags=re.IGNORECASE).strip()
            task_prompt = re.sub(r"\s+(?:and\s+)?(?:press|hit)?\s*(?:enter|return|submit)$", "", task_prompt, flags=re.IGNORECASE).strip(" .,'\"")
            if task_prompt and task_prompt.lower() not in {"hello in", "to", "it"}:
                return {"kind": "agy_task", "prompt": task_prompt, "project": proj, "model": model}

    # 6. Project-scoped prompt even when "antigravity" was dropped by Whisper:
    #    - "you prompt hello in the project NEXUS."
    #    - "For the project NEXUS and give a prompt hello"
    proj_only = re.search(
        r"(?:prompt|execute)\s+(.+?)\s+(?:in|for)\s+(?:the\s+)?project\s+([a-z0-9 _-]+)[.!?,]*$",
        norm,
        flags=re.IGNORECASE,
    )
    if proj_only:
        return {"kind": "agy_task", "prompt": proj_only.group(1).strip(" .,'\""), "project": proj_only.group(2).strip()}

    proj_rev = re.search(
        r"(?:for|in|on)\s+(?:the\s+)?(?:opened\s+)?project\s+([a-z0-9 _-]+?)(?:\s+and|,|\s+then)?\s*(?:give|send|run|execute|type|enter)?\s*(?:a|the)?\s*prompt\s+(.+?)[.!?,]*$",
        norm,
        flags=re.IGNORECASE,
    )
    if proj_rev:
        return {"kind": "agy_task", "prompt": proj_rev.group(2).strip(" .,'\""), "project": proj_rev.group(1).strip()}

    return None


def parse_in_app_command(command: str, active_title: str = "") -> Optional[Dict[str, Any]]:
    """Detect structured in-app actions targeting either the active window or a named app."""
    raw_text = (command or "").strip()
    text = _LEADING_FILLER_RE.sub("", raw_text).strip() or raw_text
    low = text.lower()
    if not low:
        return None
    norm_low = re.sub(r"[.!?,]+$", "", low).strip()
    title_low = (active_title or "").lower()

    # 0. Do not hijack informational questions / writing requests into desktop actions
    if _SAFE_INFO_GUARD_RE.match(text) and "antigravity" not in low and "anti-gravity" not in low and "anti gravity" not in low:
        return None

    # 1. Antigravity tasks (direct, mid-sentence, project switch, Gemini model, STT-garbled)
    agy = _parse_antigravity_task(text, active_title=active_title)
    if agy is not None:
        return agy

    # 1a. Existing Chrome fast search (reuses already-open Chrome via Ctrl+T without needing CDP 9222!)
    #     Matches: "Use the existing Chrome and search word Sanji"
    #              "Use this Chrome I have already opened the app for you use it and search Sunday"
    ext_chrome_m = re.search(
        r"\buse\s+(?:this|the\s+existing|the\s+opened|my\s+open|existing)\s+chrome\b.*\b(?:search|google|look\s+up)\s+(?:(?:for|the\s+word|word|about)\s+)?(.+?)[.!?,]*$",
        text,
        flags=re.IGNORECASE,
    )
    if ext_chrome_m:
        query = ext_chrome_m.group(1).strip(" .,'\"")
        if query and query.lower() not in {"it", "something", "anything"}:
            return {"kind": "existing_chrome_search", "query": query}

    # 1a-ii. Play a visible video/song/track/movie/episode/podcast/stream on ANY open website in Chrome!
    #        Matches: "Play this boom boom video", "Play that stranger things episode", "Watch the dune movie"
    media_on_page_m = re.match(
        r"^(?:play|open|click|watch|listen\s+to)\s+(?:this|that|the)\s+(.+?)\s+(?:video|song|track|trailer|short|movie|episode|podcast|show|stream|clip|music)(?:\s+(?:on\s+[a-z0-9 ]+|in\s+[a-z0-9 ]+|here|now))?[.!?,]*$",
        text,
        flags=re.IGNORECASE,
    )
    _MEDIA_SITE_TOKENS = ("youtube", "chrome", "edge", "firefox", "comet", "spotify", "netflix", "vimeo", "soundcloud", "twitch", "prime", "hotstar", "jiocinema", "dailymotion", "podcast")
    if media_on_page_m and (
        any(tok in title_low for tok in _MEDIA_SITE_TOKENS)
        or any(tok in low for tok in ("youtube", "video", "song", "track", "movie", "episode", "podcast", "stream", "clip"))
    ):
        v_query = media_on_page_m.group(1).strip(" .,'\"")
        if v_query and v_query.lower() not in {"first", "next", "current", "existing"}:
            kind_out = "play_youtube_on_page" if ("youtube" in title_low or "youtube" in low) else "play_media_on_page"
            return {"kind": kind_out, "query": v_query}

    # 1b. Paint / Drawing / Image generation (uses Pillow; honest message when MS Paint isn't installed)
    draw_m = re.match(
        r"^(?:(?:open|launch|start)\s+(?:ms\s+)?paint\s+(?:and|then|,)?\s*(?:make\s+it\s+)?)?(?:change\s+color\s+to\s+([a-z]+)\s+and\s+)?(?:select\s+the\s+[a-z]+\s+tool\s+and\s+)?draw\s+(?:a|an|the)?\s*(.+?)(?:\s+in\s+(?:ms\s+)?paint)?[.!?,]*$",
        text,
        flags=re.IGNORECASE,
    )
    if draw_m:
        color_hint = (draw_m.group(1) or "").strip()
        subject = (draw_m.group(2) or "").strip(" .,'\"")
        if subject:
            return {"kind": "create_drawing", "subject": subject, "color": color_hint}
    if re.fullmatch(r"(?:open|launch|start)\s+(?:ms\s+)?paint(?:\s+app)?", norm_low):
        if shutil.which("mspaint") is None:
            return {"kind": "paint_unavailable"}

    # 1c. Word document / Notepad creative file generation (python-docx / txt)
    doc_word_m = re.match(
        r"^(?:open\s+word\s+(?:and|then|,)?\s*)?(?:prepare|write|create|draft|make)\s+(?:a|an|the)?\s*(?:project\s+|technical\s+|short\s+|detailed\s+|brief\s+|full\s+|formal\s+)?(document|essay|report|resume|cover\s+letter|letter|article)\s+(?:about|on|for|regarding)\s+(.+?)(?:\s+in\s+word)?[.!?,]*$",
        text,
        flags=re.IGNORECASE,
    )
    if doc_word_m and ("word" in low or "word" in title_low or doc_word_m.group(1).lower() in {"document", "report", "resume", "cover letter"}):
        return {"kind": "create_document", "doc_kind": doc_word_m.group(1).lower().strip(), "topic": doc_word_m.group(2).strip(" .,'\"")}

    doc_note_m = re.match(
        r"^(?:open\s+notepad\s+(?:and|then|,)?\s*)?(?:write|draft|create)\s+(?:a|an)?\s*(poem|story|essay|note|letter)\s+(?:about|on|for)\s+(.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if doc_note_m and ("notepad" in low or "notepad" in title_low):
        return {"kind": "create_text_file", "doc_kind": doc_note_m.group(1).lower().strip(), "topic": doc_note_m.group(2).strip(" .,'\"")}

    # 1d. Snipping Tool + screenshot fast-path
    if re.fullmatch(r"(?:open|use)\s+snipping\s+tool(?:\s+and\s+(?:take|capture)\s+(?:a\s+)?screenshot)?", norm_low):
        return {"kind": "media", "action": "screenshot", "label": "screenshot"}

    # 1e. Safe Calculator arithmetic ("open calculator and calculate 25 times 4" / "calculate 12 + 8")
    calc_m = re.match(
        r"^(?:open\s+(?:calculator|calc)\s+(?:and|then|,)?\s*)?(?:calculate|compute|evaluate)\s+(.+)$",
        norm_low,
    )
    if calc_m:
        return {"kind": "safe_math", "expression": calc_m.group(1).strip(), "open_calc": "calculator" in norm_low or "calc" in norm_low}

    # 1f. Safe File Explorer folder creation (confined to personal/documents/)
    fld_m = re.match(
        r"^(?:open\s+(?:file\s+)?explorer\s+(?:and|then|,)?\s*)?(?:create|make)\s+(?:a\s+)?(?:new\s+)?folder\s+(?:called|named)\s+(.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if fld_m:
        return {"kind": "create_folder", "name": fld_m.group(1).strip(" .,'\"")}

    # 1g. Save-As / New slide about <topic>
    save_as_m = re.match(r"^save\s+(?:this\s+|the\s+)?(?:document|drawing|file|image|presentation|spreadsheet)?\s*as\s+([^\s]+)$", norm_low)
    if save_as_m:
        return {"kind": "save_as", "filename": save_as_m.group(1).strip(" .,'\"")}
    if re.match(r"^(?:create|add|make)\s+(?:a\s+)?new\s+slide\b", norm_low):
        return {"kind": "hotkey", "keys": SAFE_HOTKEY_MAP["new slide"], "label": "new slide"}

    # 2. Type text into named app ("in notepad type hello world" / "type hello in notepad") or active window
    #    Skip creative writing nouns AND compound "write X, and save it" chains so they never type instructions literally!
    type_named = re.match(
        rf"^(?:open|in)\s+({_TYPE_TARGETS_PAT})\s*(?:and|,|:)?\s*{_TYPE_VERB_PAT}\s+(.+)$",
        text,
        flags=re.IGNORECASE,
    )
    if type_named:
        target = type_named.group(1).lower().strip()
        content = type_named.group(2).strip().strip('"\'')
        if not any(w in content.lower() for w in _CREATIVE_TYPE_EXCLUSIONS) and not re.search(
            r"(?:,|\band\b)\s*(?:save|close|print|send|press|click)\b", content, flags=re.IGNORECASE
        ):
            return {"kind": "type_text", "target": target, "text": content}

    type_inverted = re.match(
        rf"^{_TYPE_VERB_PAT}\s+(?:text\s+)?(.+?)\s+(?:in|into)\s+({_TYPE_TARGETS_PAT})[.!?,]*$",
        text,
        flags=re.IGNORECASE,
    )
    if type_inverted:
        content = type_inverted.group(1).strip().strip('"\'')
        target = type_inverted.group(2).lower().strip()
        if content and not any(w in content.lower() for w in _CREATIVE_TYPE_EXCLUSIONS) and not re.search(
            r"(?:,|\band\b)\s*(?:save|close|print|send|press|click)\b", content, flags=re.IGNORECASE
        ):
            return {"kind": "type_text", "target": target, "text": content}

    type_active = re.match(rf"^{_TYPE_VERB_PAT}\s+(?:text\s+)?(.+)$", text, flags=re.IGNORECASE)
    _META_TYPE_EXCLUSIONS = ("in the website", "on the website", "in this website", "on the page", "in the page", "on this page", "a video in", "the video in")
    if type_active and not any(w in low for w in _CREATIVE_TYPE_EXCLUSIONS) and not any(m in low for m in _META_TYPE_EXCLUSIONS):
        content = type_active.group(1).strip().strip('"\'')
        if not re.search(r"(?:,|\band\b)\s*(?:save|close|print|send|press|click)\b", content, flags=re.IGNORECASE):
            return {"kind": "type_text", "target": "active", "text": content}

    # 3. Click named button/control via Windows UI Automation
    click_m = re.match(r"^click\s+(?:the\s+|on\s+)?(.+?)(?:\s+button|\s+menu|\s+tab)?$", text, flags=re.IGNORECASE)
    if click_m and "practice" not in low:
        label = click_m.group(1).strip(" .,'\"")
        if label and len(label) <= 60:
            return {"kind": "uia_click", "label": label}

    # 4. Find text on active page/app: "find fastapi on page" (NEVER steal "find X in github/reddit/maps"!)
    find_m = re.match(r"^find\s+(.+?)(?:\s+(?:on|in)\s+(?:this\s+)?(?:page|tab|screen|window|app))?$", norm_low)
    if find_m:
        query = find_m.group(1).strip(" .,'\"")
        site_tail = re.search(r"\s+(?:on|in)\s+([a-z ]+)$", query)
        is_site_search = bool(site_tail and site_tail.group(1).strip() in _KNOWN_SITE_SEARCH_NAMES)
        if query and not is_site_search and len(query) <= 80 and query not in {"youtube", "google", "it", "something"}:
            return {"kind": "find_in_page", "text": query}

    # 5. Active YouTube / browser media playback shortcuts (works even without Chrome CDP!)
    if "youtube" in title_low:
        if norm_low in {"fullscreen", "full screen", "exit fullscreen", "toggle fullscreen"}:
            return {"kind": "hotkey", "keys": ["f"], "label": "YouTube fullscreen"}
        if norm_low in {"skip forward", "forward 10 seconds", "skip 10 seconds", "fast forward"}:
            return {"kind": "hotkey", "keys": ["l"], "label": "YouTube skip forward"}
        if norm_low in {"rewind", "back 10 seconds", "go back 10 seconds"}:
            return {"kind": "hotkey", "keys": ["j"], "label": "YouTube rewind"}
        if norm_low in {"mute", "unmute", "mute video", "mute tab"}:
            return {"kind": "hotkey", "keys": ["m"], "label": "YouTube mute"}
        if norm_low in {"turn on captions", "captions", "captions on", "captions off", "turn off captions", "subtitles", "turn on subtitles", "subtitles off", "turn off subtitles"}:
            return {"kind": "hotkey", "keys": ["c"], "label": "YouTube captions"}
        if norm_low in {"theater mode", "exit theater mode", "theatre mode"}:
            return {"kind": "hotkey", "keys": ["t"], "label": "YouTube theater mode"}
        if norm_low in {"miniplayer", "mini player", "exit miniplayer"}:
            return {"kind": "hotkey", "keys": ["i"], "label": "YouTube miniplayer"}
        if norm_low in {"speed up", "speed up video", "faster"}:
            return {"kind": "hotkey", "keys": ["shift", "."], "label": "YouTube speed up"}
        if norm_low in {"slow down", "slow down video", "slower"}:
            return {"kind": "hotkey", "keys": ["shift", ","], "label": "YouTube slow down"}
        if re.fullmatch(r"(?:play|pause|resume)(?:\s+(?:the\s+)?(?:song|video|music|it|this|that))?(?:\s+(?:that\s+is\s+)?(?:existing\s+)?(?:in|on)\s+(?:(?:this|the|following|current|active)\s+)+(?:chrome\s+)?tab)?", norm_low):
            return {"kind": "hotkey", "keys": ["k"], "label": "YouTube play/pause"}
    elif any(m in title_low for m in ("vlc", "media player", "netflix", "openshot", "davinci")):
        if norm_low in {"fullscreen", "full screen", "exit fullscreen", "toggle fullscreen"}:
            return {"kind": "hotkey", "keys": ["f"], "label": "Fullscreen"}

    # 6. Media / Volume / Screenshot fast-path (works system-wide, 0 LLM tokens)
    if norm_low in _MEDIA_ALIASES:
        # Don't steal bare ambiguous "play" when no media app/browser is active
        if norm_low == "play" and not any(m in title_low for m in ("youtube", "spotify", "netflix", "vlc", "media player", "music")):
            return None
        return {"kind": "media", "action": _MEDIA_ALIASES[norm_low], "label": norm_low}
    if re.fullmatch(r"(?:play|pause|resume)\s+(?:the\s+)?(?:song|video|music)(?:\s+(?:that\s+is\s+)?(?:existing\s+)?(?:in|on)\s+(?:(?:this|the|following|current|active)\s+)+(?:chrome\s+)?tab)?", norm_low):
        return {"kind": "media", "action": "play_pause", "label": norm_low}

    # 7. Window management fast-path (never steal "go to youtube" or compound "go to github and open ...")
    win_sw = re.match(r"^(?:switch\s+to|focus(?:\s+to)?|go\s+to)\s+(?:the\s+)?(.+?)(?:\s+window|\s+app)?$", norm_low)
    if win_sw:
        target = win_sw.group(1).strip()
        is_go_to_web = norm_low.startswith("go to ") and (
            target in _KNOWN_WEB_NAMES or any(c in target for c in (" and ", " then ", "http"))
        )
        if target and not is_go_to_web and " and " not in target and target not in {"page", "tab", "site", "website"} and "http" not in target:
            return {"kind": "window_manage", "action": "focus", "title_query": target}
    if norm_low in {"minimize window", "minimize this window", "minimize app", "minimize"}:
        return {"kind": "window_manage", "action": "minimize", "title_query": ""}
    if norm_low in {"maximize window", "maximize this window", "maximize app", "maximize"}:
        return {"kind": "window_manage", "action": "maximize", "title_query": ""}
    if norm_low in {"restore window", "unmaximize"}:
        return {"kind": "window_manage", "action": "restore", "title_query": ""}
    if norm_low in {"close window", "close this window", "close app"}:
        return {"kind": "window_manage", "action": "close", "title_query": ""}

    # 8. Safe allowlisted hotkeys & tab navigation
    _SHORT_HOTKEYS = {
        "save": "save", "save file": "save", "save it": "save", "save project": "save",
        "copy": "copy", "copy this": "copy", "copy that": "copy", "copy it": "copy",
        "copy url": "copy url", "copy link": "copy url",
        "paste": "paste", "paste this": "paste", "paste that": "paste", "paste it": "paste",
        "undo": "undo", "undo that": "undo",
        "redo": "redo", "redo that": "redo",
        "select all": "select all",
        "new tab": "new tab", "open new tab": "new tab",
        "close tab": "close tab", "close this tab": "close tab", "close current tab": "close tab",
        "reopen tab": "reopen tab", "reopen closed tab": "reopen tab", "restore tab": "reopen tab",
        "next tab": "next tab", "switch tab": "next tab", "switch to next tab": "next tab",
        "previous tab": "previous tab", "prev tab": "previous tab", "last tab": "previous tab",
        "refresh": "refresh", "reload": "refresh", "refresh page": "refresh", "reload page": "refresh",
        "hard reload": "hard reload", "force refresh": "hard reload",
        "go back": "back", "navigate back": "back",
        "go forward": "forward", "navigate forward": "forward",
        "address bar": "address bar", "focus address bar": "address bar",
        "zoom in": "zoom in", "zoom out": "zoom out", "reset zoom": "reset zoom",
        "print": "print", "print this page": "print", "print page": "print", "print document": "print",
        "bookmark": "bookmark", "bookmark this page": "bookmark",
        "devtools": "devtools", "open devtools": "devtools", "inspect page": "devtools",
        "new slide": "new slide", "create new slide": "new slide",
        "bold": "bold", "bold this text": "bold",
        "scroll to top": "scroll top", "go to top": "scroll top",
        "scroll to bottom": "scroll bottom", "go to bottom": "scroll bottom",
        "press enter": "enter",
    }
    if norm_low in _SHORT_HOTKEYS:
        hk = _SHORT_HOTKEYS[norm_low]
        return {"kind": "hotkey", "keys": SAFE_HOTKEY_MAP[hk], "label": norm_low}
    tab_num = re.fullmatch(r"(?:switch|go)\s+to\s+tab\s+([1-9])", norm_low)
    if tab_num:
        return {"kind": "hotkey", "keys": ["ctrl", tab_num.group(1)], "label": norm_low}
    hk_m = re.match(r"^(?:press|hit)\s+([a-z0-9+ ]+)$", norm_low)
    if hk_m:
        key_phrase = hk_m.group(1).strip()
        if key_phrase in SAFE_HOTKEY_MAP:
            return {"kind": "hotkey", "keys": SAFE_HOTKEY_MAP[key_phrase], "label": key_phrase}
    if norm_low in {"scroll down", "scroll up"}:
        return {"kind": "scroll", "delta": -4 if "down" in norm_low else 4}

    # 9. Inspect controls inside the active window
    if any(p in low for p in ("list buttons", "show buttons", "show controls", "inspect window", "what buttons", "controls in this app")):
        return {"kind": "uia_inspect"}

    return None


_DWMWA_CLOAKED = 14
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_FOREGROUND_SETTLE_TIMEOUT_SEC = 0.15
_FOREGROUND_SETTLE_POLL_SEC = 0.01
_SELF_OVERLAY_TITLES = ("nexus floating", "nexus mic", "nexus pill")
_EXE_ALIAS_MAP: Dict[str, str] = {
    "google chrome": "chrome.exe",
    "chrome": "chrome.exe",
    "microsoft edge": "msedge.exe",
    "edge": "msedge.exe",
    "firefox": "firefox.exe",
    "vscode": "code.exe",
    "vs code": "code.exe",
    "visual studio code": "code.exe",
    "antigravity": "antigravity.exe",
    "word": "winword.exe",
    "excel": "excel.exe",
    "powerpoint": "powerpnt.exe",
    "notepad": "notepad.exe",
    "spotify": "spotify.exe",
    "vlc": "vlc.exe",
    "discord": "discord.exe",
    "explorer": "explorer.exe",
    "file explorer": "explorer.exe",
    "calculator": "calculatorapp.exe",
    "calc": "calculatorapp.exe",
}


def _is_window_cloaked(hwnd: int) -> bool:
    """Skip Windows 11 suspended/hidden UWP & virtual-desktop ghost windows (DeskDive focus.rs)."""
    if sys.platform != "win32" or not hwnd:
        return False
    try:
        import ctypes

        cloaked = ctypes.c_uint32(0)
        hr = ctypes.windll.dwmapi.DwmGetWindowAttribute(
            int(hwnd), _DWMWA_CLOAKED, ctypes.byref(cloaked), ctypes.sizeof(cloaked)
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def _window_process_exe(hwnd: int) -> str:
    """Resolve lowercased executable basename via QueryFullProcessImageNameW (DeskDive focus.rs)."""
    if sys.platform != "win32" or not hwnd:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        pid = wintypes.DWORD(0)
        ctypes.windll.user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = ctypes.windll.kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = wintypes.DWORD(len(buf))
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                full = buf.value or ""
                return full.replace("\\", "/").rsplit("/", 1)[-1].lower()
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception:
        pass
    return ""


def _focus_hwnd(hwnd: int, settle_timeout: float = _FOREGROUND_SETTLE_TIMEOUT_SEC) -> bool:
    """Restore & activate HWND, polling every 10 ms up to 150 ms until foreground settles."""
    if sys.platform != "win32" or not hwnd:
        return False
    import ctypes
    import time

    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
    user32.SetForegroundWindow(hwnd)
    deadline = time.monotonic() + max(0.0, settle_timeout)
    while time.monotonic() < deadline:
        if int(user32.GetForegroundWindow()) == int(hwnd):
            return True
        time.sleep(_FOREGROUND_SETTLE_POLL_SEC)
    return int(user32.GetForegroundWindow()) == int(hwnd)


def _find_window_by_keyword(keyword: str) -> Optional[int]:
    """Find a visible, non-cloaked, non-overlay window matching title OR executable basename."""
    if sys.platform != "win32":
        return None
    import win32gui  # type: ignore

    kw = keyword.lower().strip()
    want_exe = _EXE_ALIAS_MAP.get(kw, "")
    title_hit: Optional[int] = None
    exe_hit: Optional[int] = None

    def _enum(hwnd: int, _extra) -> bool:
        nonlocal title_hit, exe_hit
        if not win32gui.IsWindowVisible(hwnd) or _is_window_cloaked(hwnd):
            return True
        title = (win32gui.GetWindowText(hwnd) or "").lower()
        if any(tok in title for tok in _SELF_OVERLAY_TITLES):
            return True
        if title_hit is None and kw in title:
            title_hit = hwnd
            if not want_exe:
                return False
        if want_exe and exe_hit is None:
            exe = _window_process_exe(hwnd)
            if exe == want_exe:
                exe_hit = hwnd
        return True

    win32gui.EnumWindows(_enum, None)
    return exe_hit or title_hit


def _is_windows_locked() -> bool:
    """Return True if the Windows workstation desktop is currently locked (Win+L / no input desktop)."""
    if sys.platform != "win32":
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        DESKTOP_SWITCHDESKTOP = 0x0100
        hdesk = user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
        if not hdesk:
            return True
        user32.CloseDesktop(hdesk)
        return False
    except Exception:
        return False


def _find_antigravity_window_for_project(project_dir: str = "", project_name: str = "") -> Optional[int]:
    """Find an open Antigravity window matching the target project folder name (or any Antigravity window if none requested)."""
    if sys.platform != "win32":
        return None
    import win32gui  # type: ignore
    from pathlib import Path

    hints: List[str] = []
    if project_dir:
        base = Path(project_dir).name.lower().strip()
        if base:
            hints.append(base)
    if project_name:
        pn = project_name.lower().strip()
        if pn and pn not in hints:
            hints.append(pn)

    exact_hit: Optional[int] = None
    any_agy_hit: Optional[int] = None

    def _enum(hwnd: int, _extra) -> bool:
        nonlocal exact_hit, any_agy_hit
        if not win32gui.IsWindowVisible(hwnd) or _is_window_cloaked(hwnd):
            return True
        title = (win32gui.GetWindowText(hwnd) or "").lower()
        if any(tok in title for tok in _SELF_OVERLAY_TITLES):
            return True
        exe = _window_process_exe(hwnd)
        if exe == "antigravity.exe" or "antigravity" in title:
            if any_agy_hit is None:
                any_agy_hit = hwnd
            if hints and any(h in title for h in hints):
                exact_hit = hwnd
                return False
        return True

    win32gui.EnumWindows(_enum, None)
    return exact_hit or any_agy_hit


def execute_in_app_command(
    action: Dict[str, Any],
    active_hwnd: Optional[int] = None,
    active_title: str = "",
    dry_run: bool = False,
    llm=None,
    browser_engine=None,
    *,
    source: str = "desktop_ui",
    registry=None,
    allow_remote_edits: bool = False,
    agy_mode: str = "ui_first",
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    """Execute a parsed native in-app command safely using agy, UIA, SendInput, CDP, or local generators."""
    kind = action.get("kind")
    is_remote = (source or "").strip().lower() in {"mobile", "mobile_queue", "relay"}
    if dry_run:
        return {"ok": True, "dry_run": True, "action": action, "message": f"Would run in-app action: {kind}"}

    if is_remote and kind != "agy_task":
        return {
            "ok": False,
            "blocked": True,
            "provider": "policy_gate",
            "message": f"In-app GUI action '{kind}' requires local desktop confirmation (remote blocked).",
        }

    if kind in {"play_youtube_on_page", "play_media_on_page"}:
        v_query = str(action.get("query") or "").strip()
        if not v_query:
            return {"ok": False, "message": "No media title specified."}
        play_fn = getattr(browser_engine, "play_matching_media", None) or getattr(browser_engine, "play_matching_video", None)
        if play_fn is not None:
            res = play_fn(v_query)
            if res.get("ok"):
                prov = "cdp_youtube" if (kind == "play_youtube_on_page" or "youtube.com" in str(res.get("url", "")).lower()) else "cdp_media"
                return {
                    "ok": True,
                    "provider": prov,
                    "url": res.get("url", ""),
                    "message": res.get("message") or f"Playing '{v_query}'.",
                }
            # On non-YouTube sites, return honest site error instead of hijacking to YouTube search!
            if kind == "play_media_on_page":
                return {
                    "ok": False,
                    "provider": "cdp_media",
                    "message": str(res.get("error") or f"Could not find '{v_query}' on the open page."),
                }
        if kind == "play_media_on_page":
            return {
                "ok": False,
                "provider": "cdp_media",
                "message": "No controllable browser session attached on CDP 9222. Open the site through NEXUS Chrome first.",
            }
        # YouTube fallback: reuse attached Chrome tab if CDP is available, else open URL
        from urllib.parse import quote_plus
        from app.live.local_actions import _open_url

        s_url = f"https://www.youtube.com/results?search_query={quote_plus(v_query)}"
        if browser_engine is not None and getattr(browser_engine, "_is_cdp_alive", lambda: False)():
            out_cdp = browser_engine.open_url(s_url, new_tab=False)
            if out_cdp.get("ok"):
                return {"ok": True, "provider": "cdp_media", "url": s_url, "message": f"Opened YouTube search for '{v_query}'."}
        out = _open_url(s_url, prefer_chrome=True)
        return {
            "ok": bool(out.get("executed")),
            "provider": "local_action",
            "url": s_url,
            "message": f"Opened YouTube search for '{v_query}'.",
        }

    if kind == "existing_chrome_search":
        from urllib.parse import quote_plus

        query = str(action.get("query") or "").strip()
        if not query:
            return {"ok": False, "message": "No search query provided."}
        search_url = f"https://www.google.com/search?q={quote_plus(query)}"
        if sys.platform == "win32":
            chrome_hwnd = _find_window_by_keyword("google chrome") or _find_window_by_keyword("chrome")
            if chrome_hwnd:
                try:
                    import time
                    from app.desktop.win_input import send_hotkey, send_unicode_text

                    _focus_hwnd(int(chrome_hwnd))
                    time.sleep(0.18)
                    send_hotkey(["ctrl", "t"], expected_hwnd=int(chrome_hwnd))
                    time.sleep(0.15)
                    send_unicode_text(search_url, expected_hwnd=int(chrome_hwnd))
                    time.sleep(0.05)
                    send_hotkey(["enter"], expected_hwnd=int(chrome_hwnd))
                    return {
                        "ok": True,
                        "provider": "existing_chrome",
                        "url": search_url,
                        "message": f"Searched Google for '{query}' in your open Chrome window.",
                    }
                except Exception:
                    pass
        from app.live.local_actions import _open_url

        res = _open_url(search_url, prefer_chrome=True)
        return {
            "ok": bool(res.get("executed")),
            "provider": "local_action",
            "url": search_url,
            "message": f"Opened Google search: {query} in {res.get('browser', 'Chrome').title()}.",
        }

    # 0. Creative drawing / Word document / Notepad file / Safe math / Safe folder
    if kind == "paint_unavailable":
        return {
            "ok": False,
            "provider": "app_agent",
            "message": "Microsoft Paint is not installed on this PC. Say 'draw a house' (or circle/star/heart/smiley) to generate a PNG drawing with Pillow, or install Paint from the Microsoft Store.",
        }
    if kind == "create_drawing":
        from app.desktop.image_gen import generate_drawing

        return generate_drawing(
            str(action.get("subject") or "circle"),
            color=str(action.get("color") or ""),
            open_after=True,
        )
    if kind == "create_document":
        from app.desktop.doc_gen import generate_docx

        return generate_docx(
            str(action.get("topic") or "Untitled"),
            doc_kind=str(action.get("doc_kind") or "document"),
            llm=llm,
            open_after=True,
        )
    if kind == "create_text_file":
        from app.desktop.doc_gen import generate_text_file

        return generate_text_file(
            str(action.get("topic") or "Untitled"),
            doc_kind=str(action.get("doc_kind") or "note"),
            llm=llm,
            open_after=True,
        )
    if kind == "safe_math":
        from app.desktop.doc_gen import safe_eval_arithmetic

        res = safe_eval_arithmetic(str(action.get("expression") or ""))
        if action.get("open_calc") and sys.platform == "win32":
            try:
                subprocess.Popen(["calc.exe"], close_fds=True)
            except Exception:
                pass
        return res
    if kind == "create_folder":
        from app.desktop.doc_gen import create_safe_folder

        return create_safe_folder(str(action.get("name") or ""), open_after=True)
    if kind == "save_as":
        if sys.platform != "win32":
            return {"ok": False, "message": "Save-As hotkey is only supported on Windows."}
        try:
            import ctypes
            import time
            from app.desktop.win_input import send_hotkey, send_unicode_text

            target_hwnd = active_hwnd or int(ctypes.windll.user32.GetForegroundWindow())
            _focus_hwnd(int(target_hwnd))
            send_hotkey(["ctrl", "s"], expected_hwnd=int(target_hwnd))
            time.sleep(0.45)
            # Only type filename if a distinct Save dialog took foreground focus (never corrupt an already-saved document!)
            fg_after = int(ctypes.windll.user32.GetForegroundWindow())
            if fg_after and fg_after != int(target_hwnd):
                send_unicode_text(str(action.get("filename") or "output"), expected_hwnd=fg_after)
                send_hotkey(["enter"], expected_hwnd=fg_after)
                return {"ok": True, "provider": "win_input", "message": f"Triggered Save dialog with filename '{action.get('filename')}'."}
            return {"ok": True, "provider": "win_input", "message": "Triggered Ctrl+S (no separate Save dialog opened)."}
        except Exception as exc:
            return {"ok": False, "message": f"Save-As failed: {exc}"}

    # 1. Antigravity task: ALWAYS prefer typing + submitting inside an open Antigravity UI window;
    #    fall back to headless agy.exe CLI only if no Antigravity window is open or UI input fails.
    if kind == "agy_task":
        from pathlib import Path
        from app.core.hooks import redact_secrets

        prompt = str(action["prompt"])
        subkind = str(action.get("subkind") or "")
        proj_name = str(action.get("project") or "").strip()
        proj_dir = ""
        if proj_name:
            if registry is not None:
                spec = registry.get(proj_name)
                if not spec and not is_remote and proj_name.lower() in {"nexus", "nexusos"}:
                    from app.core.config import REPO_ROOT

                    spec = {"id": "nexusos", "local_path": str(REPO_ROOT), "enabled": True}
                if not spec:
                    return {
                        "ok": False,
                        "blocked": is_remote,
                        "provider": "policy_gate",
                        "message": f"Unknown or disabled project '{proj_name}' in projects_registry.json.",
                    }
                lp = str(spec.get("local_path") or "").strip()
                if lp:
                    if not Path(lp).exists():
                        return {"ok": False, "provider": "agy_cli", "message": f"Project path missing for '{proj_name}'."}
                    proj_dir = lp
            elif is_remote:
                return {
                    "ok": False,
                    "blocked": True,
                    "provider": "policy_gate",
                    "message": "Remote project dispatch requires an allowlisted ProjectsRegistry.",
                }

        agy_bin = shutil.which("agy")
        use_ui = (
            sys.platform == "win32"
            and (not is_remote or (agy_mode or "ui_first").strip().lower() == "ui_first")
            and subkind not in {"switch_model", "new_conversation"}
        )
        ui_fallback_note = ""
        if use_ui:
            if is_remote and _is_windows_locked():
                ui_fallback_note = " (PC locked -> headless fallback)"
            else:
                try:
                    import time
                    from app.desktop.win_input import send_hotkey, send_unicode_text

                    agy_hwnd: Optional[int] = None
                    if not proj_name and active_hwnd and (
                        _window_process_exe(int(active_hwnd)) == "antigravity.exe"
                        or "antigravity" in (active_title or "").lower()
                    ):
                        agy_hwnd = int(active_hwnd)
                    if not agy_hwnd:
                        agy_hwnd = _find_antigravity_window_for_project(proj_dir, proj_name)
                    if not agy_hwnd:
                        gui_exe = shutil.which("antigravity") or shutil.which("antigravity.exe")
                        if gui_exe:
                            subprocess.Popen([gui_exe, *([proj_dir] if proj_dir else [])], close_fds=True)
                            for _ in range(16):
                                time.sleep(0.5)
                                agy_hwnd = _find_antigravity_window_for_project(proj_dir, proj_name)
                                if agy_hwnd:
                                    break
                    if agy_hwnd:
                        _focus_hwnd(int(agy_hwnd))
                        time.sleep(0.3)
                        if subkind == "open_project":
                            return {
                                "ok": True,
                                "provider": "antigravity_ui",
                                "project": proj_name,
                                "message": f"Opened project '{proj_name or Path(proj_dir).name}' in Antigravity.",
                            }
                        # Focus agent/chat input box cleanly before typing
                        send_hotkey(["ctrl", "l"], expected_hwnd=int(agy_hwnd))
                        time.sleep(0.15)
                        count = send_unicode_text(prompt, expected_hwnd=int(agy_hwnd))
                        time.sleep(0.1)
                        send_hotkey(["enter"], expected_hwnd=int(agy_hwnd))
                        label = f"project '{proj_name}'" if proj_name else "Antigravity"
                        return {
                            "ok": True,
                            "provider": "antigravity_ui",
                            "project": proj_name,
                            "message": f"Opened {label}, typed prompt ({count} chars), and pressed Enter.",
                        }
                    ui_fallback_note = " (Antigravity window not found -> headless fallback)"
                except Exception as ui_exc:
                    ui_fallback_note = f" (UI unavailable -> headless fallback: {str(ui_exc)[:60]})"

        if not agy_bin:
            return {"ok": False, "provider": "agy_cli", "message": "agy.exe CLI not found on PATH."}
        actual_timeout = max(15, min(300, int(timeout_sec if is_remote else 45)))
        mode = "accept-edits" if (allow_remote_edits or not is_remote) else "plan"
        cmd_args = [
            agy_bin,
            "-p",
            prompt,
            "--mode",
            mode,
            "--output-format",
            "text",
            "--print-timeout",
            f"{actual_timeout}s",
        ]
        if proj_dir:
            cmd_args += ["--add-dir", proj_dir]
        try:
            proc = subprocess.run(
                cmd_args,
                capture_output=True,
                text=True,
                timeout=actual_timeout + 5,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            raw_out = (proc.stdout or proc.stderr or "").strip()
            safe_out, _ = redact_secrets(raw_out[:2800])
            msg = (safe_out or f"Dispatched to Antigravity ({mode}, exit {proc.returncode}).") + ui_fallback_note
            return {
                "ok": proc.returncode == 0,
                "provider": "agy_cli",
                "mode": mode,
                "project": proj_name,
                "message": msg,
            }
        except subprocess.TimeoutExpired:
            return {"ok": False, "provider": "agy_cli", "message": f"Antigravity timed out after {actual_timeout}s."}
        except Exception as exc:
            err_safe, _ = redact_secrets(str(exc)[:240])
            return {"ok": False, "provider": "agy_cli", "message": f"Antigravity dispatch failed: {err_safe}"}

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

    if kind == "find_in_page":
        if not target_hwnd:
            import ctypes

            target_hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        try:
            import time
            from app.desktop.win_input import send_hotkey, send_unicode_text

            _focus_hwnd(int(target_hwnd))
            send_hotkey(["ctrl", "f"], expected_hwnd=int(target_hwnd))
            time.sleep(0.12)
            send_unicode_text(str(action["text"]), expected_hwnd=int(target_hwnd))
            send_hotkey(["enter"], expected_hwnd=int(target_hwnd))
            return {"ok": True, "provider": "win_input", "message": f"Finding '{action['text']}' in active window."}
        except Exception as exc:
            return {"ok": False, "message": f"Find failed: {exc}"}

    if kind == "media":
        from app.agent.desktop_engine import _send_media_vk, _MEDIA_VK_MAP

        m_act = str(action.get("action") or "")
        if m_act == "screenshot":
            try:
                import time
                from app.core.config import get_settings
                from app.desktop.capture import capture_window_client_area

                out_dir = get_settings().resolve_vault_dir() / "desktop_artifacts"
                out_dir.mkdir(parents=True, exist_ok=True)
                data = capture_window_client_area(str(int(target_hwnd)))[0] if target_hwnd else None
                if data:
                    fp = out_dir / f"shot_{int(time.time())}.png"
                    fp.write_bytes(data)
                    return {"ok": True, "provider": "win_capture", "message": f"Saved screenshot to {fp.name}."}
                return {"ok": False, "message": "Could not capture active window screenshot."}
            except Exception as exc:
                return {"ok": False, "message": f"Screenshot failed: {exc}"}
        vk = _MEDIA_VK_MAP.get(m_act)
        if not vk:
            return {"ok": False, "message": f"Unknown media action '{m_act}'."}
        try:
            repeat = 3 if m_act in {"volume_up", "volume_down"} else 1
            _send_media_vk(vk, repeat=repeat)
            return {"ok": True, "provider": "win_media", "message": f"Executed {action.get('label', m_act)}."}
        except Exception as exc:
            return {"ok": False, "message": f"Media control failed: {exc}"}

    if kind == "window_manage":
        try:
            import ctypes

            w_act = str(action.get("action") or "")
            query = str(action.get("title_query") or "").strip()
            if query:
                hwnd = _find_window_by_keyword(query)
                if not hwnd:
                    return {"ok": False, "message": f"No window found matching '{query}'."}
            else:
                hwnd = target_hwnd or int(ctypes.windll.user32.GetForegroundWindow())
            if not hwnd:
                return {"ok": False, "message": "No active window."}
            if w_act in {"minimize", "maximize", "restore", "close"}:
                from app.desktop.capture import is_hwnd_elevated

                if is_hwnd_elevated(int(hwnd)):
                    return {"ok": False, "blocked": True, "message": f"Refusing to {w_act} an elevated/admin window."}
            if w_act == "focus":
                _focus_hwnd(int(hwnd))
                return {"ok": True, "provider": "win_window", "message": f"Switched to '{query or 'window'}'."}
            if w_act == "minimize":
                ctypes.windll.user32.ShowWindow(int(hwnd), 6)  # SW_MINIMIZE
                return {"ok": True, "provider": "win_window", "message": "Minimized window."}
            if w_act == "maximize":
                ctypes.windll.user32.ShowWindow(int(hwnd), 3)  # SW_MAXIMIZE
                return {"ok": True, "provider": "win_window", "message": "Maximized window."}
            if w_act == "restore":
                ctypes.windll.user32.ShowWindow(int(hwnd), 9)  # SW_RESTORE
                return {"ok": True, "provider": "win_window", "message": "Restored window."}
            if w_act == "close":
                buf = ctypes.create_unicode_buffer(256)
                ctypes.windll.user32.GetWindowTextW(int(hwnd), buf, 256)
                title_chk = (buf.value or "").lower()
                if any(tok in title_chk for tok in ("nexus —", "task manager", "windows security")):
                    return {"ok": False, "blocked": True, "message": "Refusing to close protected window."}
                ctypes.windll.user32.PostMessageW(int(hwnd), 0x0010, 0, 0)  # WM_CLOSE
                return {"ok": True, "provider": "win_window", "message": "Closed target window."}
        except Exception as exc:
            return {"ok": False, "message": f"Window action failed: {exc}"}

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
