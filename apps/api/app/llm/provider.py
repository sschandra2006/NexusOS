from __future__ import annotations

import logging
import re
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
from app.llm.llamacpp_client import LlamaCppClient

logger = logging.getLogger(__name__)


_REASONING_LEAK_START_RE = re.compile(
    r"^\s*(?:"
    r"okay,\s*(?:the user|let me|let's see|let's check|so the user|i need to|they said|hmm)|"
    r"ok,\s*(?:the user|let me|let's see|let's check|so the user)|"
    r"hmm[,.\s]+(?:that's|the user|let me|what|it sounds|this looks)|"
    r"let me (?:think|break (?:it|this) down|analyze|figure out|re-?read)|"
    r"wait,\s*(?:the user|let me|what did|is that|could they)|"
    r"first,\s*(?:let's|i should|i need to) (?:understand|check|figure out|analyze)|"
    r"we are in (?:a|the) (?:mode|\"?no_think\"?|direct|antigravity\s+active\s+window)\b|"
    r"in\s+the\s+\"?no_think\"?\s+mode\b|"
    r"the\s+active\s+window\s+is\b|"
    r"the user says\s*[:\"]|"
    r"so,\s*the user says\b|"
    r"i need to respond directly to\b|"
    r"as the user's assistant,\s*i must\b|"
    r"note:\s*the user said\b|"
    r"but what(?:'s| is) the correct answer here\b|"
    r"as nexus,\s*i must respond\b|"
    r"thinking process:|"
    r"internal reasoning:"
    r")",
    flags=re.IGNORECASE,
)
_FINAL_ANSWER_SPLIT_RE = re.compile(
    r"(?:^|\n)\s*(?:final answer|final response|answer|response)\s*:\s*",
    flags=re.IGNORECASE,
)


def strip_reasoning_leak(text: str) -> str:
    """
    Strip tagged <think>...</think> blocks, unclosed <think> tails, and obvious
    untagged Qwen3 internal monologue leaks while preserving normal answers verbatim.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return ""
    if "</think>" in cleaned:
        cleaned = cleaned.split("</think>")[-1].strip()
    cleaned = re.sub(r"<think>.*?</think>", "", cleaned, flags=re.DOTALL).strip()
    if "<think>" in cleaned:
        cleaned = cleaned.split("<think>")[0].strip()
    if not cleaned:
        return ""
    if not _REASONING_LEAK_START_RE.match(cleaned):
        return cleaned

    # If the model explicitly separated a final answer, return only that tail.
    parts = _FINAL_ANSWER_SPLIT_RE.split(cleaned)
    if len(parts) > 1:
        tail = parts[-1].strip()
        if tail and not _REASONING_LEAK_START_RE.match(tail):
            return tail

    # Check if the monologue ended before a clean final paragraph.
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", cleaned) if p.strip()]
    if len(paragraphs) >= 2:
        last_para = paragraphs[-1]
        if not _REASONING_LEAK_START_RE.match(last_para) and not re.match(
            r"^(?:so|maybe|perhaps|could|wait|hmm|let me|i should|actually|or maybe)\b",
            last_para,
            flags=re.IGNORECASE,
        ):
            return last_para

    # Entire output is an untagged reasoning monologue (often truncated mid-thought).
    return ""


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
        self.llamacpp = LlamaCppClient(settings)
        self._ollama_lock = threading.Lock()
        self._managed_ollama_proc: Optional[subprocess.Popen] = None
        self.last_ollama_used_at: float = 0.0
        self._ollama_alive_checked_at: float = 0.0
        self.ollama_idle_stop_sec: float = 600.0  # Stop lazy ollama serve after 10 min idle
        self._http = httpx.Client(
            timeout=httpx.Timeout(35.0, connect=2.0),
            limits=httpx.Limits(max_connections=8, max_keepalive_connections=4),
        )

    def _is_ollama_online(self, timeout: float = 0.8, use_cache: bool = False) -> bool:
        now = time.monotonic()
        if use_cache and self._ollama_alive_checked_at > 0 and (now - self._ollama_alive_checked_at) < 10.0:
            return True
        base = self.settings.ollama_base_url.rstrip("/")
        try:
            r = self._http.get(f"{base}/api/tags", timeout=timeout)
            ok = r.status_code == 200
            if ok:
                self._ollama_alive_checked_at = now
            return ok
        except Exception:
            self._ollama_alive_checked_at = 0.0
            return False

    def ensure_ollama_running(self, timeout_sec: float = 25.0) -> bool:
        """Start `ollama serve` lazily on demand when a System 2 command actually needs it."""
        if self._is_ollama_online(timeout=0.8, use_cache=True):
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
                env.setdefault("OLLAMA_FLASH_ATTENTION", "1")
                env.setdefault("OLLAMA_KV_CACHE_TYPE", "q8_0")
                env.setdefault("OLLAMA_NO_CLOUD", "1")
                creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                ollama_log = Path(__file__).resolve().parents[4] / "personal" / "logs" / "ollama.log"
                ollama_log.parent.mkdir(parents=True, exist_ok=True)
                logger.info("Lazy-starting ollama serve on demand (log: %s)...", ollama_log)
                log_fh = ollama_log.open("a", encoding="utf-8")
                try:
                    self._managed_ollama_proc = subprocess.Popen(
                        [exe, "serve"],
                        env=env,
                        stdout=log_fh,
                        stderr=log_fh,
                        creationflags=creation,
                    )
                finally:
                    log_fh.close()
            deadline = time.monotonic() + timeout_sec
            while time.monotonic() < deadline:
                if self._is_ollama_online(timeout=0.8):
                    self.last_ollama_used_at = time.monotonic()
                    return True
                rc = self._managed_ollama_proc.poll()
                if rc is not None:
                    logger.warning("ollama serve exited early with returncode=%s", rc)
                    self._managed_ollama_proc = None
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
            self._ollama_alive_checked_at = 0.0
            return True

    def active_provider(self) -> str:
        if self.settings.nexus_strict_gemini:
            return "gemini" if self.settings.gemini_api_key else "gemini_unavailable"
        choice = (self.settings.nexus_llm_provider or "auto").lower()
        if choice != "auto":
            return choice
        if self.settings.gemini_api_key:
            return "gemini"
        if getattr(self.settings, "groq_api_key", ""):
            return "groq"
        if self.settings.openai_api_key:
            return "openai"
        if self.settings.ollama_base_url:
            return "ollama"
        return "offline"

    def check_thinking_model_warning(self, model_name: Optional[str] = None, gguf_name: str = "") -> Optional[str]:
        """
        Pure local warning detector for thinking-only model variants (e.g. GGUF `general.finetune = "Thinking"`)
        discovered via REA header audit. Never launches Ollama or hits the network.
        """
        name = (model_name if model_name is not None else (self.settings.ollama_model or "")).strip()
        low = f"{name} {gguf_name}".lower()
        if "thinking" in low:
            return (
                f"Configured local model '{name}' is a thinking-only variant; "
                "use a non-thinking Instruct model (e.g. qwen2.5:3b) "
                "to avoid reasoning leaks, tool-call stalls, and wasted tokens."
            )
        return None

    def status(self) -> Dict[str, str]:
        warning = self.check_thinking_model_warning()
        out = {
            "configured_mode": self.settings.nexus_llm_provider,
            "active_provider": self.active_provider(),
            "strict_gemini": str(bool(self.settings.nexus_strict_gemini)).lower(),
            "gemini_configured": str(bool(self.settings.gemini_api_key)).lower(),
            "groq_configured": str(bool(getattr(self.settings, "groq_api_key", ""))).lower(),
            "openai_configured": str(bool(self.settings.openai_api_key)).lower(),
            "ollama_url": self.settings.ollama_base_url,
            "ollama_model": (self.settings.ollama_model or "").strip(),
        }
        if warning:
            out["model_warning"] = warning
        return out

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
            if provider == "groq" and getattr(self.settings, "groq_api_key", ""):
                text = self._call_groq(prompt, system_prompt)
                if text:
                    return {"provider": "groq", "text": text}
                raise RuntimeError("Groq rate-limited or unavailable.")
            if provider == "openai" and self.settings.openai_api_key:
                text = self._call_openai(prompt, system_prompt)
                return {"provider": "openai", "text": text}
            if provider == "llamacpp":
                msg = self.llamacpp.chat_completion(
                    messages=([{"role": "system", "content": system_prompt}] if system_prompt else [])
                    + [{"role": "user", "content": prompt}],
                    temperature=0.3,
                    max_tokens=360,
                    cache_prompt=True,
                )
                if msg and str(msg.get("content") or "").strip():
                    return {"provider": "llamacpp", "text": strip_reasoning_leak(str(msg["content"]).strip())}
                raise RuntimeError("llama-server unavailable or returned empty response.")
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
        if not self.settings.nexus_strict_gemini and provider == "llamacpp" and self.settings.ollama_base_url:
            try:
                return {"provider": "ollama", "text": self._call_ollama(prompt, system_prompt)}
            except Exception as exc:
                logger.warning("Local Ollama fallback after llama-server failed: %s", redact_secrets(str(exc)))
        if not self.settings.nexus_strict_gemini and provider == "groq" and self.settings.ollama_base_url:
            try:
                return {"provider": "ollama", "text": self._call_ollama(prompt, system_prompt)}
            except Exception as exc:
                logger.warning("Local Ollama fallback after Groq failed: %s", redact_secrets(str(exc)))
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

    def _call_groq(self, prompt: str, system_prompt: str) -> str:
        from app.llm.groq_client import chat_with_groq

        api_key = getattr(self.settings, "groq_api_key", "")
        if not api_key:
            return ""
        messages: List[Dict[str, object]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})
        for model in (
            getattr(self.settings, "groq_llm_model", "qwen/qwen3.8-27b"),
            getattr(self.settings, "groq_fallback_llm_model", "openai/gpt-oss-20b"),
        ):
            if not model:
                continue
            msg = chat_with_groq(messages=messages, api_key=api_key, model=model, temperature=0.3, max_tokens=360)
            if msg:
                txt = strip_reasoning_leak(str(msg.get("content") or "").strip())
                if txt:
                    return txt
        return ""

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

    def chat_with_tools(
        self,
        messages: List[Dict[str, object]],
        tools: List[Dict[str, object]],
        timeout: float = 25.0,
        stop_event: Optional[threading.Event] = None,
    ) -> Optional[Dict[str, object]]:
        """Native tool-calling turn via optional Groq Free Tier, opt-in llama-server, or local Ollama."""
        prov = self.active_provider()
        if prov == "llamacpp":
            msg = self.llamacpp.chat_completion(
                messages=messages,
                tools=tools,
                temperature=0.0,
                max_tokens=240,
                cache_prompt=True,
                slot_id=0,
                stream_stop_event=stop_event,
                timeout=timeout,
            )
            if msg is not None:
                return msg
            if self.settings.nexus_strict_gemini:
                return None
            prov = "ollama"
        if prov == "groq" and getattr(self.settings, "groq_api_key", ""):
            if stop_event is not None and stop_event.is_set():
                return None
            from app.llm.groq_client import chat_with_groq

            for model in (
                getattr(self.settings, "groq_llm_model", "qwen/qwen3.8-27b"),
                getattr(self.settings, "groq_fallback_llm_model", "openai/gpt-oss-20b"),
            ):
                if not model:
                    continue
                if stop_event is not None and stop_event.is_set():
                    return None
                msg = chat_with_groq(
                    messages=messages,
                    api_key=self.settings.groq_api_key,
                    model=model,
                    tools=tools,
                    temperature=0.0,
                    max_tokens=320,
                    timeout=min(timeout, 18.0),
                )
                if msg is not None:
                    if isinstance(msg.get("content"), str) and msg["content"]:
                        msg = {**msg, "content": strip_reasoning_leak(msg["content"])}
                    return msg
            if self.settings.nexus_strict_gemini:
                return None
            prov = "llamacpp" if (self.llamacpp._binary_exists() and self.llamacpp._model_exists()) else "ollama"
        if prov == "llamacpp":
            msg = self.llamacpp.chat_completion(
                messages=messages,
                tools=tools,
                temperature=0.0,
                max_tokens=240,
                cache_prompt=True,
                slot_id=0,
                stream_stop_event=stop_event,
                timeout=timeout,
            )
            if msg is not None:
                return msg
            if self.settings.nexus_strict_gemini:
                return None
            prov = "ollama"
        if prov != "ollama":
            return None
        try:
            if not self.ensure_ollama_running(timeout_sec=20.0):
                return None
            base = self.settings.ollama_base_url.rstrip("/")
            model_name = (self.settings.ollama_model or "").strip()
            payload: Dict[str, object] = {
                "model": model_name,
                "messages": messages,
                "tools": tools,
                "stream": False,
                "think": False,
                "keep_alive": getattr(self.settings, "ollama_keep_alive", "2m"),
                "options": {
                    "temperature": 0.0,
                    "num_predict": 240,
                    "num_ctx": int(getattr(self.settings, "ollama_num_ctx", 2048)),
                },
            }
            resp = self._http.post(f"{base}/api/chat", json=payload, timeout=timeout)
            resp.raise_for_status()
            now = time.monotonic()
            self.last_ollama_used_at = now
            self._ollama_alive_checked_at = now
            msg = resp.json().get("message")
            return msg if isinstance(msg, dict) else None
        except Exception as exc:
            logger.warning("chat_with_tools failed (ollama): %s", redact_secrets(str(exc)))
            return None

    def generate_fast_json(
        self,
        prompt: str,
        system_prompt: str = "Output strict JSON only.",
        json_schema: Optional[Dict[str, object]] = None,
    ) -> Optional[str]:
        """Single fast non-thinking JSON call (schema-constrained on Ollama / llama.cpp)."""
        provider = self.active_provider()
        try:
            if provider == "gemini" and self.settings.gemini_api_key:
                return self._call_gemini(prompt, system_prompt)
            if provider == "groq" and getattr(self.settings, "groq_api_key", ""):
                from app.llm.groq_client import chat_with_groq
                from app.llm.schemas import schema_to_openai_response_format

                g_msgs: List[Dict[str, object]] = []
                if system_prompt:
                    g_msgs.append({"role": "system", "content": system_prompt})
                g_msgs.append({"role": "user", "content": prompt})
                rf: Dict[str, object] = (
                    schema_to_openai_response_format(json_schema)
                    if json_schema is not None
                    else {"type": "json_object"}
                )
                for model in (
                    getattr(self.settings, "groq_llm_model", "qwen/qwen3.8-27b"),
                    getattr(self.settings, "groq_fallback_llm_model", "openai/gpt-oss-20b"),
                ):
                    if not model:
                        continue
                    g_msg = chat_with_groq(
                        messages=g_msgs,
                        api_key=self.settings.groq_api_key,
                        model=model,
                        temperature=0.0,
                        max_tokens=200,
                        response_format=rf,
                        timeout=12.0,
                    )
                    if g_msg and str(g_msg.get("content") or "").strip():
                        return str(g_msg["content"]).strip()
                if self.settings.nexus_strict_gemini:
                    return None
                provider = "llamacpp" if (self.llamacpp._binary_exists() and self.llamacpp._model_exists()) else "ollama"
            if provider == "openai" and self.settings.openai_api_key:
                return self._call_openai(prompt, system_prompt)
            if provider == "llamacpp":
                l_msgs: List[Dict[str, object]] = []
                if system_prompt:
                    l_msgs.append({"role": "system", "content": system_prompt})
                l_msgs.append({"role": "user", "content": prompt})
                l_msg = self.llamacpp.chat_completion(
                    messages=l_msgs,
                    json_schema=json_schema,
                    temperature=0.0,
                    max_tokens=160,
                    cache_prompt=True,
                    slot_id=0,
                    timeout=20.0,
                )
                if l_msg and str(l_msg.get("content") or "").strip():
                    return str(l_msg["content"]).strip()
                provider = "ollama"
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
                    "format": json_schema if json_schema is not None else "json",
                    "think": False,
                    "keep_alive": getattr(self.settings, "ollama_keep_alive", "2m"),
                    "options": {
                        "temperature": 0.0,
                        "num_predict": 160,
                        "num_ctx": min(2048, int(getattr(self.settings, "ollama_num_ctx", 2048))),
                    },
                }
                resp = self._http.post(f"{base}/api/chat", json=payload, timeout=20.0)
                resp.raise_for_status()
                now = time.monotonic()
                self.last_ollama_used_at = now
                self._ollama_alive_checked_at = now
                data = resp.json()
                return (data.get("message", {}).get("content") or "").strip() or None
        except Exception as exc:
            logger.warning("Fast JSON call failed (%s): %s", provider, redact_secrets(str(exc)))
        return None

    def _call_ollama(self, prompt: str, system_prompt: str, think: bool = False) -> str:
        if not self.ensure_ollama_running(timeout_sec=25.0):
            raise RuntimeError("Ollama server could not be started on demand.")

        base = self.settings.ollama_base_url.rstrip("/")
        model_name = (self.settings.ollama_model or "").strip()
        model_low = model_name.lower()
        is_qwen3 = "qwen3" in model_low

        if is_qwen3:
            # Default think=False avoids burning num_predict inside <think> and suppresses untagged monologue leaks.
            messages: List[Dict[str, str]] = []
            direct_guard = "Respond directly with the final answer only. Do not show thinking or internal reasoning."
            sys_text = f"{system_prompt.strip()} {direct_guard}".strip() if system_prompt else direct_guard
            messages.append({"role": "system", "content": sys_text})
            user_text = prompt if think or prompt.lstrip().startswith("/no_think") else f"/no_think\n{prompt}"
            messages.append({"role": "user", "content": user_text})
            payload: Dict[str, object] = {
                "model": model_name,
                "messages": messages,
                "stream": False,
                "think": bool(think),
                "keep_alive": getattr(self.settings, "ollama_keep_alive", "2m"),
                "options": {
                    "temperature": 0.3,
                    "num_predict": 320 if not think else 900,
                    "num_ctx": int(getattr(self.settings, "ollama_num_ctx", 2048)),
                },
            }
            resp = self._http.post(f"{base}/api/chat", json=payload, timeout=35.0 if not think else 60.0)
            resp.raise_for_status()
            now = time.monotonic()
            self.last_ollama_used_at = now
            self._ollama_alive_checked_at = now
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
                    "num_ctx": int(getattr(self.settings, "ollama_num_ctx", 2048)),
                },
            }
            resp = self._http.post(f"{base}/api/generate", json=payload, timeout=35.0)
            resp.raise_for_status()
            now = time.monotonic()
            self.last_ollama_used_at = now
            self._ollama_alive_checked_at = now
            data = resp.json()
            text = (data.get("response") or "").strip()

        text = strip_reasoning_leak(text)
        if not text:
            raise RuntimeError(f"Ollama ({model_name}) returned an empty or reasoning-only response.")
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

    def llamacpp_runtime_status(self) -> Dict[str, object]:
        return self.llamacpp.runtime_status()

    def stop_managed_llamacpp(self, only_if_idle_sec: float = 0.0) -> bool:
        return self.llamacpp.stop(only_if_idle_sec=only_if_idle_sec)
