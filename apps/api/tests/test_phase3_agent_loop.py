from __future__ import annotations

import threading
from pathlib import Path

from app.agent.loop import AgentLoop
from app.agent.tools import build_ollama_tools, dispatch_tool


class _FakeBrowser:
    def __init__(self):
        self.calls = []
        self.stopped = False

    def stop(self):
        self.stopped = True

    def reset_stop(self):
        self.stopped = False

    def open_url(self, url, new_tab=False):
        self.calls.append(("open_url", url))
        return {"ok": True, "url": url, "title": "Results"}

    def snapshot(self, max_chars=4500):
        return {"ok": True, "url": "https://github.com", "title": "GitHub", "snapshot": '- [e1] searchbox "Search"'}

    def act(self, action, **kwargs):
        self.calls.append(("act", action, kwargs))
        return {"ok": True, "url": "https://github.com/search", "title": "Search"}

    def extract_text(self, max_chars=4000):
        return {"ok": True, "url": "https://example.com", "title": "Example", "text": "Hello summary text."}


class _FakeDesktop:
    def __init__(self):
        self.calls = []

    def app_launch(self, name):
        self.calls.append(("app_launch", name))
        return {"ok": True, "message": f"Launched {name}."}

    def ui_act(self, action, **kwargs):
        self.calls.append(("ui_act", action, kwargs))
        return {"ok": True, "message": f"Executed {action}."}

    def get_datetime(self):
        return {"ok": True, "message": "It is 6:30 PM."}


class _SequenceLLM:
    def __init__(self, responses):
        self._responses = list(responses)
        self._i = 0

    def chat_with_tools(self, messages, tools, timeout=20.0):
        if self._i >= len(self._responses):
            return {"role": "assistant", "content": "Done."}
        r = self._responses[self._i]
        self._i += 1
        return r


def test_tool_schema_export_and_dispatch_validation():
    tools = build_ollama_tools()
    names = {t["function"]["name"] for t in tools}
    assert {"browser_open", "browser_snapshot", "browser_act", "ui_snapshot", "ui_act", "system_media", "get_datetime", "done"}.issubset(names)

    bad = dispatch_tool("browser_open", {}, browser_engine=_FakeBrowser(), desktop_engine=_FakeDesktop())
    assert bad["ok"] is False and "Invalid arguments" in bad["error"]

    blocked = dispatch_tool(
        "ui_act",
        {"action": "type_text", "text": "enter password 12345"},
        browser_engine=_FakeBrowser(),
        desktop_engine=_FakeDesktop(),
    )
    assert blocked["ok"] is False and blocked.get("status") == "awaiting_user_approval"


def test_agent_loop_multistep_notepad_write_and_save():
    llm = _SequenceLLM([
        {"role": "assistant", "tool_calls": [{"function": {"name": "app_launch", "arguments": {"name": "notepad"}}}]},
        {"role": "assistant", "tool_calls": [{"function": {"name": "ui_act", "arguments": {"action": "type_text", "text": "milk and eggs"}}}]},
        {"role": "assistant", "tool_calls": [{"function": {"name": "ui_act", "arguments": {"action": "hotkey", "keys": ["ctrl", "s"]}}}]},
        {"role": "assistant", "tool_calls": [{"function": {"name": "done", "arguments": {"summary": "Wrote shopping list and opened Save dialog."}}}]},
    ])
    desk = _FakeDesktop()
    loop = AgentLoop(llm, _FakeBrowser(), desk)
    res = loop.run("open notepad, write my shopping list, and save it")
    assert res["ok"] is True and res["status"] == "completed"
    assert [c[0] for c in desk.calls] == ["app_launch", "ui_act", "ui_act"]
    assert res["steps"][-1]["node"] == "done"


def test_agent_loop_guards_duplicate_failures_and_stop_event():
    # Duplicate failing tool call aborts immediately instead of looping forever
    class _AlwaysFailBrowser(_FakeBrowser):
        def open_url(self, url, new_tab=False):
            return {"ok": False, "error": "network down"}

    llm = _SequenceLLM([
        {"role": "assistant", "tool_calls": [{"function": {"name": "browser_open", "arguments": {"url": "https://example.com"}}}]},
        {"role": "assistant", "tool_calls": [{"function": {"name": "browser_open", "arguments": {"url": "https://example.com"}}}]},
        {"role": "assistant", "tool_calls": [{"function": {"name": "done", "arguments": {"summary": "never reached"}}}]},
    ])
    res = AgentLoop(llm, _AlwaysFailBrowser(), _FakeDesktop()).run("open example.com")
    assert res["ok"] is False and "repeating failing step" in res["reply"].lower()

    # Stop event halts before first LLM call
    ev = threading.Event()
    ev.set()
    res_stop = AgentLoop(_SequenceLLM([]), _FakeBrowser(), _FakeDesktop()).run("open chrome", stop_event=ev)
    assert res_stop["status"] == "stopped"
