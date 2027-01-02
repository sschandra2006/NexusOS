from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.main import app


def _make_container(tmp_path: Path) -> AppContainer:
    return AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            nexus_remote_token="",
            gemini_api_key="",
            ollama_model="qwen2.5:3b",
            ollama_vision_model="moondream",
        )
    )


def test_settings_models_and_gemini_key_never_leaked(tmp_path: Path):
    c = _make_container(tmp_path)

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        m = client.get("/api/settings/models")
        assert m.status_code == 200
        body = m.json()
        assert body["local"]["active_text_model"] == "qwen2.5:3b"
        assert body["local"]["active_vision_model"] == "moondream"
        assert body["gemini_configured"] is False

        saved = client.post("/api/settings/gemini-key", json={"api_key": "AIzaSyFAKEKEY_TEST_1234567890"})
        assert saved.status_code == 200
        assert "FAKEKEY" not in saved.text
        assert client.get("/api/settings/models").json()["gemini_configured"] is True

        # Delete restores local mode
        assert client.delete("/api/settings/gemini-key").status_code == 200
        assert client.get("/api/settings/models").json()["gemini_configured"] is False

        # Local voice command endpoint responds cleanly even when offline
        cmd = client.post("/api/settings/local-command", json={"command": "hello nexus"})
        assert cmd.status_code == 200 and "reply" in cmd.json()
    finally:
        app.dependency_overrides.clear()


def test_local_action_parser_opens_youtube_and_blocks_unsafe():
    from app.live.local_actions import execute_safe_local_action, parse_safe_local_action

    yt = parse_safe_local_action("open youtube in chrome")
    assert yt is not None and yt["kind"] == "open_url"
    assert yt["url"] == "https://www.youtube.com"
    assert yt["prefer_chrome"] is True
    dry = execute_safe_local_action(yt, dry_run=True)
    assert dry["dry_run"] is True

    yt_search = parse_safe_local_action("play lofi beats on youtube")
    assert yt_search is not None and "search_query=lofi+beats" in yt_search["url"]

    app_cmd = parse_safe_local_action("open notepad")
    assert app_cmd is not None and app_cmd["kind"] == "open_app" and app_cmd["app"] == "notepad"

    blocked = parse_safe_local_action("open powershell and delete account")
    assert blocked is not None and blocked["kind"] == "blocked"
    assert execute_safe_local_action(blocked)["blocked"] is True
