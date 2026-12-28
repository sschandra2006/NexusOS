from __future__ import annotations

"""
Lightweight, zero-dependency (stdlib/httpx) headless Groq Free-Tier client for NEXUS.

- Stays 100% dormant unless GROQ_API_KEY is configured in personal/secrets/.env.local
  or Windows Credential Manager (never touches UI, never requires a credit card).
- Shared `httpx.Client` for TLS/connection pooling.
- Suffix-aware MIME inference for audio uploads (`.wav`, `.webm`, `.m4a`, `.mp3`, `.ogg`).
- Thread-safe HTTP `429` (`Retry-After`) & `5xx` cooldown circuit breaker so rate-limited
  requests fall back locally in <1 ms instead of stalling every subsequent command.
- Automatic single retry from `json_schema` -> `json_object` on HTTP `400`.
"""

import logging
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.core.security import redact_secrets

logger = logging.getLogger(__name__)

GROQ_BASE_URL = "https://api.groq.com/openai/v1"

_AUDIO_MIME_MAP: Dict[str, str] = {
    ".wav": "audio/wav",
    ".webm": "audio/webm",
    ".m4a": "audio/mp4",
    ".mp4": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".ogg": "audio/ogg",
    ".flac": "audio/flac",
}

_STATE_LOCK = threading.Lock()
_SHARED_CLIENT: Optional[httpx.Client] = None
_COOLDOWN_UNTIL: float = 0.0


def infer_audio_mime(filename: str) -> str:
    """Map audio filename suffix to its real Content-Type MIME string."""
    ext = Path(filename or "").suffix.lower()
    return _AUDIO_MIME_MAP.get(ext, "application/octet-stream")


def _get_shared_client() -> httpx.Client:
    global _SHARED_CLIENT
    with _STATE_LOCK:
        if _SHARED_CLIENT is None or _SHARED_CLIENT.is_closed:
            _SHARED_CLIENT = httpx.Client(
                limits=httpx.Limits(max_connections=6, max_keepalive_connections=3),
            )
        return _SHARED_CLIENT


def is_groq_in_cooldown() -> bool:
    with _STATE_LOCK:
        return time.monotonic() < _COOLDOWN_UNTIL


def _set_cooldown(seconds: float) -> None:
    global _COOLDOWN_UNTIL
    dur = max(1.0, min(120.0, float(seconds)))
    with _STATE_LOCK:
        _COOLDOWN_UNTIL = max(_COOLDOWN_UNTIL, time.monotonic() + dur)


def _parse_retry_after(resp: httpx.Response, default_sec: float = 30.0) -> float:
    raw = (resp.headers.get("retry-after") or "").strip()
    if raw:
        try:
            return max(5.0, min(120.0, float(raw)))
        except ValueError:
            pass
    return default_sec


def reset_groq_state() -> None:
    """Clear cooldown circuit breaker state (for deterministic unit tests)."""
    global _COOLDOWN_UNTIL
    with _STATE_LOCK:
        _COOLDOWN_UNTIL = 0.0


def transcribe_with_groq(
    audio_bytes: bytes,
    api_key: str,
    model: str = "whisper-large-v3-turbo",
    filename: str = "mic.wav",
    timeout: float = 10.0,
    *,
    client: Optional[httpx.Client] = None,
) -> Optional[Dict[str, Any]]:
    """Call Groq /audio/transcriptions; returns dict on success or None on cooldown/429/error."""
    key = (api_key or "").strip()
    if not key or not audio_bytes:
        return None
    if is_groq_in_cooldown():
        logger.debug("Groq STT skipped (cooldown active); using local fallback.")
        return None

    mime = infer_audio_mime(filename)
    http = client if client is not None else _get_shared_client()
    try:
        files = {"file": (filename, audio_bytes, mime)}
        data = {"model": model, "language": "en", "temperature": "0", "response_format": "verbose_json"}
        resp = http.post(
            f"{GROQ_BASE_URL}/audio/transcriptions",
            headers={"Authorization": f"Bearer {key}"},
            data=data,
            files=files,
            timeout=timeout,
        )
        if resp.status_code == 429:
            wait = _parse_retry_after(resp, default_sec=30.0)
            _set_cooldown(wait)
            logger.info("Groq STT rate-limited (429, cooldown %.0fs); falling back to local STT.", wait)
            return None
        if resp.status_code >= 500:
            _set_cooldown(10.0)
            logger.warning("Groq STT returned %s (cooldown 10s); falling back to local STT.", resp.status_code)
            return None
        if resp.status_code != 200:
            logger.warning(
                "Groq STT returned %s: %s; falling back to local STT.",
                resp.status_code,
                redact_secrets(resp.text[:160]),
            )
            return None
        body = resp.json()
        text = str(body.get("text") or "").strip()
        return {"text": text, "raw": body, "model": model}
    except Exception as exc:
        logger.warning("Groq STT unavailable (%s); falling back to local STT.", redact_secrets(str(exc)))
        return None


def chat_with_groq(
    messages: List[Dict[str, Any]],
    api_key: str,
    model: str = "qwen/qwen3.8-27b",
    *,
    tools: Optional[List[Dict[str, Any]]] = None,
    temperature: float = 0.2,
    max_tokens: int = 360,
    response_format: Optional[Dict[str, Any]] = None,
    timeout: float = 15.0,
    client: Optional[httpx.Client] = None,
) -> Optional[Dict[str, Any]]:
    """Call Groq /chat/completions; returns assistant message dict or None on cooldown/429/error."""
    key = (api_key or "").strip()
    if not key:
        return None
    if is_groq_in_cooldown():
        logger.debug("Groq LLM skipped (cooldown active); using local fallback.")
        return None

    payload: Dict[str, Any] = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"
    if response_format:
        payload["response_format"] = response_format

    http = client if client is not None else _get_shared_client()
    try:
        resp = http.post(
            f"{GROQ_BASE_URL}/chat/completions",
            headers={
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            },
            json=payload,
            timeout=timeout,
        )
        # If Groq rejects strict `json_schema` with HTTP 400, retry once with `json_object`.
        if (
            resp.status_code == 400
            and isinstance(response_format, dict)
            and response_format.get("type") == "json_schema"
        ):
            fallback_payload = {**payload, "response_format": {"type": "json_object"}}
            resp = http.post(
                f"{GROQ_BASE_URL}/chat/completions",
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                },
                json=fallback_payload,
                timeout=timeout,
            )
        if resp.status_code == 429:
            wait = _parse_retry_after(resp, default_sec=30.0)
            _set_cooldown(wait)
            logger.info("Groq LLM rate-limited (429, cooldown %.0fs); falling back to local model.", wait)
            return None
        if resp.status_code >= 500:
            _set_cooldown(10.0)
            logger.warning("Groq LLM (%s) returned %s (cooldown 10s); falling back locally.", model, resp.status_code)
            return None
        if resp.status_code != 200:
            logger.warning("Groq LLM (%s) returned %s: %s", model, resp.status_code, redact_secrets(resp.text[:160]))
            return None
        choices = resp.json().get("choices") or []
        if not choices:
            return None
        msg = choices[0].get("message")
        return msg if isinstance(msg, dict) else None
    except Exception as exc:
        logger.warning("Groq LLM unavailable (%s); falling back to local model.", redact_secrets(str(exc)))
        return None
