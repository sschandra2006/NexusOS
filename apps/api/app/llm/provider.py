from __future__ import annotations

import logging
from typing import Dict, List, Optional
import httpx

from app.core.config import Settings
from app.core.security import redact_secrets

logger = logging.getLogger(__name__)


class LLMProvider:
    """Unified interface for Gemini, OpenAI, Ollama, and safe offline fallback."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def active_provider(self) -> str:
        choice = (self.settings.nexus_llm_provider or "auto").lower()
        if choice != "auto":
            return choice
        if self.settings.gemini_api_key:
            return "gemini"
        if self.settings.openai_api_key:
            return "openai"
        if self.settings.ollama_base_url:
            return "ollama"
        return "offline"

    def status(self) -> Dict[str, str]:
        return {
            "configured_mode": self.settings.nexus_llm_provider,
            "active_provider": self.active_provider(),
            "gemini_configured": str(bool(self.settings.gemini_api_key)).lower(),
            "openai_configured": str(bool(self.settings.openai_api_key)).lower(),
            "ollama_url": self.settings.ollama_base_url,
        }

    def generate(
        self,
        prompt: str,
        system_prompt: str = "",
        fallback_text: Optional[str] = None,
    ) -> Dict[str, str]:
        provider = self.active_provider()
        try:
            if provider == "gemini" and self.settings.gemini_api_key:
                text = self._call_gemini(prompt, system_prompt)
                return {"provider": "gemini", "text": text}
            if provider == "openai" and self.settings.openai_api_key:
                text = self._call_openai(prompt, system_prompt)
                return {"provider": "openai", "text": text}
            if provider == "ollama":
                text = self._call_ollama(prompt, system_prompt)
                return {"provider": "ollama", "text": text}
        except Exception as exc:
            logger.warning("LLM provider '%s' failed: %s", provider, redact_secrets(str(exc)))

        # Automatic secondary fallback if auto-mode failed on Ollama/remote
        if provider == "ollama":
            if self.settings.gemini_api_key:
                try:
                    return {"provider": "gemini", "text": self._call_gemini(prompt, system_prompt)}
                except Exception:
                    pass
            if self.settings.openai_api_key:
                try:
                    return {"provider": "openai", "text": self._call_openai(prompt, system_prompt)}
                except Exception:
                    pass

        return {
            "provider": "offline",
            "text": fallback_text
            or "No live LLM provider is reachable yet. Configure GEMINI_API_KEY, OPENAI_API_KEY, or Ollama in personal/secrets/.env.local for generative responses.",
        }

    def _call_gemini(self, prompt: str, system_prompt: str) -> str:
        from google import genai
        from google.genai import types

        client = genai.Client(api_key=self.settings.gemini_api_key)
        config = types.GenerateContentConfig(
            system_instruction=system_prompt or None,
            temperature=0.3,
        )
        response = client.models.generate_content(
            model=self.settings.gemini_model,
            contents=prompt,
            config=config,
        )
        return (response.text or "").strip()

    def _call_openai(self, prompt: str, system_prompt: str) -> str:
        from openai import OpenAI

        client = OpenAI(api_key=self.settings.openai_api_key)
        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        resp = client.chat.completions.create(
            model=self.settings.openai_model,
            messages=messages,
            temperature=0.3,
        )
        return (resp.choices[0].message.content or "").strip()

    def _call_ollama(self, prompt: str, system_prompt: str) -> str:
        url = f"{self.settings.ollama_base_url.rstrip('/')}/api/generate"
        full_prompt = f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                url,
                json={"model": self.settings.ollama_model, "prompt": full_prompt, "stream": False},
            )
            resp.raise_for_status()
            data = resp.json()
            return (data.get("response") or "").strip()
