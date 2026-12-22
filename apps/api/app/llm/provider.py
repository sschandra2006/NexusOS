from __future__ import annotations

import logging
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional
import httpx

from app.core.config import Settings
from app.core.security import redact_secrets

logger = logging.getLogger(__name__)


def _find_ollama_exe() -> Optional[str]:
    import os

    found = shutil.which("ollama")
    if found:
        return found
    candidate = Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "Ollama" / "ollama.exe"
    return str(candidate) if candidate.exists() else None


class LLMProvider:
    """Unified interface for Gemini, OpenAI, Ollama (lazy on-demand), safe offline fallback, and strict Gemini mode."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._ollama_lock = threading.Lock()
        self._managed_ollama_proc: Optional[subprocess.Popen] = None
        self.last_ollama_used_at: float = 0.0
        self.ollama_idle_stop_sec: float = 600.0  # Stop lazy ollama serve after 10 min idle

    def _is_ollama_online(self, timeout: float = 0.8) -> bool:
        base = self.settings.ollama_base_url.rstrip("/")
        try:
            with httpx.Client(timeout=timeout) as client:
                r = client.get(f"{base}/api/tags")
                return r.status_code == 200
        except Exception:
            return False

    def ensure_ollama_running(self, timeout_sec: float = 25.0) -> bool:
        """Start `ollama serve` lazily on demand when a System 2 command actually needs it."""
        if self._is_ollama_online(timeout=0.8):
            self.last_ollama_used_at = time.monotonic()
            return True
        exe = _find_ollama_exe()
        if not exe:
            return False
        import os

        with self._ollama_lock:
            if self._is_ollama_online(timeout=0.8):
                self.last_ollama_used_at = time.monotonic()
                return True
            if self._managed_ollama_proc is None or self._managed_ollama_proc.poll() is not None:
                env = os.environ.copy()
                env.setdefault("OLLAMA_HOST", "127.0.0.1:11434")
                env.setdefault("OLLAMA_MAX_LOADED_MODELS", "1")
                env.setdefault("OLLAMA_KEEP_ALIVE", str(getattr(self.settings, "ollama_keep_alive", "2m")))
                env.setdefault("OLLAMA_NUM_PARALLEL", "1")
                env.setdefault("OLLAMA_NO_CLOUD", "1")
                creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                logger.info("Lazy-starting ollama serve on demand...")
                self._managed_ollama_proc = subprocess.Popen(
                    [exe, "serve"],
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=creation,
                )
            deadline = time.monotonic() + timeout_sec
            while time.monotonic() < deadline:
                if self._is_ollama_online(timeout=0.8):
                    self.last_ollama_used_at = time.monotonic()
                    return True
                if self._managed_ollama_proc.poll() is not None:
                    return False
                time.sleep(0.25)
        return self._is_ollama_online(timeout=0.8)

    def ollama_runtime_status(self) -> Dict[str, object]:
        online = self._is_ollama_online(timeout=0.6)
        loaded_models: List[str] = []
        if online:
            base = self.settings.ollama_base_url.rstrip("/")
            try:
                with httpx.Client(timeout=0.8) as client:
                    r = client.get(f"{base}/api/ps")
                    if r.status_code == 200:
                        loaded_models = [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
            except Exception:
                pass
        idle_sec = round(max(0.0, time.monotonic() - self.last_ollama_used_at), 1) if self.last_ollama_used_at > 0 else 0.0
        return {
            "ollama_online": online,
            "loaded_models": loaded_models,
            "managed_by_api": self._managed_ollama_proc is not None and self._managed_ollama_proc.poll() is None,
            "idle_seconds": idle_sec,
            "idle_stop_sec": self.ollama_idle_stop_sec,
            "keep_alive": getattr(self.settings, "ollama_keep_alive", "2m"),
        }

    def stop_managed_ollama(self, only_if_idle_sec: float = 0.0) -> bool:
        """Stop lazy-spawned `ollama serve` to reclaim GPU/RAM when idle or shutting down."""
        with self._ollama_lock:
            proc = self._managed_ollama_proc
            if proc is None or proc.poll() is not None:
                self._managed_ollama_proc = None
                return False
            if only_if_idle_sec > 0 and self.last_ollama_used_at > 0:
                if (time.monotonic() - self.last_ollama_used_at) < only_if_idle_sec:
                    return False
            self.unload_ollama()
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            self._managed_ollama_proc = None
            return True

    def active_provider(self) -> str:
        if self.settings.nexus_strict_gemini:
            return "gemini" if self.settings.gemini_api_key else "gemini_unavailable"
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
            "strict_gemini": str(bool(self.settings.nexus_strict_gemini)).lower(),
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
        if provider == "gemini_unavailable":
            return {
                "provider": "gemini_unavailable",
                "text": "Strict Gemini mode is enabled, but GEMINI_API_KEY is not configured. Configure it in Windows Credential Manager or personal/secrets/.env.local.",
            }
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
            if self.settings.nexus_strict_gemini:
                return {
                    "provider": "gemini_error",
                    "text": f"Gemini request failed and automatic provider switching is disabled: {redact_secrets(str(exc))}",
                }

        # Automatic secondary fallback only when strict Gemini mode is OFF
        if not self.settings.nexus_strict_gemini and provider == "ollama":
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

    def generate_fast_json(self, prompt: str, system_prompt: str = "Output strict JSON only.") -> Optional[str]:
        """Single fast non-thinking JSON call (1–3s on qwen3:4b) for intent/action classification."""
        provider = self.active_provider()
        try:
            if provider == "gemini" and self.settings.gemini_api_key:
                return self._call_gemini(prompt, system_prompt)
            if provider == "openai" and self.settings.openai_api_key:
                return self._call_openai(prompt, system_prompt)
            if provider == "ollama":
                if not self.ensure_ollama_running(timeout_sec=20.0):
                    return None
                base = self.settings.ollama_base_url.rstrip("/")
                model_name = (self.settings.ollama_model or "").strip()
                messages: List[Dict[str, str]] = []
                if system_prompt:
                    messages.append({"role": "system", "content": system_prompt})
                messages.append({"role": "user", "content": prompt})
                payload: Dict[str, object] = {
                    "model": model_name,
                    "messages": messages,
                    "stream": False,
                    "format": "json",
                    "think": False,
                    "keep_alive": getattr(self.settings, "ollama_keep_alive", "2m"),
                    "options": {
                        "temperature": 0.0,
                        "num_predict": 160,
                        "num_ctx": min(2048, int(getattr(self.settings, "ollama_num_ctx", 4096))),
                    },
                }
                with httpx.Client(timeout=20.0) as client:
                    resp = client.post(f"{base}/api/chat", json=payload)
                    resp.raise_for_status()
                    self.last_ollama_used_at = time.monotonic()
                    data = resp.json()
                    return (data.get("message", {}).get("content") or "").strip() or None
        except Exception as exc:
            logger.warning("Fast JSON call failed (%s): %s", provider, redact_secrets(str(exc)))
        return None

    def _call_ollama(self, prompt: str, system_prompt: str, think: bool = False) -> str:
        import re

        if not self.ensure_ollama_running(timeout_sec=25.0):
            raise RuntimeError("Ollama server could not be started on demand.")

        base = self.settings.ollama_base_url.rstrip("/")
        model_name = (self.settings.ollama_model or "").strip()
        model_low = model_name.lower()
        is_qwen3 = "qwen3" in model_low

        if is_qwen3:
            # Default think=False avoids burning num_predict inside <think> and returning empty content!
            messages: List[Dict[str, str]] = []
            if system_prompt:
                messages.append({"role": "system", "content": system_prompt})
            messages.append({"role": "user", "content": prompt})
            payload: Dict[str, object] = {
                "model": model_name,
                "messages": messages,
                "stream": False,
                "think": bool(think),
                "keep_alive": getattr(self.settings, "ollama_keep_alive", "2m"),
                "options": {
                    "temperature": 0.3,
                    "num_predict": 320 if not think else 900,
                    "num_ctx": int(getattr(self.settings, "ollama_num_ctx", 4096)),
                },
            }
            with httpx.Client(timeout=35.0 if not think else 60.0) as client:
                resp = client.post(f"{base}/api/chat", json=payload)
                resp.raise_for_status()
                self.last_ollama_used_at = time.monotonic()
                data = resp.json()
                text = (data.get("message", {}).get("content") or "").strip()
        else:
            full_prompt = f"{system_prompt}\n\n{prompt}".strip() if system_prompt else prompt
            payload = {
                "model": model_name,
                "prompt": full_prompt,
                "stream": False,
                "keep_alive": getattr(self.settings, "ollama_keep_alive", "2m"),
                "options": {
                    "temperature": 0.3,
                    "num_predict": 360,
                    "num_ctx": int(getattr(self.settings, "ollama_num_ctx", 4096)),
                },
            }
            with httpx.Client(timeout=35.0) as client:
                resp = client.post(f"{base}/api/generate", json=payload)
                resp.raise_for_status()
                self.last_ollama_used_at = time.monotonic()
                data = resp.json()
                text = (data.get("response") or "").strip()

        # Defensive strip of any leaked <think>...</think> or orphan closing tag
        if "</think>" in text:
            text = text.split("</think>")[-1].strip()
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.DOTALL).strip()
        if not text:
            raise RuntimeError(f"Ollama ({model_name}) returned an empty response.")
        return text

    def unload_ollama(self) -> Dict[str, object]:
        """Immediately flush loaded Ollama model(s) from VRAM/RAM (keep_alive: 0)."""
        base = self.settings.ollama_base_url.rstrip("/")
        unloaded: List[str] = []
        try:
            with httpx.Client(timeout=5.0) as client:
                tags_resp = client.get(f"{base}/api/ps")
                models = [
                    m.get("name", "")
                    for m in (tags_resp.json().get("models", []) if tags_resp.status_code == 200 else [])
                    if m.get("name")
                ]
                if not models and self.settings.ollama_model:
                    models = [self.settings.ollama_model]
                for name in models:
                    r = client.post(f"{base}/api/generate", json={"model": name, "keep_alive": 0, "prompt": ""})
                    if r.status_code == 200:
                        unloaded.append(name)
        except Exception as exc:
            return {"ok": False, "unloaded": unloaded, "error": redact_secrets(str(exc))}
        return {"ok": True, "unloaded": unloaded}
