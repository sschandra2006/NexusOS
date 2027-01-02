from __future__ import annotations

import json
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.llm import groq_client
from app.llm.provider import LLMProvider
from app.main import app
from app.voice import stt


@pytest.fixture(autouse=True)
def _clean_groq_cooldown():
    groq_client.reset_groq_state()
    yield
    groq_client.reset_groq_state()


def test_infer_audio_mime_handles_all_nexus_formats():
    assert groq_client.infer_audio_mime("mic.wav") == "audio/wav"
    assert groq_client.infer_audio_mime("mic.webm") == "audio/webm"
    assert groq_client.infer_audio_mime("clip.m4a") == "audio/mp4"
    assert groq_client.infer_audio_mime("clip.mp3") == "audio/mpeg"
    assert groq_client.infer_audio_mime("clip.ogg") == "audio/ogg"
    assert groq_client.infer_audio_mime("blob.unknown") == "application/octet-stream"


def test_groq_429_triggers_cooldown_and_skips_second_network_call():
    calls = {"n": 0}

    def _handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429, headers={"retry-after": "30"}, json={"error": {"message": "rate limit"}})

    with httpx.Client(transport=httpx.MockTransport(_handler)) as http:
        r1 = groq_client.chat_with_groq(
            [{"role": "user", "content": "hi"}], api_key="gsk_fake", client=http
        )
        assert r1 is None
        assert groq_client.is_groq_in_cooldown() is True
        r2 = groq_client.chat_with_groq(
            [{"role": "user", "content": "hi again"}], api_key="gsk_fake", client=http
        )
        assert r2 is None
        assert calls["n"] == 1  # Short-circuited locally!

    groq_client.reset_groq_state()
    assert groq_client.is_groq_in_cooldown() is False


def test_groq_json_schema_400_retries_with_json_object():
    seen_formats = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_formats.append(body.get("response_format"))
        if len(seen_formats) == 1:
            return httpx.Response(400, json={"error": {"message": "json_schema unsupported"}})
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": '{"kind":"none"}'}}]})

    rf = {"type": "json_schema", "json_schema": {"name": "cls", "strict": True, "schema": {"type": "object"}}}
    with httpx.Client(transport=httpx.MockTransport(_handler)) as http:
        msg = groq_client.chat_with_groq(
            [{"role": "user", "content": "hi"}],
            api_key="gsk_fake",
            response_format=rf,
            client=http,
        )
    assert msg is not None and msg["content"] == '{"kind":"none"}'
    assert seen_formats[0]["type"] == "json_schema"
    assert seen_formats[1] == {"type": "json_object"}
    assert groq_client.is_groq_in_cooldown() is False


def test_groq_transcribe_uploads_real_mime_and_redacts_error_key(caplog):
    seen_content = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        seen_content["raw"] = request.content.decode("utf-8", errors="replace")
        return httpx.Response(401, text="Invalid key gsk_super_secret_1234567890")

    with httpx.Client(transport=httpx.MockTransport(_handler)) as http:
        res = groq_client.transcribe_with_groq(
            b"WEBMFAKE", api_key="gsk_super_secret_1234567890", filename="mic.webm", client=http
        )
    assert res is None
    assert "audio/webm" in seen_content["raw"]
    assert "gsk_super_secret_1234567890" not in caplog.text


def test_groq_verbose_json_confidence_handles_segments_and_nulls():
    c1, n1 = stt._confidence_from_groq_verbose_json(
        {"segments": [{"avg_logprob": -0.2, "no_speech_prob": 0.1}, {"avg_logprob": -0.4, "no_speech_prob": 0.2}]}
    )
    assert 0.7 <= c1 <= 0.8
    assert n1 == 0.15

    c2, n2 = stt._confidence_from_groq_verbose_json({"segments": [{"avg_logprob": None, "no_speech_prob": None}]})
    assert c2 == 0.85 and n2 == 0.0

    c3, n3 = stt._confidence_from_groq_verbose_json({})
    assert c3 == 0.85 and n3 == 0.0


def test_voice_transcribe_uses_settings_keyring_groq_key_when_env_empty(monkeypatch, tmp_path: Path):
    monkeypatch.delenv("GROQ_API_KEY", raising=False)
    monkeypatch.delenv("NEXUS_STRICT_GEMINI", raising=False)
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            groq_api_key="gsk_from_keyring",
            nexus_strict_gemini=False,
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
        )
    )

    def _override_session():
        yield from c.db_session()

    seen = {}

    def _fake_groq(audio_bytes, api_key, model="whisper-large-v3-turbo", filename="mic.wav", **kw):
        seen["api_key"] = api_key
        seen["filename"] = filename
        return {"text": "open chrome", "raw": {"segments": [{"avg_logprob": -0.1, "no_speech_prob": 0.02}]}}

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        with patch("app.llm.groq_client.transcribe_with_groq", side_effect=_fake_groq):
            r = client.post(
                "/api/voice/transcribe",
                files={"file": ("mic.webm", b"FAKEAUDIO", "audio/webm")},
            )
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True
        assert body["decoder"] == "groq_api"
        assert body["confidence"] != 0.95  # Real computed segment confidence!
        assert seen["api_key"] == "gsk_from_keyring"
        assert seen["filename"] == "mic.webm"
    finally:
        app.dependency_overrides.clear()


def test_generate_fast_json_tries_primary_then_fallback_then_llamacpp(tmp_path: Path):
    fake_bin = tmp_path / "llama-server.exe"
    fake_mod = tmp_path / "model.gguf"
    fake_bin.write_bytes(b"MZ")
    fake_mod.write_bytes(b"GGUF")

    prov = LLMProvider(
        Settings(
            nexus_llm_provider="auto",
            gemini_api_key="",
            groq_api_key="gsk_fake",
            groq_llm_model="qwen/qwen3.8-27b",
            groq_fallback_llm_model="openai/gpt-oss-20b",
            llamacpp_bin=str(fake_bin),
            llamacpp_model_path=str(fake_mod),
            nexus_strict_gemini=False,
            nexus_use_keyring=False,
        )
    )
    tried_models = []

    def _fail_groq(messages, api_key, model, **kw):
        tried_models.append((model, kw.get("response_format")))
        return None

    schema = {"type": "object", "properties": {"kind": {"const": "none"}}, "required": ["kind"]}
    with patch("app.llm.groq_client.chat_with_groq", side_effect=_fail_groq), patch.object(
        prov.llamacpp,
        "chat_completion",
        return_value={"role": "assistant", "content": '{"kind":"none"}'},
    ) as mock_llama:
        out = prov.generate_fast_json("test", json_schema=schema)
    assert out == '{"kind":"none"}'
    assert [m for m, _ in tried_models] == ["qwen/qwen3.8-27b", "openai/gpt-oss-20b"]
    assert tried_models[0][1]["type"] == "json_schema"
    mock_llama.assert_called_once()


def test_chat_with_tools_groq_respects_stop_event_and_strips_reasoning():
    prov = LLMProvider(
        Settings(
            nexus_llm_provider="auto",
            gemini_api_key="",
            groq_api_key="gsk_fake",
            nexus_strict_gemini=False,
            nexus_use_keyring=False,
        )
    )
    ev = threading.Event()
    ev.set()
    with patch("app.llm.groq_client.chat_with_groq") as mock_groq:
        assert prov.chat_with_tools([{"role": "user", "content": "hi"}], [], stop_event=ev) is None
        mock_groq.assert_not_called()

    ev2 = threading.Event()
    with patch(
        "app.llm.groq_client.chat_with_groq",
        return_value={"role": "assistant", "content": "<think>secret</think>Final answer"},
    ):
        msg = prov.chat_with_tools([{"role": "user", "content": "hi"}], [], stop_event=ev2)
    assert msg is not None and msg["content"] == "Final answer"


def test_orchestrator_enables_agent_loop_for_llamacpp(tmp_path: Path):
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_llm_provider="llamacpp",
            nexus_agent_loop_enabled=True,
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
        )
    )
    assert c.llm.active_provider() == "llamacpp"
    with patch.object(
        c.agent_loop,
        "run",
        return_value={"ok": True, "status": "completed", "provider": "agent_loop_llamacpp", "reply": "Done.", "steps": [{"label": "ok"}]},
    ) as mock_run:
        res = c.orchestrator.handle("open chrome and read the latest article")
    assert mock_run.called
    assert res["status"] == "completed"
