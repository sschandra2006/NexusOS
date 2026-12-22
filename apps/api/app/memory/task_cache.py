from __future__ import annotations

"""
Local Episodic Task Cache Memory for NEXUS (`personal/memory/task_cache.json`).

- Remembers verified successful tasks (0 MB GPU VRAM).
- Supports exact normalized lookup + fuzzy attention-based reference lookup
  so NEXUS can reuse proven steps/answers when a task is repeated or similar.
- NEVER caches blocked/critical actions, credentials, or failed runs.
- Self-heals: marks entries `stale` automatically if a replay fails.
"""

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.decision.attention import attention_scores
from app.models.db import utc_now_iso

_FORBIDDEN_PROVIDERS = frozenset({"policy_gate", "offline", "gemini_error", "gemini_unavailable"})
_FORBIDDEN_WORDS = ("password", "passcode", "otp", "2fa", "credit card", "cvv", "api key", "token", "secret")


def _normalize_cmd(cmd: str) -> str:
    txt = re.sub(r"\s+", " ", (cmd or "").strip().lower())
    txt = txt.strip(" .,;!?\"'")
    return txt


def _cache_key(cmd: str) -> str:
    return hashlib.sha256(_normalize_cmd(cmd).encode("utf-8")).hexdigest()[:16]


class TaskCache:
    def __init__(self, vault_dir: Path, max_entries: int = 120) -> None:
        self.mem_dir = vault_dir / "memory"
        self.mem_dir.mkdir(parents=True, exist_ok=True)
        self.path = self.mem_dir / "task_cache.json"
        self.max_entries = max_entries
        self._entries: Dict[str, Dict[str, Any]] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                for r in rows:
                    if isinstance(r, dict) and r.get("key"):
                        self._entries[str(r["key"])] = r
        except Exception:
            self._entries = {}

    def _save(self) -> None:
        items = sorted(
            self._entries.values(),
            key=lambda x: (x.get("last_used_at") or "", int(x.get("hit_count", 0))),
            reverse=True,
        )[: self.max_entries]
        self._entries = {str(it["key"]): it for it in items}
        self.path.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")

    def _safe_to_cache(self, command: str, provider: str) -> bool:
        if provider in _FORBIDDEN_PROVIDERS:
            return False
        low = _normalize_cmd(command)
        if not low or len(low) < 3:
            return False
        if any(w in low for w in _FORBIDDEN_WORDS):
            return False
        return True

    def lookup_exact(self, command: str) -> Optional[Dict[str, Any]]:
        key = _cache_key(command)
        entry = self._entries.get(key)
        if not entry or entry.get("status") != "valid":
            return None
        entry["hit_count"] = int(entry.get("hit_count", 0)) + 1
        entry["last_used_at"] = utc_now_iso()
        self._save()
        return dict(entry)

    def lookup_similar(self, command: str, top_k: int = 2, min_score: float = 0.55) -> List[Dict[str, Any]]:
        valid = [e for e in self._entries.values() if e.get("status") == "valid"]
        if not valid or not (command or "").strip():
            return []
        docs = [str(e.get("normalized_command") or e.get("command") or "") for e in valid]
        scores = attention_scores(command, docs)
        ranked = sorted(zip(valid, scores), key=lambda p: p[1], reverse=True)
        out: List[Dict[str, Any]] = []
        for e, sc in ranked[:top_k]:
            if sc >= min_score or (len(valid) == 1 and any(w in docs[0] for w in _normalize_cmd(command).split() if len(w) > 3)):
                out.append({**e, "score": round(float(sc), 4)})
        return out

    def record_success(
        self,
        command: str,
        provider: str,
        reply: str,
        skill_id: str = "",
        final_url: str = "",
        steps_summary: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        if not self._safe_to_cache(command, provider):
            return None
        clean_reply = (reply or "").strip()
        if not clean_reply:
            return None
        key = _cache_key(command)
        now = utc_now_iso()
        existing = self._entries.get(key)
        entry = {
            "key": key,
            "command": (command or "").strip()[:180],
            "normalized_command": _normalize_cmd(command)[:180],
            "provider": provider,
            "skill_id": skill_id,
            "reply": clean_reply[:600],
            "final_url": final_url[:300],
            "steps_summary": list(steps_summary or [])[:8],
            "status": "valid",
            "hit_count": int(existing.get("hit_count", 0)) if existing else 0,
            "success_count": (int(existing.get("success_count", 0)) if existing else 0) + 1,
            "created_at": existing.get("created_at", now) if existing else now,
            "last_used_at": now,
            "stale_reason": "",
        }
        self._entries[key] = entry
        self._save()
        return dict(entry)

    def invalidate(self, command: str, reason: str = "") -> bool:
        key = _cache_key(command)
        entry = self._entries.get(key)
        if not entry:
            return False
        entry["status"] = "stale"
        entry["stale_reason"] = reason[:160]
        entry["last_used_at"] = utc_now_iso()
        self._save()
        return True

    def delete(self, key: str) -> bool:
        if key not in self._entries:
            return False
        del self._entries[key]
        self._save()
        return True

    def clear(self) -> Dict[str, Any]:
        n = len(self._entries)
        self._entries.clear()
        self._save()
        return {"cleared": n}

    def list_entries(self) -> List[Dict[str, Any]]:
        return sorted(
            self._entries.values(),
            key=lambda x: (x.get("status") == "valid", x.get("last_used_at") or ""),
            reverse=True,
        )
