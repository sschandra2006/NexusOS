from __future__ import annotations

from pathlib import Path
from unittest.mock import patch
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.graph.planner import is_multistep_browser_command, plan_task_graph
from app.main import app
from app.skillops import SkillOpsEngine
from app.voice.stt import clean_dictation_text


def test_youtube_and_play_boom_boom_preserved():
    raw = "Open YouTube and play Boom boom that dude listing song."
    cleaned = clean_dictation_text(raw)
    assert "Boom boom" in cleaned
    assert is_multistep_browser_command(cleaned) is True

    plan = plan_task_graph(cleaned, llm=None)
    assert plan["planner"] == "youtube_graph"
    assert plan["skill_id"] == "youtube_play"
    assert [s["node"] for s in plan["steps"]] == ["navigate", "click_video", "verify_video"]
    url_low = plan["steps"][0]["url"].lower()
    assert "boom+boom" in url_low


def test_skillops_lifecycle_and_evolution(tmp_path: Path):
    eng = SkillOpsEngine(tmp_path / "personal")
    skills = eng.list_skills()
    assert len(skills) >= 5
    assert (tmp_path / "personal" / "skills" / "youtube_play.SKILL.md").exists()

    hits = eng.retrieve("play a song on youtube", top_k=2)
    assert hits and hits[0]["skill_id"] == "youtube_play"

    # Evolve success & failure
    eng.record_outcome("youtube_play", "Open YouTube and play Boom boom song", ok=True)
    assert eng.retrieve("youtube", top_k=1)[0]["success_count"] >= 1

    eng.record_outcome("custom_flaky", "do flaky task", ok=False, failure_reason="selector timeout")
    eng.record_outcome("custom_flaky", "do flaky task", ok=False, failure_reason="selector timeout")
    eng.record_outcome("custom_flaky", "do flaky task", ok=False, failure_reason="selector timeout")
    m = eng.maintain()
    assert "custom_flaky" in m["retired_now"]


def test_settings_router_runs_step_graph_before_bare_open(tmp_path: Path):
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            ollama_model="qwen2.5:3b",
        )
    )

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        fake_run = {
            "ok": True,
            "status": "completed",
            "skill_id": "youtube_play",
            "planner": "youtube_graph",
            "steps": [{"id": "navigate_search", "node": "navigate", "label": "Open", "status": "passed"}],
            "final_url": "https://www.youtube.com/watch?v=test123",
            "message": "Playing Boom boom",
        }
        with patch.object(c.graph, "run_command", return_value=fake_run) as mock_run:
            r = client.post(
                "/api/settings/local-command",
                json={"command": "Open YouTube and play Boom boom that dude listing song."},
            )
            assert r.status_code == 200
            body = r.json()
            assert body["provider"] == "step_graph_playwright"
            assert body["reply"] == "Playing Boom boom"
            mock_run.assert_called_once()

        # Verify SkillOps evolved youtube_play success_count -> 1
        all_skills = client.get("/api/skills").json()
        yt = next(s for s in all_skills if s["skill_id"] == "youtube_play")
        assert yt["success_count"] == 1
        assert len(client.get("/api/skills/top?limit=3").json()) == 3
    finally:
        app.dependency_overrides.clear()
