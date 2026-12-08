from __future__ import annotations

import json
from typing import Any, Dict, List

from app.core.vault import VaultManager
from app.llm.provider import LLMProvider


class AchievementShareComposer:
    """Crafts professional cross-platform updates from builds & achievements (LinkedIn + GitHub priority)."""

    def __init__(self, vault: VaultManager, llm: LLMProvider) -> None:
        self.vault = vault
        self.llm = llm

    def compose(
        self,
        source_type: str,
        title: str,
        details: str,
        url: str = "",
        platforms: List[str] | None = None,
    ) -> Dict[str, Any]:
        targets = [p.lower().strip() for p in (platforms or ["linkedin", "github"])]
        profile = self.vault.read_json("profile/profile.json", {})
        tone = profile.get("writing_tone") or "Clear, technical, authentic, and professional"

        items: List[Dict[str, str]] = []
        for platform in targets:
            items.append(self._format_for_platform(platform, source_type, title, details, url, tone))

        return {
            "source_type": source_type,
            "source_title": title,
            "items": items,
        }

    def _format_for_platform(
        self,
        platform: str,
        source_type: str,
        title: str,
        details: str,
        url: str,
        tone: str,
    ) -> Dict[str, str]:
        link_line = f"\n\nLink: {url}" if url else ""

        if platform == "linkedin":
            fallback = (
                f"Excited to share a recent milestone: {title}\n\n"
                f"{details.strip()}\n\n"
                f"Focused on building reliable, real-world engineering work and continuing to learn."
                f"{link_line}"
            )
            system_prompt = (
                f"Write a polished, credible LinkedIn update (NOT hype/influencer fluff). Tone: {tone}. "
                "Use clear paragraphs or short bullet points, highlight technical substance and verified facts only. "
                "Keep under 1,200 characters."
            )
        elif platform == "github":
            fallback = (
                f"# {title}\n\n"
                f"## Overview\n{details.strip()}\n\n"
                f"## Key Highlights\n- Verified milestone logged via NexusOS ({source_type})\n"
                + (f"- Reference: {url}\n" if url else "")
            )
            system_prompt = (
                "Write a clean, professional GitHub Markdown showcase / release note or project summary. "
                "Include clear headings (Overview, Key Capabilities / Highlights, Tech Notes) using only verified facts."
            )
        elif platform == "x":
            short_details = details.strip().replace("\n", " ")
            base = f"{title}: {short_details}"
            if url:
                allowed = 275 - len(url) - 1
                fallback = f"{base[:allowed].rstrip()} {url}"
            else:
                fallback = base[:278]
            system_prompt = (
                "Write a concise, professional X post under 270 characters summarizing this build or achievement. "
                "No hype emojis or clickbait. Include the link if provided."
            )
        else:
            fallback = f"{title}\n\n{details.strip()}{link_line}"
            system_prompt = f"Format a concise professional update for {platform} using only verified facts."

        prompt = (
            f"Platform: {platform}\n"
            f"Source type: {source_type}\n"
            f"Title: {title}\n"
            f"Details: {details}\n"
            f"URL: {url}"
        )
        res = self.llm.generate(prompt=prompt, system_prompt=system_prompt, fallback_text=fallback)
        content = res["text"].strip() or fallback
        if platform == "x" and len(content) > 280:
            content = content[:277] + "..."

        return {
            "platform": platform,
            "title": title,
            "content": content,
            "provider": res["provider"],
        }

    def polish_github_readme(
        self,
        repo_full_name: str,
        current_readme: str,
        repo_meta: Dict[str, Any] | None,
        goal: str,
    ) -> Dict[str, str]:
        meta_text = json.dumps(repo_meta or {}, indent=2)
        fallback = (
            current_readme.strip()
            or f"# {repo_full_name.split('/')[-1]}\n\n## Overview\n{(repo_meta or {}).get('description', 'Project repository.')}\n\n## Tech Stack\n- {(repo_meta or {}).get('language', 'Software')}\n\n## Setup\nDocument installation and usage steps here.\n"
        )
        system_prompt = (
            "You are a senior software engineer improving a GitHub README.md so recruiters and engineers "
            "immediately understand what the project does, its architecture, and how to run it. "
            "Use ONLY verified details from the existing README and repository metadata—never invent metrics or users."
        )
        prompt = (
            f"Repository: {repo_full_name}\n"
            f"Goal: {goal}\n"
            f"Repo Metadata:\n{meta_text}\n\n"
            f"Current README:\n{current_readme[:5000]}"
        )
        res = self.llm.generate(prompt=prompt, system_prompt=system_prompt, fallback_text=fallback)
        return {
            "repo_full_name": repo_full_name,
            "proposed_readme": res["text"].strip() or fallback,
            "provider": res["provider"],
        }
