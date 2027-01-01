from __future__ import annotations

"""
L4 Closed Audited Projects & External App Registry.

Replaces untrusted public skill registries (OpenClaw ClawHub lesson) with one local
gitignored JSON registry (`personal/projects_registry.json`) mapping short delegation
targets (`rea`, `opengen`, `print_agent`, `meshpool`, `applier`, `content_ai`,
`support_ai`, `chatgpt`, `google`, `antigravity`) to exact local paths, URLs, or MCP specs.
"""

import json
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_REGISTRY: Dict[str, Dict[str, Any]] = {
    "rea": {
        "display_name": "Research Anything (REA)",
        "kind": "local_project",
        "purpose": "Deep research, provenance-tracked dossiers, planning, reverse engineering",
        "local_path": r"F:\reverse engineering\rea",
        "github_url": "https://github.com/sschandra2006/research-anything",
        "handoff": "cli_or_open",
        "enabled": True,
    },
    "opengen": {
        "display_name": "OpenGen",
        "kind": "local_project",
        "purpose": "Generate documents, PDFs, slides, images, diagrams, spreadsheets, audio, video, UI",
        "local_path": r"F:\document generator\opengen",
        "github_url": "https://github.com/sschandra2006/opengen",
        "handoff": "cli_or_open",
        "enabled": True,
    },
    "print_agent": {
        "display_name": "Orange Xerox Print Agent",
        "kind": "local_project",
        "purpose": "PDF magic-header validation, durable print queue, SumatraPDF/Win32 printing",
        "local_path": r"F:\printing agent\print-agent",
        "github_url": "https://github.com/sschandra2006/Orange-Xerox",
        "handoff": "internal_tool",
        "enabled": True,
    },
    "meshpool": {
        "display_name": "MeshPool",
        "kind": "local_project",
        "purpose": "Distributed local/friend GPU LLM pool (OpenAI-compatible /v1)",
        "local_path": r"F:\Meshpool",
        "github_url": "https://github.com/sschandra2006/meshpool",
        "base_url": "http://localhost:8080/v1",
        "handoff": "http_api",
        "enabled": True,
    },
    "applier": {
        "display_name": "Applier",
        "kind": "local_project",
        "purpose": "ATS resume tailoring and job application tracking",
        "local_path": r"F:\Applier",
        "github_url": "https://github.com/sschandra2006/Applier",
        "handoff": "open_folder",
        "enabled": True,
    },
    "content_ai": {
        "display_name": "Content-AI",
        "kind": "local_project",
        "purpose": "Social media posts and short-form video studio",
        "local_path": r"F:\social media\content-ai",
        "github_url": "https://github.com/sschandra2006/Content-AI",
        "handoff": "open_folder",
        "enabled": True,
    },
    "support_ai": {
        "display_name": "SupportAI",
        "kind": "local_project",
        "purpose": "Customer support RAG + human-in-the-loop desk",
        "local_path": r"F:\support agent\agent",
        "github_url": "https://github.com/sschandra2006/support-ai",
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
        aliases = {
            "research_anything": "rea",
            "open_gen": "opengen",
            "printing_agent": "print_agent",
            "printagent": "print_agent",
            "orange_xerox": "print_agent",
            "chat_gpt": "chatgpt",
            "gpt": "chatgpt",
            "agy": "antigravity",
            "contentai": "content_ai",
            "supportai": "support_ai",
        }
        key = aliases.get(key, key)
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
