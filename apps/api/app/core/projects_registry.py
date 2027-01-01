from __future__ import annotations

"""
L4 Closed Audited Projects & External App Registry (100% Portable / Zero Hardcoded Personal Paths).

Core NexusOS ships with clean generic defaults so ANY user on ANY machine can run it out of the box.
Users add local project paths or custom plugins privately in their gitignored `personal/projects_registry.json`.
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_REGISTRY: Dict[str, Dict[str, Any]] = {
    "research": {
        "display_name": "Research Agent (Optional Plugin)",
        "kind": "local_project",
        "purpose": "Deep research, provenance-tracked dossiers, planning, reverse engineering",
        "local_path": "",
        "handoff": "cli_or_open",
        "enabled": True,
    },
    "doc_gen": {
        "display_name": "Document Generator (Optional Plugin)",
        "kind": "local_project",
        "purpose": "Generate documents, PDFs, slides, images, diagrams, spreadsheets, audio, video, UI",
        "local_path": "",
        "handoff": "cli_or_open",
        "enabled": True,
    },
    "print_agent": {
        "display_name": "Local PDF Print Tool",
        "kind": "local_project",
        "purpose": "PDF magic-header validation and safe Ctrl+P / SumatraPDF printing",
        "local_path": "",
        "handoff": "internal_tool",
        "enabled": True,
    },
    "llm_pool": {
        "display_name": "Distributed LLM Pool (Optional)",
        "kind": "local_project",
        "purpose": "Optional OpenAI-compatible local/LAN GPU LLM pool (/v1)",
        "local_path": "",
        "base_url": "http://localhost:8080/v1",
        "handoff": "http_api",
        "enabled": True,
    },
    "applier": {
        "display_name": "Job Applier (Optional Plugin)",
        "kind": "local_project",
        "purpose": "ATS resume tailoring and job application tracking",
        "local_path": "",
        "handoff": "open_folder",
        "enabled": True,
    },
    "content_ai": {
        "display_name": "Content Studio (Optional Plugin)",
        "kind": "local_project",
        "purpose": "Social media posts and short-form video studio",
        "local_path": "",
        "handoff": "open_folder",
        "enabled": True,
    },
    "support_ai": {
        "display_name": "Support Desk (Optional Plugin)",
        "kind": "local_project",
        "purpose": "Customer support RAG + human-in-the-loop desk",
        "local_path": "",
        "handoff": "open_folder",
        "enabled": True,
    },
    "chatgpt": {
        "display_name": "ChatGPT",
        "kind": "web_ai",
        "purpose": "Troubleshooting, deep reasoning, general Q&A, brainstorming",
        "url": "https://chatgpt.com",
        "handoff": "open_url_with_clipboard",
        "enabled": True,
    },
    "google": {
        "display_name": "Google Search",
        "kind": "web_search",
        "purpose": "Fast web search for up-to-date answers",
        "url": "https://www.google.com/search?q={query}",
        "handoff": "open_url",
        "enabled": True,
    },
    "antigravity": {
        "display_name": "Antigravity (agy)",
        "kind": "local_cli",
        "purpose": "Coding, debugging, code review, git diffs, running pytest/builds",
        "handoff": "agy_cli",
        "enabled": True,
    },
}

_ALIASES: Dict[str, str] = {
    "rea": "research",
    "research_anything": "research",
    "opengen": "doc_gen",
    "open_gen": "doc_gen",
    "printing_agent": "print_agent",
    "printagent": "print_agent",
    "orange_xerox": "print_agent",
    "meshpool": "llm_pool",
    "chat_gpt": "chatgpt",
    "gpt": "chatgpt",
    "agy": "antigravity",
    "contentai": "content_ai",
    "supportai": "support_ai",
}


class ProjectsRegistry:
    def __init__(self, vault_root: Path) -> None:
        self.path = vault_root / "projects_registry.json"
        self._entries: Dict[str, Dict[str, Any]] = {}
        self.load()

    def load(self) -> Dict[str, Dict[str, Any]]:
        if not self.path.exists():
            self._entries = {k: dict(v) for k, v in DEFAULT_REGISTRY.items()}
            self.save()
            return self._entries
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                merged = {k: dict(v) for k, v in DEFAULT_REGISTRY.items()}
                for k, v in raw.items():
                    if isinstance(v, dict):
                        merged[k.lower().strip()] = v
                self._entries = merged
            else:
                self._entries = {k: dict(v) for k, v in DEFAULT_REGISTRY.items()}
        except Exception:
            self._entries = {k: dict(v) for k, v in DEFAULT_REGISTRY.items()}
        return self._entries

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._entries, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)

    def get(self, target: str) -> Optional[Dict[str, Any]]:
        key = (target or "").strip().lower().replace("-", "_").replace(" ", "_")
        key = _ALIASES.get(key, key)
        entry = self._entries.get(key)
        if not entry or not entry.get("enabled", True):
            return None
        return {"id": key, **entry}

    def list_targets(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        for key, entry in sorted(self._entries.items()):
            lp = str(entry.get("local_path") or "")
            out.append({
                "id": key,
                "display_name": entry.get("display_name", key),
                "kind": entry.get("kind", "unknown"),
                "purpose": entry.get("purpose", ""),
                "enabled": bool(entry.get("enabled", True)),
                "local_exists": Path(lp).exists() if lp else None,
                "handoff": entry.get("handoff", "open_folder"),
            })
        return out
