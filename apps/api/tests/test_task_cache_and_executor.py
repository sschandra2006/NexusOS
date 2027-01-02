from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.vault import VaultManager
from app.deps import AppContainer, get_container, get_session
from app.graph.executor import StepGraphExecutor
from app.main import app
from app.memory.task_cache import TaskCache


def test_task_cache_exact_fuzzy_invalidate_and_safety(tmp_path: Path):
    vault_dir = tmp_path / "personal"
    cache = TaskCache(vault_dir)

    # Record a valid task
    saved = cache.record_success(
        command="Open YouTube and play lo-fi beats",
        provider="step_graph_playwright",
        reply="Playing lo-fi beats on YouTube.",
        skill_id="youtube_play",
        final_url="https://www.youtube.com/watch?v=abc123",
        steps_summary=["navigate: Open YouTube search", "click_video: Play first result"],
    )
    assert saved is not None
    assert saved["status"] == "valid"
    assert saved["success_count"] == 1
    assert saved["hit_count"] == 0

    # Reload from disk and verify exact normalized lookup bumps hit_count
    reloaded = TaskCache(vault_dir)
    hit = reloaded.lookup_exact("  open youtube and play lo-fi beats!  ")
    assert hit is not None
    assert hit["hit_count"] == 1
    assert hit["skill_id"] == "youtube_play"

    # Fuzzy reference lookup finds the similar task
    similar = reloaded.lookup_similar("play lo-fi beats youtube", top_k=2)
    assert len(similar) >= 1
    assert similar[0]["key"] == saved["key"]

    # Never caches blocked, offline, errors, short text, or secret-bearing prompts
    assert reloaded.record_success("delete everything", provider="policy_gate", reply="Blocked") is None
    assert reloaded.record_success("hello world", provider="offline", reply="Offline") is None
    assert reloaded.record_success("help me", provider="gemini_error", reply="Err") is None
    assert reloaded.record_success("hi", provider="local_action", reply="Hi") is None
    assert reloaded.record_success("my password is 123", provider="ollama", reply="No") is None
    assert reloaded.record_success("save github token", provider="ollama", reply="No") is None
    assert reloaded.record_success("paste api key here", provider="ollama", reply="No") is None
    assert len(reloaded.list_entries()) == 1

    # Invalidate marks entry stale and hides it from exact & similar lookups
    assert reloaded.invalidate("open youtube and play lo-fi beats", reason="selector failed") is True
    assert reloaded.lookup_exact("open youtube and play lo-fi beats") is None
    assert reloaded.lookup_similar("play lo-fi beats youtube") == []
    entries = reloaded.list_entries()
    assert entries[0]["status"] == "stale"
    assert entries[0]["stale_reason"] == "selector failed"

    # Delete and clear
    assert reloaded.delete(saved["key"]) is True
    assert reloaded.delete("nonexistent") is False
    reloaded.record_success("Open Notepad", provider="local_action", reply="Opened Notepad.")
    assert reloaded.clear() == {"cleared": 1}
    assert reloaded.list_entries() == []


def test_memory_cache_api_routes(tmp_path: Path):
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
        entry = c.task_cache.record_success(
            command="Open Calculator",
            provider="local_action",
            reply="Opened Calculator.",
        )
        assert entry is not None

        r_list = client.get("/api/memory/cache")
        assert r_list.status_code == 200
        rows = r_list.json()
        assert len(rows) == 1
        assert rows[0]["key"] == entry["key"]

        r_404 = client.delete("/api/memory/cache/does-not-exist")
        assert r_404.status_code == 404

        r_del = client.delete(f"/api/memory/cache/{entry['key']}")
        assert r_del.status_code == 200
        assert r_del.json() == {"deleted": True, "key": entry["key"]}

        c.task_cache.record_success("Open Paint", provider="local_action", reply="Opened Paint.")
        r_clear = client.delete("/api/memory/cache")
        assert r_clear.status_code == 200
        assert r_clear.json() == {"cleared": 1}
        assert client.get("/api/memory/cache").json() == []
    finally:
        app.dependency_overrides.clear()


def test_executor_returns_immediately_on_done_without_waiting_for_child_exit(tmp_path: Path):
    vault = VaultManager(tmp_path / "personal")
    executor = StepGraphExecutor(vault)

    done_payload = {
        "kind": "done",
        "status": "completed",
        "url": "https://www.youtube.com/watch?v=done123",
        "title": "Done Video",
        "message": "Video started.",
    }
    step_payload = {"kind": "step", "idx": 0, "status": "passed", "detail": "navigated"}
    # Child emits step + done and then sleeps forever (simulating live open Chrome window)
    dummy_worker = (
        f"import json, time\n"
        f"print('NEXUS_STEP:' + json.dumps({step_payload!r}), flush=True)\n"
        f"print('NEXUS_STEP:' + json.dumps({done_payload!r}), flush=True)\n"
        f"time.sleep(60)\n"
    )

    spawned: list[subprocess.Popen] = []
    real_popen = subprocess.Popen

    def _capture_popen(*args, **kwargs):
        p = real_popen(*args, **kwargs)
        spawned.append(p)
        return p

    try:
        with patch("app.graph.executor._build_playwright_worker_script", return_value=dummy_worker), patch(
            "app.graph.executor.subprocess.Popen", side_effect=_capture_popen
        ):
            t0 = time.perf_counter()
            res = executor.run_command("Open YouTube and play test song", dry_run=False)
            elapsed = time.perf_counter() - t0

        assert elapsed < 3.0, f"Executor hung waiting on child process EOF ({elapsed:.2f}s)"
        assert res["ok"] is True
        assert res["status"] == "completed"
        assert res["final_url"] == "https://www.youtube.com/watch?v=done123"
        assert res["steps"][0]["status"] == "passed"
        assert executor.status()["active_run"] is None
    finally:
        for p in spawned:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    p.kill()
