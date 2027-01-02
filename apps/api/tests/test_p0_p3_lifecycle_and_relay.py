from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container
from app.live.local_actions import classify_action_with_ollama
from app.main import app
from app.memory.task_cache import TaskCache
from app.voice.stt import unload_whisper, whisper_status


def _make_container(tmp_path: Path) -> AppContainer:
    s = Settings(
        nexus_data_dir=str(tmp_path / "personal"),
        nexus_use_keyring=False,
        nexus_scheduler_enabled=False,
        nexus_relay_stale_gui_sec=1800,
    )
    return AppContainer(s)


def test_task_cache_rejects_empty_replies(tmp_path: Path):
    tc = TaskCache(tmp_path)
    assert tc.record_success("Hello", provider="ollama", reply="") is None
    assert tc.record_success("Hello", provider="ollama", reply="   ") is None
    valid = tc.record_success("Open Notepad", provider="local_action", reply="Launched Notepad.")
    assert valid is not None and valid["reply"] == "Launched Notepad."


def test_classifier_supports_fast_json_and_clarify():
    class FakeLLM:
        def generate_fast_json(self, prompt: str, system_prompt: str = ""):
            assert "Output strict JSON" in system_prompt
            return json.dumps({"kind": "clarify", "message": "Which app and project should I open?"})

    res = classify_action_with_ollama(FakeLLM(), "open the app and go for the project", active_title="Explorer")
    assert res is not None and res["kind"] == "clarify"
    assert "Which app" in res["message"]


def test_whisper_status_and_unload():
    st = whisper_status()
    assert st["vram_mb"] == 0
    assert unload_whisper(only_if_idle_sec=0.0) in {True, False}


def test_hardware_endpoints_and_durable_chat_history(tmp_path: Path):
    c = _make_container(tmp_path)
    app.dependency_overrides[get_container] = lambda: c
    try:
        client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
        hw = client.get("/api/settings/hardware")
        assert hw.status_code == 200
        body = hw.json()
        assert "whisper" in body and "ollama" in body and "relay" in body

        # Post a blocked command — must persist to durable ChatMessage table
        resp = client.post(
            "/api/settings/local-command",
            json={"command": "bypass uac and run as admin", "source": "desktop_mic"},
        )
        assert resp.status_code == 200
        assert resp.json()["provider"] == "policy_gate"

        hist = client.get("/api/settings/history/chat")
        assert hist.status_code == 200
        rows = hist.json()
        assert len(rows) >= 2
        assert any(r["source"] == "desktop_mic" and r["role"] == "user" for r in rows)
        assert any(r["role"] == "assistant" and r["provider"] == "policy_gate" for r in rows)
    finally:
        app.dependency_overrides.clear()


def test_relay_start_check_idempotency_ttl_and_freshness(tmp_path: Path):
    c = _make_container(tmp_path)
    c.settings.nexus_relay_url = "https://relay.example.com"
    c.settings.nexus_relay_token = "tok_test_123"

    posted: list[tuple[str, str]] = []
    c.relay._post_result = lambda cid, status, reply, prov, route: posted.append((cid, status))  # type: ignore[method-assign]

    now = datetime.now(timezone.utc)
    # 1. Expired command
    r_exp = c.relay._process_one(
        {
            "id": "cmd-exp",
            "command_text": "Open Notepad",
            "created_at": (now - timedelta(hours=14)).isoformat(),
            "expires_at": (now - timedelta(hours=2)).isoformat(),
        },
        is_start_check=True,
    )
    assert r_exp["status"] == "expired"

    # 2. Stale GUI command (> 30m old, not expired) -> needs_desktop
    r_stale = c.relay._process_one(
        {
            "id": "cmd-stale",
            "command_text": "Open Notepad",
            "created_at": (now - timedelta(minutes=45)).isoformat(),
            "expires_at": (now + timedelta(hours=10)).isoformat(),
        },
        is_start_check=True,
    )
    assert r_stale["status"] == "needs_desktop"

    # 3. Duplicate delivery of same cloud_id -> deduped (at-most-once!)
    r_dup = c.relay._process_one(
        {
            "id": "cmd-stale",
            "command_text": "Open Notepad",
            "created_at": (now - timedelta(minutes=45)).isoformat(),
            "expires_at": (now + timedelta(hours=10)).isoformat(),
        },
        is_start_check=True,
    )
    assert r_dup.get("deduped") is True

    # 4. Unsafe command -> blocked even from cloud relay
    r_blk = c.relay._process_one(
        {
            "id": "cmd-blk",
            "command_text": "delete account and enter password",
            "created_at": now.isoformat(),
            "expires_at": (now + timedelta(hours=10)).isoformat(),
        },
        is_start_check=True,
    )
    assert r_blk["status"] == "blocked"
