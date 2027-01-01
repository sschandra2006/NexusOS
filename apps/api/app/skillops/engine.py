from __future__ import annotations

"""
NEXUS SkillOps — Self-Evolving Local Skill Library (personal/skills/).

Inspired by:
- Hik289/SkillOps: typed 5-tuple contract (precondition, operation, artifact, validator, failure_modes)
  plus maintenance operations (repair, degrade, retire, dedupe).
- memodb-io/skill-memory: local plain-text SKILL.md + JSON files under gitignored personal/skills/.
- CoEvoSkills: verifier feedback drives evolution after every executed task (0 MB GPU VRAM).
"""

import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.decision.attention import attention_scores
from app.models.db import utc_now_iso

# Generic parameterized seed skills — zero hardcoded songs, channels, or demo prompts!
_SEED_SKILLS: List[Dict[str, Any]] = [
    {
        "skill_id": "youtube_play",
        "name": "Play Video or Song on YouTube",
        "precondition": "User asks to play a song, music, or video on YouTube",
        "operation": "navigate(youtube search: {query}) -> click_video(visible /watch link) -> verify_video",
        "artifact": "watch_url, video_title",
        "validator": "URL contains /watch?v= and <video> element exists",
        "failure_modes": ["Hidden stale ytd-video-renderer -> filter by is_visible() and fall back to page.goto(href)"],
        "route": "step_graph",
        "template_prompt": "Open YouTube and play {query}",
    },
    {
        "skill_id": "youtube_channel_video",
        "name": "Open YouTube Channel & Play Video",
        "precondition": "User asks to search a YouTube channel, open it, and play a video",
        "operation": "navigate(youtube search: {query}) -> click_channel -> click_tab(Videos) -> click_video -> verify_video",
        "artifact": "channel_url, watch_url, video_title",
        "validator": "Channel /videos grid loaded and watch page playing",
        "failure_modes": ["Comma/semicolon in prompt leaking into query -> split delimiters before search"],
        "route": "step_graph",
        "template_prompt": "Open YouTube, search for {channel}, open its channel and play a video",
    },
    {
        "skill_id": "open_desktop_app",
        "name": "Launch Installed Desktop App",
        "precondition": "User asks to open or launch an installed desktop app or program",
        "operation": "lookup Start Menu .lnk / SAFE_APPS -> os.startfile(shortcut_path)",
        "artifact": "launched_app_name",
        "validator": "Shortcut exists and launches natively without redirecting to browser",
        "failure_modes": ["KNOWN_SITES hijacking desktop app names -> check Start Menu apps first"],
        "route": "local_action",
        "template_prompt": "Open {app} app",
    },
    {
        "skill_id": "in_app_control",
        "name": "Act Inside Active Desktop App",
        "precondition": "User asks to type text, click a button, press a shortcut, or inspect controls inside an app",
        "operation": "pywinauto UIA / win_input.py SendInput (with NEXUS_INPUT_MARKER & focus guard)",
        "artifact": "action_result",
        "validator": "Control invoked or characters dispatched inside expected hwnd",
        "failure_modes": ["Win11 Notepad dropping fast bursts -> 15 ms inter-character delay"],
        "route": "in_app",
        "template_prompt": "In Notepad type hello",
    },
    {
        "skill_id": "web_search",
        "name": "Search the Web",
        "precondition": "User asks to search or look up a topic on Google",
        "operation": "navigate(google search: {query}) -> verify_url",
        "artifact": "search_url",
        "validator": "URL contains google.com/search",
        "failure_modes": [],
        "route": "step_graph",
        "template_prompt": "Search for {query} on Google",
    },
    {
        "skill_id": "agy_dispatch",
        "name": "Delegate Task to Antigravity",
        "precondition": "User asks Antigravity to run a coding/project task",
        "operation": "subprocess agy.exe -p {prompt}",
        "artifact": "cli_output",
        "validator": "Process exit code == 0",
        "failure_modes": [],
        "route": "in_app",
        "template_prompt": "In Antigravity check project status",
    },
]


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return slug[:48] or f"skill_{int(time.time())}"


class SkillOpsEngine:
    """Manages persistent 5-tuple skills with retrieval, evolution, failure tracking, and maintenance."""

    def __init__(self, vault_dir: Path) -> None:
        self.skills_dir = vault_dir / "skills"
        self.skills_dir.mkdir(parents=True, exist_ok=True)
        self.index_path = self.skills_dir / "registry.json"
        self._skills: Dict[str, Dict[str, Any]] = {}
        self._load_or_seed()

    def _write_skill_md(self, skill: Dict[str, Any]) -> None:
        sid = skill["skill_id"]
        md_path = self.skills_dir / f"{sid}.SKILL.md"
        failures = "\n".join(f"- {f}" for f in (skill.get("failure_modes") or [])) or "- None recorded yet"
        examples = "\n".join(f"- {e}" for e in (skill.get("examples") or [])[-5:]) or "- None yet"
        content = (
            f"# {skill['name']} (`{sid}`)\n\n"
            f"- **Status:** `{skill.get('status', 'active')}`\n"
            f"- **Route:** `{skill.get('route', 'step_graph')}`\n"
            f"- **Successes:** {skill.get('success_count', 0)} · **Failures:** {skill.get('failure_count', 0)}\n\n"
            f"## 5-Tuple Contract\n"
            f"- **Precondition:** {skill.get('precondition', '')}\n"
            f"- **Operation:** `{skill.get('operation', '')}`\n"
            f"- **Artifact:** `{skill.get('artifact', '')}`\n"
            f"- **Validator:** {skill.get('validator', '')}\n\n"
            f"## Known Failure Modes\n{failures}\n\n"
            f"## Recent Phrasings\n{examples}\n"
        )
        md_path.write_text(content, encoding="utf-8")

    def _save(self, changed_skill_id: Optional[str] = None) -> None:
        import os

        tmp = self.index_path.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps(list(self._skills.values()), indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        os.replace(tmp, self.index_path)
        if changed_skill_id and changed_skill_id in self._skills:
            self._write_skill_md(self._skills[changed_skill_id])
        else:
            for skill in self._skills.values():
                self._write_skill_md(skill)

    def _load_or_seed(self) -> None:
        if self.index_path.exists():
            try:
                rows = json.loads(self.index_path.read_text(encoding="utf-8"))
                for r in rows:
                    if isinstance(r, dict) and r.get("skill_id"):
                        self._skills[str(r["skill_id"])] = r
            except Exception:
                self._skills = {}
        changed = False
        now = utc_now_iso()
        for seed in _SEED_SKILLS:
            if seed["skill_id"] not in self._skills:
                row = {
                    **seed,
                    "status": "active",
                    "success_count": 0,
                    "failure_count": 0,
                    "consecutive_failures": 0,
                    "examples": [],
                    "created_at": now,
                    "last_used_at": None,
                }
                self._skills[seed["skill_id"]] = row
                changed = True
        if changed or not self.index_path.exists():
            self._save()

    def list_skills(self) -> List[Dict[str, Any]]:
        return sorted(
            self._skills.values(),
            key=lambda s: (s.get("status") == "active", int(s.get("success_count", 0)), s.get("last_used_at") or ""),
            reverse=True,
        )

    def top_skills(self, limit: int = 3) -> List[Dict[str, Any]]:
        active = [s for s in self.list_skills() if s.get("status") == "active"]
        return active[:limit]

    def retrieve(self, query: str, top_k: int = 2, min_score: float = 0.18) -> List[Dict[str, Any]]:
        """Retrieve best matching active skills using raw lexical cosine similarity (0 MB VRAM)."""
        from app.decision.attention import similarity_scores

        active = [s for s in self._skills.values() if s.get("status") == "active"]
        if not active or not (query or "").strip():
            return []
        docs = [
            " ".join([
                s.get("name", ""),
                s.get("precondition", ""),
                s.get("operation", ""),
                " ".join((s.get("examples") or [])[-5:]),
            ])
            for s in active
        ]
        scores = similarity_scores(query, docs)
        ranked = sorted(zip(active, scores), key=lambda pair: pair[1], reverse=True)
        return [{**s, "score": round(float(sc), 4)} for s, sc in ranked[:top_k] if sc >= min_score]

    def record_outcome(
        self,
        skill_id: str,
        command: str,
        ok: bool,
        failure_reason: str = "",
        name: str = "",
        operation: str = "",
        validator: str = "",
        route: str = "step_graph",
    ) -> Dict[str, Any]:
        """Evolve a skill from a real verified execution outcome."""
        sid = _slugify(skill_id)
        now = utc_now_iso()
        skill = self._skills.get(sid)
        if skill is None:
            skill = {
                "skill_id": sid,
                "name": name or sid.replace("_", " ").title(),
                "precondition": f"User asks for task similar to: {command[:80]}",
                "operation": operation or f"execute({sid})",
                "artifact": "execution_result",
                "validator": validator or "Execution returned ok=True",
                "failure_modes": [],
                "route": route,
                "template_prompt": command[:90],
                "status": "active",
                "success_count": 0,
                "failure_count": 0,
                "consecutive_failures": 0,
                "examples": [],
                "created_at": now,
                "last_used_at": now,
            }
            self._skills[sid] = skill

        skill["last_used_at"] = now
        cmd_clean = (command or "").strip()[:120]
        if cmd_clean and cmd_clean not in skill["examples"]:
            skill["examples"] = (skill["examples"] + [cmd_clean])[-8:]

        if ok:
            skill["success_count"] = int(skill.get("success_count", 0)) + 1
            skill["consecutive_failures"] = 0
            skill["status"] = "active"
        else:
            skill["failure_count"] = int(skill.get("failure_count", 0)) + 1
            skill["consecutive_failures"] = int(skill.get("consecutive_failures", 0)) + 1
            if failure_reason:
                note = failure_reason[:160]
                if note not in skill["failure_modes"]:
                    skill["failure_modes"] = (skill["failure_modes"] + [note])[-6:]
            if skill["consecutive_failures"] >= 2:
                skill["status"] = "degraded"

        self._save(changed_skill_id=sid)
        return skill

    def delete_skill(self, skill_id: str) -> bool:
        if skill_id not in self._skills:
            return False
        del self._skills[skill_id]
        md_path = self.skills_dir / f"{skill_id}.SKILL.md"
        if md_path.exists():
            md_path.unlink()
        self._save()
        return True

    def maintain(self) -> Dict[str, Any]:
        """Offline SkillOps maintenance: retire chronically degraded custom skills & keep registry clean."""
        retired: List[str] = []
        seed_ids = {s["skill_id"] for s in _SEED_SKILLS}
        for sid, skill in list(self._skills.items()):
            if sid in seed_ids:
                # Re-activate core skills if they were temporarily degraded
                if skill.get("status") == "degraded" and int(skill.get("success_count", 0)) > 0:
                    skill["status"] = "active"
                    skill["consecutive_failures"] = 0
                continue
            if int(skill.get("failure_count", 0)) >= 3 and int(skill.get("success_count", 0)) == 0:
                skill["status"] = "retired"
                retired.append(sid)
        self._save()
        return {
            "total_skills": len(self._skills),
            "active_skills": sum(1 for s in self._skills.values() if s.get("status") == "active"),
            "degraded_skills": sum(1 for s in self._skills.values() if s.get("status") == "degraded"),
            "retired_now": retired,
        }
