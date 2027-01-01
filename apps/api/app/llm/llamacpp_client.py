from __future__ import annotations

"""
Opt-in lazy-managed `llama.cpp` (`llama-server`) client for NEXUS.

Engineered specifically around 4 GB VRAM budgets (RTX 3050 Laptop GPU, sm_86):
- `-c 2048 -np 1 -fa on -b 512 -ub 256`
- Asymmetric quantized KV cache: `--cache-type-k q4_0 --cache-type-v q8_0`
- Prompt prefix caching & persistent slots: `cache_prompt: true`, `slot_id: 0`,
  `--cache-ram 256 --slot-save-path <vault>/cache/llama_slots`
- Strict JSON Schema / GBNF grammar enforcement via `response_format`
- Streaming SSE mode with cooperative `stop_event` mid-token cancellation
  (mirrors Rust `ExecutionEpoch` revocation semantics)
- Strict localhost-only binding (`127.0.0.1`) and idle auto-stop (0 MB idle VRAM)
"""

import json
import logging
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

from app.core.config import Settings
from app.core.security import redact_secrets
from app.llm.schemas import schema_to_openai_response_format

logger = logging.getLogger(__name__)


class LlamaCppClient:
    """Thread-safe lazy client for local `llama-server`."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._lock = threading.Lock()
        self._proc: Optional[subprocess.Popen] = None
        self.last_used_at: float = 0.0
        self._alive_checked_at: float = 0.0
        self.idle_stop_sec: float = float(getattr(settings, "llamacpp_idle_stop_sec", 600))
        self._http = httpx.Client(
            timeout=httpx.Timeout(35.0, connect=2.0),
            limits=httpx.Limits(max_connections=4, max_keepalive_connections=2),
        )

    @property
    def base_url(self) -> str:
        raw = str(getattr(self.settings, "llamacpp_base_url", "http://127.0.0.1:8081")).rstrip("/")
        # Normalize trailing /v1 so OpenAI-style URLs (e.g. http://localhost:8080/v1) never hit /v1/v1 or /v1/health
        if raw.lower().endswith("/v1"):
            raw = raw[:-3].rstrip("/")
        return raw

    @property
    def binary_path(self) -> Path:
        raw = str(getattr(self.settings, "llamacpp_bin", "") or "").strip()
        return Path(raw) if raw else Path("")

    @property
    def model_path(self) -> Path:
        raw = str(getattr(self.settings, "llamacpp_model_path", "") or "").strip()
        return Path(raw) if raw else Path("")

    def _binary_exists(self) -> bool:
        raw = str(getattr(self.settings, "llamacpp_bin", "") or "").strip()
        return bool(raw) and Path(raw).is_file()

    def _model_exists(self) -> bool:
        raw = str(getattr(self.settings, "llamacpp_model_path", "") or "").strip()
        return bool(raw) and Path(raw).is_file()

    def _slot_save_dir(self) -> Path:
        raw = str(getattr(self.settings, "llamacpp_slot_save_dir", "") or "").strip()
        if raw:
            return Path(raw)
        return self.settings.resolve_vault_dir() / "cache" / "llama_slots"

    def _host_and_port(self) -> tuple[str, str]:
        from urllib.parse import urlparse

        parsed = urlparse(self.base_url)
        host = parsed.hostname or "127.0.0.1"
        if host not in {"127.0.0.1", "localhost"}:
            host = "127.0.0.1"
        port = str(parsed.port or 8081)
        return host, port

    def build_launch_args(self) -> List[str]:
        """Build 4 GB RTX 3050 (sm_86)-tuned `llama-server` command-line arguments."""
        host, port = self._host_and_port()
        slot_dir = self._slot_save_dir()
        args = [
            str(self.binary_path),
            "-m",
            str(self.model_path),
            "--host",
            host,
            "--port",
            port,
            "-ngl",
            str(int(getattr(self.settings, "llamacpp_gpu_layers", 99))),
            "-c",
            str(int(getattr(self.settings, "llamacpp_num_ctx", 2048))),
            "-np",
            "1",
            "-fa",
            "on" if bool(getattr(self.settings, "llamacpp_flash_attn", True)) else "off",
            "-b",
            str(int(getattr(self.settings, "llamacpp_batch_size", 512))),
            "-ub",
            str(int(getattr(self.settings, "llamacpp_ubatch_size", 256))),
            "--cache-type-k",
            str(getattr(self.settings, "llamacpp_cache_k", "q4_0")),
            "--cache-type-v",
            str(getattr(self.settings, "llamacpp_cache_v", "q8_0")),
            "--cache-ram",
            "256",
            "--slot-save-path",
            str(slot_dir),
            "--jinja",
        ]
        return args

    def is_online(self, timeout: float = 0.6, use_cache: bool = False) -> bool:
        now = time.monotonic()
        if use_cache and self._alive_checked_at > 0 and (now - self._alive_checked_at) < 10.0:
            return True
        try:
            r = self._http.get(f"{self.base_url}/health", timeout=timeout)
            ok = r.status_code == 200
            if ok:
                self._alive_checked_at = now
            return ok
        except Exception:
            self._alive_checked_at = 0.0
            return False

    def ensure_running(self, timeout_sec: float = 25.0) -> bool:
        """Start `llama-server` lazily on demand. Returns False cleanly if binary/model missing."""
        if self.is_online(timeout=0.6, use_cache=True):
            self.last_used_at = time.monotonic()
            return True
        if not self._binary_exists() or not self._model_exists():
            return False

        with self._lock:
            if self.is_online(timeout=0.6):
                self.last_used_at = time.monotonic()
                return True
            if self._proc is None or self._proc.poll() is not None:
                self._slot_save_dir().mkdir(parents=True, exist_ok=True)
                log_path = self.settings.resolve_vault_dir() / "logs" / "llama_server.log"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
                args = self.build_launch_args()
                logger.info("Lazy-starting llama-server (log: %s)...", log_path)
                log_fh = log_path.open("a", encoding="utf-8")
                try:
                    self._proc = subprocess.Popen(
                        args,
                        stdout=log_fh,
                        stderr=log_fh,
                        creationflags=creation,
                    )
                except Exception as exc:
                    logger.warning("Failed to spawn llama-server: %s", redact_secrets(str(exc)))
                    self._proc = None
                    return False
                finally:
                    log_fh.close()

            deadline = time.monotonic() + timeout_sec
            while time.monotonic() < deadline:
                if self.is_online(timeout=0.6):
                    self.last_used_at = time.monotonic()
                    return True
                rc = self._proc.poll()
                if rc is not None:
                    logger.warning("llama-server exited early with returncode=%s", rc)
                    self._proc = None
                    return False
                time.sleep(0.25)
        return self.is_online(timeout=0.6)

    def chat_completion(
        self,
        messages: List[Dict[str, Any]],
        *,
        tools: Optional[List[Dict[str, Any]]] = None,
        json_schema: Optional[Dict[str, Any]] = None,
        temperature: float = 0.0,
        max_tokens: int = 240,
        cache_prompt: bool = True,
        slot_id: int = 0,
        stream_stop_event: Optional[threading.Event] = None,
        timeout: float = 25.0,
    ) -> Optional[Dict[str, Any]]:
        """
        Call `llama-server` `/v1/chat/completions`.
        When `stream_stop_event` is supplied, streams SSE chunks and aborts mid-token
        as soon as the event is set (returning `{"role": "assistant", "content": ..., "aborted": True}`).
        """
        if not self.ensure_running(timeout_sec=20.0):
            return None

        payload: Dict[str, Any] = {
            "model": self.model_path.name or "local",
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "cache_prompt": bool(cache_prompt),
            "slot_id": int(slot_id),
            "stream": stream_stop_event is not None,
        }
        if tools:
            payload["tools"] = tools
            payload["tool_choice"] = "auto"
        if json_schema is not None:
            payload["response_format"] = schema_to_openai_response_format(json_schema)

        try:
            url = f"{self.base_url}/v1/chat/completions"
            if stream_stop_event is None:
                resp = self._http.post(url, json=payload, timeout=timeout)
                resp.raise_for_status()
                now = time.monotonic()
                self.last_used_at = now
                self._alive_checked_at = now
                choices = resp.json().get("choices") or []
                msg = choices[0].get("message") if choices else None
                return msg if isinstance(msg, dict) else None

            # Cooperative streaming SSE path (allows mid-token abort on stop/takeover)
            content_parts: List[str] = []
            tool_call_acc: Dict[int, Dict[str, Any]] = {}
            aborted = False
            with self._http.stream("POST", url, json=payload, timeout=timeout) as resp:
                resp.raise_for_status()
                for raw_line in resp.iter_lines():
                    if stream_stop_event.is_set():
                        aborted = True
                        break
                    line = (raw_line or "").strip()
                    if not line or not line.startswith("data:"):
                        continue
                    data_str = line[5:].strip()
                    if data_str == "[DONE]":
                        break
                    try:
                        chunk = json.loads(data_str)
                    except Exception:
                        continue
                    delta = ((chunk.get("choices") or [{}])[0]).get("delta") or {}
                    if delta.get("content"):
                        content_parts.append(str(delta["content"]))
                    for tc in delta.get("tool_calls") or []:
                        idx = int(tc.get("index") or 0)
                        entry = tool_call_acc.setdefault(
                            idx,
                            {"id": tc.get("id", ""), "type": "function", "function": {"name": "", "arguments": ""}},
                        )
                        if tc.get("id"):
                            entry["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            entry["function"]["name"] += str(fn["name"])
                        if fn.get("arguments"):
                            entry["function"]["arguments"] += str(fn["arguments"])
            now = time.monotonic()
            self.last_used_at = now
            self._alive_checked_at = now
            result: Dict[str, Any] = {
                "role": "assistant",
                "content": "".join(content_parts),
            }
            if tool_call_acc:
                result["tool_calls"] = [tool_call_acc[k] for k in sorted(tool_call_acc)]
            if aborted:
                result["aborted"] = True
            return result
        except Exception as exc:
            logger.warning("llama-server chat_completion failed: %s", redact_secrets(str(exc)))
            return None

    def stop(self, only_if_idle_sec: float = 0.0) -> bool:
        """Stop lazy-managed `llama-server` to reclaim 100% GPU VRAM when idle or shutting down."""
        with self._lock:
            proc = self._proc
            if proc is None or proc.poll() is not None:
                self._proc = None
                return False
            if only_if_idle_sec > 0 and self.last_used_at > 0:
                if (time.monotonic() - self.last_used_at) < only_if_idle_sec:
                    return False
            try:
                proc.terminate()
                proc.wait(timeout=3.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
            self._proc = None
            self._alive_checked_at = 0.0
            return True

    def runtime_status(self) -> Dict[str, Any]:
        """Lightweight status probe — NEVER launches `llama-server`."""
        online = self.is_online(timeout=0.4)
        idle_sec = round(max(0.0, time.monotonic() - self.last_used_at), 1) if self.last_used_at > 0 else 0.0
        return {
            "online": online,
            "binary_exists": self._binary_exists(),
            "model_exists": self._model_exists(),
            "managed_by_api": self._proc is not None and self._proc.poll() is None,
            "base_url": self.base_url,
            "idle_seconds": idle_sec,
            "idle_stop_sec": self.idle_stop_sec,
            "cache_k": str(getattr(self.settings, "llamacpp_cache_k", "q4_0")),
            "cache_v": str(getattr(self.settings, "llamacpp_cache_v", "q8_0")),
            "num_ctx": int(getattr(self.settings, "llamacpp_num_ctx", 2048)),
        }

    def close(self) -> None:
        try:
            self._http.close()
        except Exception:
            pass
        self.stop(only_if_idle_sec=0.0)
