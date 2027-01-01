from __future__ import annotations

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import threading
from typing import Any, Dict, List


VAULT_SUBDIRS = [
    "secrets",
    "profile",
    "documents/resumes",
    "documents/certificates",
    "documents/notes",
    "jobs/applications",
    "shares/drafts",
    "browser_profiles",
    "desktop_artifacts",
    "meetings",
    "db/vectors",
    "logs",
]

DEFAULT_PROFILE: Dict[str, Any] = {
    "full_name": "",
    "headline": "",
    "email": "",
    "phone": "",
    "location": "",
    "linkedin_url": "",
    "github_url": "",
    "portfolio_url": "",
    "summary": "",
    "target_roles": ["Software Engineer", "AI Engineer"],
    "preferred_locations": ["Remote", "India"],
    "work_preferences": ["Remote", "Hybrid", "On-site"],
    "graduation_year": "",
    "writing_tone": "Clear, concise, technically grounded, professional",
}

DEFAULT_CONFIG: Dict[str, Any] = {
    "autonomy_level": 3,
    "require_approval_for_external_actions": True,
    "share_default_platforms": ["linkedin", "github"],
    "job_search_default_limit": 20,
    "strict_gemini_desktop": True,
    "save_desktop_screenshots": False,
    "artifact_retention_days": 7,
    "remote_approval_enabled": True,
}

DEFAULT_MCP_REGISTRY: Dict[str, Any] = {
    "version": 1,
    "servers": [
        {
            "id": "cloudflare",
            "name": "Cloudflare MCP (Optional Upstream)",
            "command": "npx",
            "args": ["-y", "@cloudflare/mcp-server-cloudflare"],
            "enabled": False,
            "risk_tier": "high",
            "description": "Optional official Cloudflare Workers, DNS, D1, R2, and Pages MCP server.",
        },
        {
            "id": "github",
            "name": "GitHub MCP (Optional Upstream)",
            "command": "npx",
            "args": ["-y", "@modelcontextprotocol/server-github"],
            "enabled": False,
            "risk_tier": "high",
            "description": "Optional upstream GitHub MCP server for repository & PR workflows.",
        },
    ],
}


class VaultManager:
    """Manages all personal files strictly inside the single gitignored personal/ folder."""

    def __init__(self, vault_dir: Path) -> None:
        self.root = vault_dir.resolve()
        self._lock = threading.Lock()
        self.ensure_layout()

    def ensure_layout(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for sub in VAULT_SUBDIRS:
            (self.root / sub).mkdir(parents=True, exist_ok=True)

        self._ensure_json("config.json", DEFAULT_CONFIG)
        self._ensure_json("mcp_registry.json", DEFAULT_MCP_REGISTRY)
        self._ensure_json("profile/profile.json", DEFAULT_PROFILE)
        for list_file in [
            "profile/facts.json",
            "profile/skills.json",
            "profile/experience.json",
            "profile/education.json",
            "profile/projects.json",
            "profile/achievements.json",
            "jobs/searches.json",
            "jobs/listings.json",
            "shares/history.json",
        ]:
            self._ensure_json(list_file, [])

    def resolve_safe(self, relative_path: str) -> Path:
        """Resolve a relative path inside the vault and block path traversal."""
        target = (self.root / relative_path).resolve()
        if target != self.root and self.root not in target.parents:
            raise ValueError(f"Path traversal blocked outside vault: {relative_path}")
        return target

    def _ensure_json(self, relative_path: str, default_value: Any) -> Path:
        target = self.resolve_safe(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.write_text(json.dumps(default_value, indent=2), encoding="utf-8")
        return target

    def read_json(self, relative_path: str, default: Any = None) -> Any:
        target = self.resolve_safe(relative_path)
        if not target.exists():
            return default
        return json.loads(target.read_text(encoding="utf-8"))

    def write_json(self, relative_path: str, data: Any) -> Path:
        target = self.resolve_safe(relative_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(data, indent=2, ensure_ascii=False)
        tmp = target.with_suffix(target.suffix + ".tmp")
        with self._lock:
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, target)
        return target

    @property
    def db_path(self) -> Path:
        return self.resolve_safe("db/nexus.db")

    @property
    def vectors_dir(self) -> Path:
        return self.resolve_safe("db/vectors")

    @property
    def browser_profiles_dir(self) -> Path:
        return self.resolve_safe("browser_profiles")

    @property
    def desktop_artifacts_dir(self) -> Path:
        return self.resolve_safe("desktop_artifacts")

    @property
    def audit_log_path(self) -> Path:
        return self.resolve_safe("logs/audit.jsonl")

    def append_audit(self, event_type: str, detail: Dict[str, Any]) -> None:
        from app.core.security import redact_dict

        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "event_type": event_type,
            "detail": redact_dict(detail),
        }
        with self._lock:
            with self.audit_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

    def read_audit_tail(self, limit: int = 50) -> List[Dict[str, Any]]:
        if not self.audit_log_path.exists():
            return []
        max_bytes = max(65536, limit * 1024)
        with self.audit_log_path.open("rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - max_bytes), os.SEEK_SET)
            raw = fh.read().decode("utf-8", errors="replace")
        lines = raw.splitlines()
        if size > max_bytes and lines:
            lines = lines[1:]
        out: List[Dict[str, Any]] = []
        for line in reversed(lines[-limit:]):
            if line.strip():
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return out
