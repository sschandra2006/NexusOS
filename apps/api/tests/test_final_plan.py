from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.agent.loop import AgentLoop
from app.agent.tools import build_ollama_tools, select_tools_for_command
from app.core.config import Settings
from app.desktop.app_agent import parse_in_app_command
from app.live.local_actions import parse_safe_local_action
from app.llm.provider import LLMProvider
from app.memory.global_task_seeds import match_global_task_seed, seed_global_playbooks
from app.memory.task_cache import TaskCache
from app.rag.vector_store import LocalVectorStore
from app.voice import stt


def test_phase1_media_youtube_tab_window_and_site_searches():
    # YouTube active-tab native shortcuts (works without CDP)
    yt_pause = parse_in_app_command("pause the video", active_title="Airplane - YouTube - Google Chrome")
    assert yt_pause is not None and yt_pause["kind"] == "hotkey" and yt_pause["keys"] == ["k"]

    yt_play = parse_in_app_command("Play the song that is existing in the following Chrome tab.", active_title="Music - YouTube")
    assert yt_play is not None and yt_play["kind"] == "hotkey" and yt_play["keys"] == ["k"]

    yt_fs = parse_in_app_command("fullscreen", active_title="YouTube")
    assert yt_fs is not None and yt_fs["keys"] == ["f"]

    # Non-YouTube media control falls back to system media keys
    gen_pause = parse_in_app_command("pause music", active_title="Spotify")
    assert gen_pause is not None and gen_pause["kind"] == "media" and gen_pause["action"] == "play_pause"

    vol_up = parse_in_app_command("volume up")
    assert vol_up is not None and vol_up["kind"] == "media" and vol_up["action"] == "volume_up"

    # Tab / find / window management
    assert parse_in_app_command("next tab")["keys"] == ["ctrl", "tab"]
    assert parse_in_app_command("reopen closed tab")["keys"] == ["ctrl", "shift", "t"]
    assert parse_in_app_command("find fastapi on page") == {"kind": "find_in_page", "text": "fastapi"}
    assert parse_in_app_command("minimize window")["action"] == "minimize"
    assert parse_in_app_command("switch to chrome")["action"] == "focus"

    # Expanded direct site searches
    gh = parse_safe_local_action("search github for fastapi")
    assert gh is not None and "github.com/search?q=fastapi" in gh["url"]
    rd = parse_safe_local_action("search python on reddit")
    assert rd is not None and "reddit.com/search/?q=python" in rd["url"]
    mp = parse_safe_local_action("search maps for coffee")
    assert mp is not None and "google.com/maps/search/coffee" in mp["url"]

    # Fuzzy Start Menu typo matching
    with patch("app.live.local_actions.discover_start_menu_apps", return_value={"antigravity": r"C:\fake\Antigravity.lnk"}):
        fuzz = parse_safe_local_action("open anti-graviti")
        assert fuzz is not None and fuzz["kind"] == "open_desktop_app" and fuzz["app"] == "Antigravity"


def test_phase2_task_cache_blocks_leaks_and_global_seeds_and_rag(tmp_path: Path):
    tc = TaskCache(tmp_path)
    # Leaked monologue rejected
    assert tc.record_success(
        "Hey! Open anti-gravity!",
        provider="ollama",
        reply='We are in a mode where the user says "/no_think" and then "Hey!".',
    ) is None
    # Empty-step agent_loop result rejected
    assert tc.record_success(
        "Play song in tab",
        provider="agent_loop_ollama",
        reply="Done playing.",
        steps_summary=[],
    ) is None
    # Verified action cached cleanly
    saved = tc.record_success(
        "Open YouTube and search airplane.",
        provider="step_graph_playwright",
        reply="Opened airplane search.",
        steps_summary=["Open YouTube search: airplane"],
    )
    assert saved is not None

    # Global task seed matching
    seed_mail = match_global_task_seed("check my emails")
    assert seed_mail is not None and seed_mail["action"]["label"] == "Gmail"
    seed_calc = match_global_task_seed("launch calc")
    assert seed_calc is not None and seed_calc["action"]["app"] == "calculator"
    # Compound commands never hijacked by seeds
    assert match_global_task_seed("open chrome and search for python") is None

    # Idempotent global RAG playbooks seeding
    vs = LocalVectorStore(tmp_path / "vectors")
    added1 = seed_global_playbooks(vs)
    added2 = seed_global_playbooks(vs)
    assert added1 >= 6
    assert added2 == 0
    hits = vs.search("youtube pause fullscreen", top_k=2)
    assert hits and "youtube" in hits[0]["source_id"]


def test_phase3_dynamic_tool_slicing_and_agent_loop_leak_guard():
    web_tools = select_tools_for_command("search youtube for python in chrome", active_title="Google Chrome")
    assert len(web_tools) <= 6 and "browser_snapshot" in web_tools and "ui_snapshot" not in web_tools

    desk_tools = select_tools_for_command("click Save button in notepad", active_title="Untitled - Notepad")
    assert len(desk_tools) <= 7 and "ui_snapshot" in desk_tools and "browser_snapshot" not in desk_tools

    agy_tools = select_tools_for_command("ask antigravity to run pytest")
    assert len(agy_tools) <= 5 and "run_antigravity" in agy_tools

    built = build_ollama_tools(allowed_names=web_tools)
    assert len(built) == len(web_tools)

    class _LeakingLLM:
        def active_provider(self):
            return "ollama"

        def chat_with_tools(self, messages, tools, timeout=20.0):
            assert len(tools) <= 6
            return {
                "role": "assistant",
                "content": "Okay, let's see. The user wants to play the song in the Chrome tab.",
                "tool_calls": [],
            }

    class _DummyEngine:
        def reset_stop(self):
            pass

        def stop(self):
            pass

    loop = AgentLoop(_LeakingLLM(), _DummyEngine(), _DummyEngine())
    res = loop.run("Play the song in Chrome tab", active_title="Google Chrome")
    assert res["ok"] is False
    assert res["status"] == "failed"


def test_phase4_groq_optional_fallback_and_strict_gemini(monkeypatch):
    # Groq STT success
    monkeypatch.setenv("GROQ_API_KEY", "gsk_test_fake")
    monkeypatch.delenv("NEXUS_STRICT_GEMINI", raising=False)
    with patch("app.llm.groq_client.transcribe_with_groq", return_value={"text": "open antigravity", "model": "whisper-large-v3-turbo"}):
        out = stt.transcribe_wispr_local(b"RIFFfakewav", suffix=".wav")
    assert out["ok"] is True
    assert out["decoder"] == "groq_api"
    assert "Antigravity" in out["text"]

    # Groq LLM 429/None falls back automatically to local Ollama
    llm = LLMProvider(Settings(groq_api_key="gsk_test_fake", nexus_strict_gemini=False, ollama_base_url="http://localhost:11434"))
    assert llm.active_provider() == "groq"
    with patch.object(llm, "_call_groq", return_value=""), patch.object(llm, "_call_ollama", return_value="Local fallback answer."):
        res = llm.generate("hello")
    assert res["provider"] == "ollama"
    assert res["text"] == "Local fallback answer."

    # Strict Gemini mode never routes to Groq
    llm_strict = LLMProvider(Settings(groq_api_key="gsk_test_fake", gemini_api_key="gem_test", nexus_strict_gemini=True))
    assert llm_strict.active_provider() == "gemini"
