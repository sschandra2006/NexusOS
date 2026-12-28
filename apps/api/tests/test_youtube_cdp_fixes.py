from __future__ import annotations

from pathlib import Path

from app.agent.browser_engine import _validate_http_url
from app.desktop.app_agent import parse_in_app_command
from app.graph.executor import _build_playwright_worker_script
from app.graph.planner import plan_youtube_graph
from app.memory.task_cache import TaskCache


def test_play_youtube_on_page_matches_boom_boom_and_meta_type_guarded():
    p1 = parse_in_app_command("Play this boom boom video", active_title="YouTube - Google Chrome")
    assert p1 is not None and p1["kind"] == "play_youtube_on_page" and p1["query"].lower() == "boom boom"

    p2 = parse_in_app_command("Play that boom boom video", active_title="YouTube")
    assert p2 is not None and p2["kind"] == "play_youtube_on_page" and p2["query"].lower() == "boom boom"

    # Must NOT literally type meta-phrase into the browser address bar
    assert parse_in_app_command("Type a video in the website", active_title="YouTube - Google Chrome") is None


def test_youtube_planner_handles_existing_open_youtube_phrase():
    plan = plan_youtube_graph("Use the existing open YouTube website and play airplane")
    assert plan is not None
    assert plan["site"] == "youtube"
    assert "search_query=airplane" in plan["steps"][0]["url"]
    assert plan["query"].lower() == "airplane"


def test_worker_script_uses_cdp_and_strict_watch_verify():
    script = _build_playwright_worker_script(
        [{"id": "v", "node": "verify_video", "label": "Verify video"}],
        cdp_port=9222,
    )
    assert "connect_over_cdp" in script
    assert "--remote-debugging-port=" in script
    assert "chromium_sandbox=True" in script
    assert "if not has_watch:" in script


def test_truncated_google_url_and_bogus_cache_entries_rejected(tmp_path: Path):
    try:
        _validate_http_url("https://www.google.com/s")
        assert False, "Expected ValueError for truncated Google URL"
    except ValueError as exc:
        assert "truncated" in str(exc).lower()

    assert _validate_http_url("https://www.google.com/search?q=airplane") == "https://www.google.com/search?q=airplane"

    tc = TaskCache(tmp_path)
    assert tc.record_success("Open top site", provider="agent_loop_ollama", reply="Opened.", steps_summary=["browser_open(url=https://www.google.com/s)"]) is None
    assert tc.record_success("Play airplane", provider="step_graph_playwright", reply="Playing/opened: YouTube", steps_summary=["Verify video playback"]) is None
