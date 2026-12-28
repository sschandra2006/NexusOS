from __future__ import annotations

from pathlib import Path

from app.agent.tools import build_ollama_tools
from app.desktop.app_agent import execute_in_app_command, parse_in_app_command
from app.llm.provider import strip_reasoning_leak
from app.memory.task_cache import TaskCache


def test_leak_filter_and_task_cache_reject_no_think_poisoning(tmp_path: Path):
    leaked = 'In the "no_think" mode, I\'ll just say "Hello, Owner."'
    assert strip_reasoning_leak(leaked) == ""
    assert strip_reasoning_leak("The active window is the New Tab page. We need to click.") == ""

    tc = TaskCache(tmp_path)
    assert tc.record_success("For the project NEXUS and give a prompt hello", provider="ollama", reply=leaked) is None
    assert tc.record_success("And they in LinkedIn", provider="ollama", reply="The active window is the New Tab page.") is None


def test_reversed_project_prompt_and_existing_chrome_search():
    p1 = parse_in_app_command("For the project NEXUS and give a prompt hello")
    assert p1 is not None and p1["kind"] == "agy_task"
    assert p1["project"] == "NEXUS" and p1["prompt"] == "hello"

    p2 = parse_in_app_command("Use the existing Chrome and search word Sanji")
    assert p2 is not None and p2["kind"] == "existing_chrome_search" and p2["query"] == "Sanji"

    p3 = parse_in_app_command("Use this Chrome I have already opened the app for you use it and search Sunday")
    assert p3 is not None and p3["kind"] == "existing_chrome_search" and p3["query"] == "Sunday"
    assert execute_in_app_command(p3, dry_run=True)["ok"] is True


def test_browser_extract_and_snapshot_hide_max_chars_param():
    tools = {t["function"]["name"]: t["function"]["parameters"] for t in build_ollama_tools(["browser_snapshot", "browser_extract_text"])}
    assert "max_chars" not in (tools["browser_snapshot"].get("properties") or {})
    assert "max_chars" not in (tools["browser_extract_text"].get("properties") or {})
