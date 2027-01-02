from __future__ import annotations

from unittest.mock import MagicMock, patch

from app.core.config import Settings
from app.decision import DecisionHarness
from app.live.local_actions import (
    KNOWN_SITES,
    SAFE_APPS,
    build_classifier_prompt,
    classify_action_with_ollama,
)
from app.llm.provider import LLMProvider
from app.llm.schemas import (
    action_classifier_schema,
    schema_to_openai_response_format,
    youtube_graph_schema,
)


def test_decision_harness_defaults_to_qwen25_3b():
    harness = DecisionHarness()
    assert harness.system2_model == "qwen2.5:3b"


def test_thinking_model_warning_flags_thinking_variants():
    p_q25 = LLMProvider(Settings(ollama_model="qwen2.5:3b", nexus_use_keyring=False))
    assert p_q25.check_thinking_model_warning() is None
    assert "model_warning" not in p_q25.status()

    p_think = LLMProvider(Settings(ollama_model="sample:4b-thinking", nexus_use_keyring=False))
    warn = p_think.check_thinking_model_warning()
    assert warn is not None and "thinking-only" in warn
    assert p_think.status()["model_warning"] == warn

    warn_meta = p_q25.check_thinking_model_warning(
        model_name="custom:4b",
        gguf_name="Sample 4B Thinking 2507",
    )
    assert warn_meta is not None and "thinking-only" in warn_meta

    p_inst = LLMProvider(Settings(ollama_model="sample:4b-instruct", nexus_use_keyring=False))
    assert p_inst.check_thinking_model_warning() is None


def test_classifier_prompt_keeps_static_prefix_invariant():
    p1 = build_classifier_prompt(
        command="open blender",
        active_title="VS Code",
        installed_sample=["blender", "chrome"],
    )
    p2 = build_classifier_prompt(
        command="open spotify and check inbox",
        active_title="Notepad - untitled.txt",
        installed_sample=["spotify", "discord", "steam"],
    )
    # All static instructions, known sites, safe apps, and safe hotkeys sit before dynamic fields.
    marker = "Installed desktop apps:"
    assert marker in p1 and marker in p2
    prefix1 = p1.split(marker)[0]
    prefix2 = p2.split(marker)[0]
    assert len(prefix1) >= 300
    assert prefix1 == prefix2
    assert p1.endswith('User command: "open blender"')
    assert p2.endswith('User command: "open spotify and check inbox"')


def test_action_classifier_schema_covers_all_seven_variants():
    schema = action_classifier_schema(
        safe_apps=list(SAFE_APPS.keys()),
        safe_hotkeys=["ctrl+s", "ctrl+l"],
    )
    assert schema["type"] == "object"
    variants = schema["oneOf"]
    kinds = {v["properties"]["kind"]["const"] for v in variants}
    assert kinds == {
        "open_url",
        "open_app",
        "open_desktop_app",
        "uia_click",
        "hotkey",
        "clarify",
        "none",
    }
    for v in variants:
        assert v["additionalProperties"] is False
    # Dynamic URLs and Start Menu app strings are unconstrained enums (only length-bounded).
    url_var = next(v for v in variants if v["properties"]["kind"]["const"] == "open_url")
    assert "enum" not in url_var["properties"]["url"]
    desk_var = next(v for v in variants if v["properties"]["kind"]["const"] == "open_desktop_app")
    assert "enum" not in desk_var["properties"]["app"]


def test_youtube_graph_schema_and_openai_wrapper():
    schema = youtube_graph_schema()
    steps = schema["properties"]["steps"]
    assert steps["maxItems"] == 6
    assert set(steps["items"]["properties"]["node"]["enum"]) == {
        "navigate",
        "click_channel",
        "click_tab",
        "click_video",
        "verify_video",
        "verify_url",
    }
    wrapped = schema_to_openai_response_format(schema, name="yt_plan")
    assert wrapped["type"] == "json_schema"
    assert wrapped["json_schema"]["strict"] is True
    assert wrapped["json_schema"]["name"] == "yt_plan"
    assert wrapped["json_schema"]["schema"] == schema


def test_ollama_fast_json_passes_json_schema_format():
    prov = LLMProvider(
        Settings(
            nexus_llm_provider="ollama",
            nexus_strict_gemini=False,
            gemini_api_key="",
            groq_api_key="",
            openai_api_key="",
            ollama_model="qwen2.5:3b",
            nexus_use_keyring=False,
        )
    )
    captured = {}

    def _fake_post(url, json=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"message": {"content": '{"kind":"none"}'}}
        return resp

    schema = {"type": "object", "properties": {"kind": {"const": "none"}}, "required": ["kind"]}
    with patch.object(prov, "ensure_ollama_running", return_value=True), patch.object(
        prov._http, "post", side_effect=_fake_post
    ):
        out = prov.generate_fast_json("test", json_schema=schema)
    assert out == '{"kind":"none"}'
    assert captured["json"]["format"] == schema

    with patch.object(prov, "ensure_ollama_running", return_value=True), patch.object(
        prov._http, "post", side_effect=_fake_post
    ):
        out2 = prov.generate_fast_json("test")
    assert out2 == '{"kind":"none"}'
    assert captured["json"]["format"] == "json"


def test_classify_action_forwards_schema_and_keeps_prefix():
    seen = {}

    class _SchemaLLM:
        def generate_fast_json(self, prompt: str, system_prompt: str = "", json_schema=None):
            seen["prompt"] = prompt
            seen["json_schema"] = json_schema
            return '{"kind":"open_url","url":"https://www.youtube.com","label":"YouTube"}'

    with patch("app.live.local_actions.discover_start_menu_apps", return_value={"chrome": "C:\\c.lnk"}):
        res = classify_action_with_ollama(_SchemaLLM(), "open youtube", active_title="Desktop")
    assert res is not None and res["kind"] == "open_url"
    assert seen["json_schema"] is not None
    assert "oneOf" in seen["json_schema"]
    assert seen["prompt"].startswith(f"Known sites: {sorted(KNOWN_SITES.keys())}")


def test_llamacpp_launch_args_fit_4gb_rtx3050(tmp_path):
    from app.llm.llamacpp_client import LlamaCppClient

    s = Settings(
        nexus_data_dir=str(tmp_path / "personal"),
        llamacpp_bin="C:/llama/llama-server.exe",
        llamacpp_model_path="C:/models/qwen2.5-3b.gguf",
        llamacpp_num_ctx=2048,
        llamacpp_cache_k="q4_0",
        llamacpp_cache_v="q8_0",
        llamacpp_batch_size=512,
        llamacpp_ubatch_size=256,
        nexus_use_keyring=False,
    )
    client = LlamaCppClient(s)
    args = client.build_launch_args()
    for flag, val in [
        ("-c", "2048"),
        ("-np", "1"),
        ("-fa", "on"),
        ("-b", "512"),
        ("-ub", "256"),
        ("--cache-type-k", "q4_0"),
        ("--cache-type-v", "q8_0"),
        ("--host", "127.0.0.1"),
    ]:
        assert flag in args
        assert args[args.index(flag) + 1] == val
    assert "--slot-save-path" in args
    assert "--jinja" in args


def test_llamacpp_missing_binary_returns_false_cleanly(tmp_path):
    from app.llm.llamacpp_client import LlamaCppClient

    s = Settings(
        nexus_data_dir=str(tmp_path / "personal"),
        llamacpp_bin=str(tmp_path / "missing-llama-server.exe"),
        llamacpp_model_path=str(tmp_path / "missing.gguf"),
        nexus_use_keyring=False,
    )
    client = LlamaCppClient(s)
    with patch.object(client, "is_online", return_value=False):
        assert client.ensure_running(timeout_sec=0.2) is False
        st = client.runtime_status()
        assert st["binary_exists"] is False
        assert st["model_exists"] is False
        assert st["online"] is False


def test_llamacpp_json_schema_payload_and_sse_abort(tmp_path):
    import threading
    import time
    from contextlib import contextmanager
    from app.llm.llamacpp_client import LlamaCppClient

    s = Settings(
        nexus_data_dir=str(tmp_path / "personal"),
        llamacpp_bin="C:/llama/llama-server.exe",
        llamacpp_model_path="C:/models/qwen2.5-3b.gguf",
        nexus_use_keyring=False,
    )
    client = LlamaCppClient(s)
    captured = {}

    def _fake_post(url, json=None, timeout=None):
        captured["json"] = json
        resp = MagicMock()
        resp.raise_for_status.return_value = None
        resp.json.return_value = {"choices": [{"message": {"role": "assistant", "content": '{"kind":"none"}'}}]}
        return resp

    schema = {"type": "object", "properties": {"kind": {"const": "none"}}, "required": ["kind"]}
    with patch.object(client, "ensure_running", return_value=True), patch.object(
        client._http, "post", side_effect=_fake_post
    ):
        msg = client.chat_completion([{"role": "user", "content": "hi"}], json_schema=schema, cache_prompt=True, slot_id=0)
    assert msg is not None and msg["content"] == '{"kind":"none"}'
    assert captured["json"]["cache_prompt"] is True
    assert captured["json"]["slot_id"] == 0
    assert captured["json"]["response_format"]["type"] == "json_schema"
    assert captured["json"]["response_format"]["json_schema"]["strict"] is True

    # SSE streaming abort check
    stop_ev = threading.Event()

    class _FakeStreamResp:
        def raise_for_status(self):
            return None

        def iter_lines(self):
            yield 'data: {"choices":[{"delta":{"content":"Hel"}}]}'
            stop_ev.set()
            yield 'data: {"choices":[{"delta":{"content":"lo world"}}]}'
            yield "data: [DONE]"

    @contextmanager
    def _fake_stream(method, url, json=None, timeout=None):
        yield _FakeStreamResp()

    t0 = time.perf_counter()
    with patch.object(client, "ensure_running", return_value=True), patch.object(
        client._http, "stream", side_effect=_fake_stream
    ):
        aborted_msg = client.chat_completion([{"role": "user", "content": "hi"}], stream_stop_event=stop_ev)
    assert (time.perf_counter() - t0) < 0.5
    assert aborted_msg is not None
    assert aborted_msg["aborted"] is True
    assert aborted_msg["content"] == "Hel"


def test_provider_llamacpp_fallback_and_hardware_routes(tmp_path):
    from fastapi.testclient import TestClient
    from app.deps import AppContainer, get_container, get_session
    from app.main import app

    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_llm_provider="llamacpp",
            nexus_strict_gemini=False,
            llamacpp_bin=str(tmp_path / "no-server.exe"),
            llamacpp_model_path=str(tmp_path / "no-model.gguf"),
            gemini_api_key="",
            groq_api_key="",
            openai_api_key="",
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
        )
    )
    assert c.llm.active_provider() == "llamacpp"
    with patch.object(c.llm.llamacpp, "is_online", return_value=False), patch.object(
        c.llm, "_call_ollama", side_effect=RuntimeError("ollama offline")
    ):
        out = c.llm.generate("hello", fallback_text="safe fallback")
    assert out["provider"] == "offline"
    assert out["text"] == "safe fallback"

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        with patch.object(c.llm, "ollama_runtime_status", return_value={"ollama_online": False}), patch.object(
            c.llm.llamacpp, "is_online", return_value=False
        ):
            hw = client.get("/api/settings/hardware")
            assert hw.status_code == 200
            assert "llamacpp" in hw.json()
            assert hw.json()["llamacpp"]["binary_exists"] is False

        with patch.object(c.llm, "stop_managed_ollama", return_value=False), patch.object(
            c.llm, "unload_ollama", return_value={"ok": True, "unloaded": []}
        ), patch.object(c.llm, "stop_managed_llamacpp", return_value=True) as mock_stop:
            ul = client.post("/api/settings/hardware/unload")
            assert ul.status_code == 200
            assert ul.json()["llamacpp_stopped"] is True
            mock_stop.assert_called_once()
    finally:
        app.dependency_overrides.clear()


def test_agent_loop_forwards_stop_event_to_chat_with_tools():
    import threading
    from app.agent.loop import AgentLoop

    ev = threading.Event()
    seen = {}

    class _FakeLLM:
        def active_provider(self):
            return "llamacpp"

        def chat_with_tools(self, messages, tools, timeout=15.0, stop_event=None):
            seen["stop_event"] = stop_event
            return {"role": "assistant", "content": "Done."}

    loop = AgentLoop(_FakeLLM(), MagicMock(), MagicMock())
    loop.run("open chrome", stop_event=ev)
    assert seen["stop_event"] is ev

