from __future__ import annotations

import io
import threading
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.graph.planner import plan_task_graph
from app.live.local_actions import parse_safe_local_action
from app.main import app
from app.models.db import ChatMessage


def _container(tmp_path: Path) -> AppContainer:
    return AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            nexus_agent_loop_enabled=False,
            ollama_model="qwen2.5:3b",
        )
    )


def test_sqlite_wal_and_concurrent_writes(tmp_path: Path):
    c = _container(tmp_path)
    with c.engine.connect() as conn:
        mode = conn.execute(text("PRAGMA journal_mode;")).scalar()
    assert str(mode).lower() == "wal"

    errors = []

    def _writer(idx: int):
        try:
            with Session(c.engine) as s:
                s.add(ChatMessage(session_id="t", source="test", role="user", content=f"msg {idx}"))
                s.commit()
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=_writer, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)
    assert errors == []


def test_instant_stop_and_safety_precision(tmp_path: Path):
    c = _container(tmp_path)
    for phrase in ("stop", "cancel that", "never mind"):
        t0 = time.perf_counter()
        with patch.object(c.llm, "generate") as mock_gen, patch.object(c.graph, "stop") as mock_gs:
            res = c.orchestrator.handle(phrase, source="desktop_mic")
        assert (time.perf_counter() - t0) < 0.2
        assert res["provider"] == "control_stop"
        assert res["route"] == "control_stop"
        mock_gs.assert_called_once()
        mock_gen.assert_not_called()

    # Dangerous credential actions stay blocked
    for bad in ("run powershell and delete account with password", "delete account and enter password", "bypass uac and run as admin"):
        r = c.orchestrator.handle(bad, source="desktop_ui")
        assert r["provider"] == "policy_gate" and r["status"] == "blocked"

    # Harmless password questions/searches are NOT false-blocked
    d1 = c.decision.system1.decide("how do I reset my password")
    assert d1.risk_tier != "critical" and d1.route != "unsafe_block"
    d2 = c.decision.system1.decide("search best password manager on google")
    assert d2.risk_tier != "critical" and d2.route != "unsafe_block"


def test_search_bridge_fixes_blackmythwukong_and_edge():
    a1 = parse_safe_local_action("open chrome and search blackmythwukong")
    assert a1 is not None and a1["url"] == "https://www.google.com/search?q=blackmythwukong"
    assert a1["prefer_chrome"] is True

    a2 = parse_safe_local_action("open edge and search weather today")
    assert a2 is not None and a2["url"] == "https://www.google.com/search?q=weather+today"
    assert a2["prefer_chrome"] is False

    a3 = parse_safe_local_action("search blackmythwukong in chrome")
    assert a3 is not None and a3["url"] == "https://www.google.com/search?q=blackmythwukong"

    a4 = parse_safe_local_action("look up react docs")
    assert a4 is not None and a4["url"] == "https://www.google.com/search?q=react+docs"

    # Planner also builds clean web_search_graph and never calls YouTube LLM planner for non-YouTube
    p1 = plan_task_graph("open chrome and search blackmythwukong", llm=None)
    assert p1["planner"] == "web_search_graph"
    assert [s["node"] for s in p1["steps"]] == ["navigate", "verify_url"]


def test_approval_edited_payload_revalidated_and_vault_upload_limits(tmp_path: Path):
    c = _container(tmp_path)
    with Session(c.engine) as s:
        item = c.approvals.enqueue(
            s,
            action_type="create_draft",
            target_platform="linkedin",
            summary="Safe draft",
            payload={"content": "Hello world"},
        )
        try:
            c.approvals.decide(s, item.id, "approve", edited_payload={"content": "enter my password here"})
            assert False, "Expected ValueError on sensitive edited_payload"
        except ValueError as exc:
            assert "safety policy" in str(exc).lower()

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        bad_ext = client.post(
            "/api/documents/upload",
            files={"file": ("evil.exe", io.BytesIO(b"MZ"), "application/octet-stream")},
            data={"doc_type": "note"},
        )
        assert bad_ext.status_code == 400
    finally:
        app.dependency_overrides.clear()
