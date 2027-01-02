from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.main import app


def test_orchestrator_parity_across_desktop_mobile_and_relay(tmp_path: Path):
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            nexus_agent_loop_enabled=False,
            ollama_model="qwen2.5:3b",
        )
    )

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        # Both desktop & mobile share the exact same control_stop fast path
        r_desk = client.post("/api/settings/local-command", json={"command": "stop"})
        r_mob = client.post("/api/mobile/command", json={"command": "cancel that"})
        assert r_desk.status_code == 200 and r_desk.json()["provider"] == "control_stop"
        assert r_mob.status_code == 200 and r_mob.json()["provider"] == "control_stop"

        # Relay also delegates to CommandOrchestrator
        with patch.object(c.relay, "_post_result"):
            rr = c.relay._process_one(
                {"id": "c-stop-1", "command_text": "abort", "device_id": "phone"},
                is_start_check=False,
            )
        assert rr["provider"] == "control_stop"
        assert rr["status"] == "completed"

        # Failed/clarified commands never pollute TaskCache
        with patch.object(c.llm, "generate_fast_json", return_value=None):
            r_miss = client.post("/api/settings/local-command", json={"command": "open mysteryappxyz"})
        assert r_miss.status_code == 200 and r_miss.json()["provider"] == "ollama_clarify"
        assert c.task_cache.list_entries() == []
    finally:
        app.dependency_overrides.clear()
