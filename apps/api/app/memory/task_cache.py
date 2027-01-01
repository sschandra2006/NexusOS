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
import os
import re
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.decision.attention import similarity_scores
from app.models.db import utc_now_iso

_FORBIDDEN_PROVIDERS = frozenset({"policy_gate", "offline", "gemini_error", "gemini_unavailable"})
_FORBIDDEN_WORDS = ("password", "passcode", "otp", "2fa", "credit card", "cvv", "api key", "token", "secret")
_POISONED_REPLY_MARKERS = (
    "no_think",
    "user's instruction",
    "as nexus, i must",
    "the active window is",
    "antigravity active window",
    "thinking process:",
    "internal reasoning:",
)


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
        self._lock = threading.Lock()
        self._hits_since_flush = 0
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
        with self._lock:
            items = sorted(
                self._entries.values(),
                key=lambda x: (x.get("last_used_at") or "", int(x.get("hit_count", 0))),
                reverse=True,
            )[: self.max_entries]
            self._entries = {str(it["key"]): it for it in items}
            self._hits_since_flush = 0
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")
            os.replace(tmp, self.path)

    def _safe_to_cache(
        self,
        command: str,
        provider: str,
        reply: str = "",
        steps_summary: Optional[List[str]] = None,
    ) -> bool:
        if provider in _FORBIDDEN_PROVIDERS or provider in {"clarify", "validation"}:
            return False
        low = _normalize_cmd(command)
        if not low or len(low) < 3:
            return False
        if any(w in low for w in _FORBIDDEN_WORDS):
            return False
        # Never cache agent_loop turns that executed zero tools/steps.
        if provider.startswith("agent_loop") and not list(steps_summary or []):
            return False
        # Reject truncated Google URLs and false-positive homepage YouTube play claims.
        if any("google.com/s)" in str(s).lower() or "google.com/s " in str(s).lower() for s in (steps_summary or [])):
            return False
        if (reply or "").strip().lower() == "playing/opened: youtube":
            return False
        # Reject leaked reasoning monologues & meta-mode echoes before writing to disk.
        if reply:
            reply_low = reply.lower()
            if any(m in reply_low for m in _POISONED_REPLY_MARKERS):
                return False
            from app.llm.provider import strip_reasoning_leak

            if not strip_reasoning_leak(reply):
                return False
        return True

    def lookup_exact(self, command: str) -> Optional[Dict[str, Any]]:
        key = _cache_key(command)
        should_flush = False
        with self._lock:
            entry = self._entries.get(key)
            if not entry or entry.get("status") != "valid":
                return None
            entry["hit_count"] = int(entry.get("hit_count", 0)) + 1
            entry["last_used_at"] = utc_now_iso()
            self._hits_since_flush += 1
            should_flush = self._hits_since_flush >= 10
            out = dict(entry)
        if should_flush:
            self._save()
        return out

    def lookup_similar(self, command: str, top_k: int = 2, min_score: float = 0.45) -> List[Dict[str, Any]]:
        with self._lock:
            valid = [dict(e) for e in self._entries.values() if e.get("status") == "valid"]
        if not valid or not (command or "").strip():
            return []
        docs = [str(e.get("normalized_command") or e.get("command") or "") for e in valid]
        scores = similarity_scores(command, docs)
        ranked = sorted(zip(valid, scores), key=lambda p: p[1], reverse=True)
        out: List[Dict[str, Any]] = []
        for e, sc in ranked[:top_k]:
            if sc >= min_score:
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
        clean_reply = (reply or "").strip()
        if not clean_reply:
            return None
        from app.llm.provider import strip_reasoning_leak

        stripped = strip_reasoning_leak(clean_reply)
        if not stripped:
            return None
        if not self._safe_to_cache(command, provider, reply=stripped, steps_summary=steps_summary):
            return None
        clean_reply = stripped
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
