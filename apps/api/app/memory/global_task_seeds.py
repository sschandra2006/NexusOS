from __future__ import annotations

"""
Compact global real-world task seeds & RAG task playbooks for NEXUS.

Purpose:
- Resolve common phrased voice commands locally (0 LLM tokens, < 10 ms)
  via exact + high-confidence TF-IDF/attention matching before escalating to an LLM.
- Seed LocalVectorStore with tiny, high-signal task playbooks so complex commands
  only inject the top-2 relevant snippets instead of bloated generic instructions.
"""

from typing import Any, Dict, List, Optional

from app.decision.attention import attention_scores

# Safe, non-destructive deterministic commands users say in many phrasings.
GLOBAL_TASK_SEEDS: List[Dict[str, Any]] = [
    {
        "id": "open_chrome",
        "phrases": ["open browser", "launch browser", "start browser", "open my chrome", "bring up chrome", "open my browser", "open my browser now"],
        "action": {"kind": "open_url", "url": "https://www.google.com", "prefer_chrome": True, "label": "Chrome"},
    },
    {
        "id": "open_gmail",
        "phrases": ["check my email", "check my emails", "check my mails", "open my inbox", "show my emails", "open gmail inbox", "over mails and check out my mails"],
        "action": {"kind": "open_url", "url": "https://mail.google.com", "prefer_chrome": True, "label": "Gmail"},
    },
    {
        "id": "open_youtube",
        "phrases": ["open youtube website", "go to youtube", "launch youtube"],
        "action": {"kind": "open_url", "url": "https://www.youtube.com", "prefer_chrome": True, "label": "YouTube"},
    },
    {
        "id": "open_github",
        "phrases": ["open my github", "go to github", "check github"],
        "action": {"kind": "open_url", "url": "https://github.com", "prefer_chrome": True, "label": "GitHub"},
    },
    {
        "id": "open_drive",
        "phrases": ["open google drive", "open my drive", "check my drive"],
        "action": {"kind": "open_url", "url": "https://drive.google.com", "prefer_chrome": True, "label": "Google Drive"},
    },
    {
        "id": "open_calendar",
        "phrases": ["open my calendar", "check my calendar", "show my schedule"],
        "action": {"kind": "open_url", "url": "https://calendar.google.com", "prefer_chrome": True, "label": "Google Calendar"},
    },
    {
        "id": "open_maps",
        "phrases": ["open google maps", "show maps", "launch maps"],
        "action": {"kind": "open_url", "url": "https://maps.google.com", "prefer_chrome": True, "label": "Google Maps"},
    },
    {
        "id": "open_whatsapp",
        "phrases": ["open whatsapp web", "check my whatsapp", "show whatsapp messages"],
        "action": {"kind": "open_url", "url": "https://web.whatsapp.com", "prefer_chrome": True, "label": "WhatsApp"},
    },
    {
        "id": "open_notepad",
        "phrases": ["open notes app", "start notepad", "launch notepad", "open text editor"],
        "action": {"kind": "open_app", "app": "notepad", "label": "Notepad"},
    },
    {
        "id": "open_calculator",
        "phrases": ["open calculator", "start calculator", "launch calc", "need calculator"],
        "action": {"kind": "open_app", "app": "calculator", "label": "Calculator"},
    },
    {
        "id": "open_explorer",
        "phrases": ["open my files", "open file manager", "show my folders", "open downloads folder"],
        "action": {"kind": "open_app", "app": "explorer", "label": "File Explorer"},
    },
    {
        "id": "open_settings",
        "phrases": ["open windows settings", "open system settings", "open pc settings"],
        "action": {"kind": "open_app", "app": "settings", "label": "Settings"},
    },
    {
        "id": "open_vscode",
        "phrases": ["open code editor", "open visual studio code", "start vs code", "launch vscode"],
        "action": {"kind": "open_app", "app": "vscode", "label": "VS Code"},
    },
]

# Compact task playbooks indexed into LocalVectorStore (pure TF-IDF, 0 MB extra model RAM).
GLOBAL_PLAYBOOK_DOCS: List[Dict[str, str]] = [
    {
        "source_id": "playbook:youtube",
        "title": "YouTube playback and search playbook",
        "text": "YouTube search uses https://www.youtube.com/results?search_query=QUERY. Active YouTube tab keys: k=play/pause, m=mute, f=fullscreen, l=+10s, j=-10s. Do not ask the user to click manually if browser_act or hotkey can toggle it.",
    },
    {
        "source_id": "playbook:chrome",
        "title": "Chrome browser tab navigation playbook",
        "text": "Chrome shortcuts: ctrl+t new tab, ctrl+w close tab, ctrl+shift+t reopen closed tab, ctrl+tab next tab, ctrl+shift+tab previous tab, ctrl+r refresh, ctrl+l address bar, ctrl+f find text, alt+left back, alt+right forward.",
    },
    {
        "source_id": "playbook:web_search",
        "title": "Direct site search URLs playbook",
        "text": "Direct searches save steps: Google=/search?q=, GitHub=github.com/search?q=, Reddit=reddit.com/search/?q=, StackOverflow=stackoverflow.com/search?q=, Maps=google.com/maps/search/, Wikipedia=en.wikipedia.org/w/index.php?search=.",
    },
    {
        "source_id": "playbook:desktop_apps",
        "title": "Windows desktop apps and UIA playbook",
        "text": "Launch desktop apps via app_launch. Act inside active app via ui_snapshot then ui_act using [u1],[u2] refs. Never interact with password controls or elevated admin windows.",
    },
    {
        "source_id": "playbook:notepad_editor",
        "title": "Notepad and text editor playbook",
        "text": "In Notepad/Word/VS Code, focus the window before typing. Save with ctrl+s, undo with ctrl+z, select all with ctrl+a, copy ctrl+c, paste ctrl+v.",
    },
    {
        "source_id": "playbook:antigravity",
        "title": "Antigravity IDE and CLI playbook",
        "text": "Open Antigravity via desktop shortcut 'Antigravity' (aliases: anti-gravity, anti gravity). Delegate coding tasks via run_antigravity tool (agy.exe -p).",
    },
]


import re as _re

_SEED_PREFIX_RE = _re.compile(
    r"^(?:(?:um+|uh+|erm+|er+|well|so|actually|you know|i mean|hey|hi|hello|yo|ok|okay|nexus|please|can you|could you|would you)\b[\s,!.:-]*)+",
    flags=_re.IGNORECASE,
)


def match_global_task_seed(command: str, min_score: float = 0.72) -> Optional[Dict[str, Any]]:
    """Match phrased everyday tasks against safe global seeds without calling any LLM."""
    raw = _SEED_PREFIX_RE.sub("", (command or "").strip()).strip().lower().strip(" .,;!?\"'")
    if not raw or len(raw) < 4:
        return None
    # Skip compound/multi-clause instructions so we never hijack complex goals
    if any(m in raw for m in (" then ", "search ", "find ", "play ", "type ", "write ", "click ")):
        return None
    if " and " in raw and "over mails and check out" not in raw:
        return None

    docs: List[str] = []
    owners: List[Dict[str, Any]] = []
    for seed in GLOBAL_TASK_SEEDS:
        for ph in seed["phrases"]:
            if raw == ph:
                return {"seed_id": seed["id"], "score": 1.0, "action": dict(seed["action"])}
            docs.append(ph)
            owners.append(seed)

    scores = attention_scores(raw, docs)
    best_idx = -1
    best_score = 0.0
    for idx, sc in enumerate(scores):
        if sc > best_score:
            best_score = float(sc)
            best_idx = idx
    if best_idx >= 0 and best_score >= min_score:
        seed = owners[best_idx]
        return {"seed_id": seed["id"], "score": round(best_score, 3), "action": dict(seed["action"])}
    return None


def seed_global_playbooks(vector_store) -> int:
    """Idempotently upsert compact global task playbooks into LocalVectorStore."""
    try:
        existing_stats = vector_store.stats()
        existing_chunks = vector_store._load() if hasattr(vector_store, "_load") else []
        existing_sources = {str(r.get("source_id") or "") for r in existing_chunks}
        added = 0
        for doc in GLOBAL_PLAYBOOK_DOCS:
            if doc["source_id"] in existing_sources:
                continue
            added += int(
                vector_store.upsert_document(
                    source_id=doc["source_id"],
                    title=doc["title"],
                    doc_type="playbook",
                    text=doc["text"],
                    metadata={"scope": "global_seed"},
                )
            )
        return added
    except Exception:
        return 0
