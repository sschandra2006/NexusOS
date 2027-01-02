from __future__ import annotations

import ast
import math
import struct
import wave
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.graph.executor import _build_playwright_worker_script
from app.graph.planner import is_multistep_browser_command, plan_task_graph
from app.live.local_actions import classify_action_with_ollama, parse_safe_local_action
from app.main import app


def test_compound_chrome_commands_never_hijacked_by_bare_shortcut():
    # Exact garbled voice transcripts that previously launched bare Google Chrome.lnk
    assert parse_safe_local_action("Open Chrome and I'll open Chrome and search for him.") is None
    assert parse_safe_local_action("In this Chrome, start to bone home.") is None
    # Bare open Chrome still works cleanly
    bare = parse_safe_local_action("open chrome")
    assert bare is not None and bare["kind"] in {"open_desktop_app", "open_url"}


def test_youtube_search_regex_and_planner_accuracy():
    # No leaked "for " in local_actions YouTube search
    a1 = parse_safe_local_action("Open Chrome and search for music on YouTube")
    assert a1 is not None and a1["kind"] == "open_url"
    assert a1["url"] == "https://www.youtube.com/results?search_query=music"

    a2 = parse_safe_local_action("Open Chrome, search YouTube for python")
    assert a2 is not None and a2["url"] == "https://www.youtube.com/results?search_query=python"

    # Ambiguous placeholder returns None instead of searching literally for "something"
    assert parse_safe_local_action("Open Chrome and search for something on YouTube") is None
    assert plan_task_graph("Open Chrome and search something for YouTube")["planner"] == "unmatched"

    # "search for music on YouTube" no longer dropped by stop-list; search-only does NOT force auto-play
    p_music = plan_task_graph("Open Chrome and search for music on YouTube")
    assert p_music["planner"] == "youtube_graph"
    assert p_music["query"].lower() == "music"
    assert [s["node"] for s in p_music["steps"]] == ["navigate", "verify_url"]

    # "search YouTube for python" extracts "python", not "YouTube for python"
    p_py = plan_task_graph("Open Chrome, search YouTube for python")
    assert p_py["planner"] == "youtube_graph"
    assert p_py["query"].lower() == "python"
    assert [s["node"] for s in p_py["steps"]] == ["navigate", "verify_url"]

    # Explicit play still builds click_video + verify_video
    p_play = plan_task_graph("Open Chrome and play python tutorials on YouTube")
    assert p_play["planner"] == "youtube_graph"
    assert [s["node"] for s in p_play["steps"]] == ["navigate", "click_video", "verify_video"]


def test_unmatched_multistep_clarifies_instead_of_opening_chrome_or_poisoning_cache(tmp_path: Path):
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
        cmd = "Open Chrome and I'll open Chrome and search for him."
        assert is_multistep_browser_command(cmd) is True
        with patch.object(c.llm, "generate_fast_json", return_value='{"steps":[]}'):
            r = client.post("/api/settings/local-command", json={"command": cmd, "source": "desktop_mic"})
        assert r.status_code == 200
        body = r.json()
        assert body["provider"] == "clarify"
        assert "couldn't determine" in body["reply"].lower()
        assert "total_latency_ms" in body["decision_trace"]
        # TaskCache must NOT be poisoned with failed/clarified commands
        assert c.task_cache.list_entries() == []
    finally:
        app.dependency_overrides.clear()


def test_classify_action_ranks_matching_installed_apps_past_index_36():
    fake_apps = {f"aaa_app_{i:02d}": f"C:\\fake\\{i}.lnk" for i in range(50)}
    fake_apps["zzz_blender"] = "C:\\fake\\blender.lnk"
    captured = {}

    class _FakeLLM:
        def generate_fast_json(self, prompt: str, system_prompt: str = ""):
            captured["prompt"] = prompt
            return '{"kind":"open_desktop_app","app":"zzz_blender","label":"Blender"}'

    with patch("app.live.local_actions.discover_start_menu_apps", return_value=fake_apps):
        out = classify_action_with_ollama(_FakeLLM(), "open blender")
    assert "zzz_blender" in captured["prompt"]
    assert out is not None and out["kind"] == "open_desktop_app" and out["app"] == "Zzz_Blender"


def test_wav_16k_pcm_bypasses_ffmpeg_subprocess(tmp_path: Path):
    from app.voice.stt import _decode_audio_to_float32

    wav_path = tmp_path / "speech.wav"
    sr = 16000
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(3200):
            frames.extend(struct.pack("<h", int(1200 * math.sin(2.0 * math.pi * 440.0 * i / sr))))
        wf.writeframes(bytes(frames))

    with patch("app.voice.stt.subprocess.run") as mock_run:
        arr, decoder = _decode_audio_to_float32(str(wav_path))
    assert decoder == "wav_pcm_float32"
    assert arr.size == 3200
    mock_run.assert_not_called()


def test_playwright_worker_script_is_valid_python():
    src = _build_playwright_worker_script([{"node": "navigate", "url": "https://www.youtube.com/results?search_query=python"}])
    # Will raise SyntaxError if any f-string brace escaping is wrong
    ast.parse(src)


def test_stt_enforces_english_only_and_rejects_arabic_hallucination(tmp_path: Path):
    from types import SimpleNamespace
    from app.voice import stt

    assert stt._is_english_latin_text("Open Chrome and search Python") is True
    assert stt._is_english_latin_text("همان عبن كرومان سرحبون هم") is False

    wav_path = tmp_path / "voice.wav"
    sr = 16000
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        frames = bytearray()
        for i in range(4800):
            frames.extend(struct.pack("<h", int(3000 * math.sin(2.0 * math.pi * 220.0 * i / sr))))
        wf.writeframes(bytes(frames))

    seen_kwargs = {}

    class _FakeModel:
        def transcribe(self, _audio, **kwargs):
            seen_kwargs.update(kwargs)
            seg = SimpleNamespace(text="همان عبن كرومان سرحبون هم", no_speech_prob=0.1, avg_logprob=-0.2)
            return [seg], SimpleNamespace(language="ar")

    with patch.object(stt, "_CACHED_MODEL", _FakeModel()):
        res = stt.transcribe_wispr_local(wav_path.read_bytes(), suffix=".wav")
    assert seen_kwargs["language"] == "en"
    assert seen_kwargs["task"] == "transcribe"
    assert seen_kwargs["without_timestamps"] is True
    assert res["ok"] is False
    assert "English-only" in res["note"]
