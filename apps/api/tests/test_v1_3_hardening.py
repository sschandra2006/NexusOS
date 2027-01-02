from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.dispatcher import _execute_once_steps
from app.core.security import is_true_loopback_request
from app.deps import AppContainer, get_container, get_session
from app.desktop.app_agent import _parse_antigravity_task
from app.main import app
from app.mobile.file_finder import find_shareable_files, parse_find_send_request
from app.workflows.schema import StepSpec


def _make_container(tmp_path: Path, **overrides) -> AppContainer:
    defaults = dict(
        nexus_data_dir=str(tmp_path / "personal"),
        nexus_use_keyring=False,
        nexus_scheduler_enabled=False,
        nexus_remote_token="tok-v13-secret-12345",
        nexus_mdns_enabled=False,
        nexus_dispatcher_enabled=False,
        nexus_pdf_delivery_mode="direct_only",
        nexus_remote_agy_mode="headless_only",
    )
    defaults.update(overrides)
    return AppContainer(Settings(**defaults))


def _fake_req(client_host: str, headers: dict | None = None):
    return SimpleNamespace(
        client=SimpleNamespace(host=client_host),
        headers=headers or {},
    )


def test_is_true_loopback_blocks_proxies_and_tailscale():
    assert is_true_loopback_request(_fake_req("127.0.0.1", {"host": "127.0.0.1:8000"})) is True
    assert is_true_loopback_request(_fake_req("::1", {"host": "[::1]:8000"})) is True
    assert is_true_loopback_request(_fake_req("127.0.0.1", {"host": "127.0.0.1:8000", "x-forwarded-for": "203.0.113.5"})) is False
    assert is_true_loopback_request(_fake_req("127.0.0.1", {"host": "laptop.tailnet.ts.net", "tailscale-user-login": "u@example.com"})) is False
    assert is_true_loopback_request(_fake_req("127.0.0.1", {"host": "relay.example.com", "cf-connecting-ip": "1.2.3.4"})) is False
    assert is_true_loopback_request(_fake_req("127.0.0.1", {"host": "external.example.com"})) is False
    assert is_true_loopback_request(_fake_req("testclient", {"host": "testserver"})) is False


def test_parse_antigravity_task_extracts_project_and_strips_enter():
    parsed = _parse_antigravity_task("Open Antigravity project to the NEXUS and give a prompt hello and enter")
    assert parsed is not None
    assert parsed["kind"] == "agy_task"
    assert parsed["project"].upper() == "NEXUS"
    assert parsed["prompt"].lower() == "hello"


def test_dispatcher_execute_once_steps_maps_app_agent_payloads(tmp_path: Path):
    c = _make_container(tmp_path)
    seen = []

    def _fake_exec(payload, **kwargs):
        seen.append((payload, kwargs))
        return {"ok": True, "provider": "mock"}

    with patch("app.desktop.app_agent.execute_in_app_command", side_effect=_fake_exec):
        res = _execute_once_steps(
            c,
            [
                StepSpec(tool="ui_act", args={"action": "hotkey", "keys": ["ctrl", "s"]}),
                StepSpec(tool="system_media", args={"action": "mute"}),
                StepSpec(tool="ui_act", args={"action": "type_text", "text": "hello"}),
            ],
            active_hwnd=42,
            active_title="Notepad",
            source="desktop_ui",
        )
    assert res["ok"] is True
    assert seen[0][0] == {"kind": "hotkey", "keys": ["ctrl", "s"]}
    assert seen[1][0] == {"kind": "media", "action": "mute"}
    assert seen[2][0] == {"kind": "type_text", "target": "active", "text": "hello"}
    assert seen[0][1]["active_hwnd"] == 42 and seen[0][1]["active_title"] == "Notepad"


def test_ambiguous_youtube_fast_clarifies_without_agent_loop(tmp_path: Path):
    c = _make_container(tmp_path, nexus_agent_loop_enabled=True)
    with patch.object(c.agent_loop, "run", side_effect=AssertionError("AgentLoop must not run!")):
        res = c.orchestrator.handle("Open YouTube and Play a song", source="desktop_mic", allow_gui_actions=True)
    assert res["status"] == "clarify"
    assert "song" in res["reply"].lower()


def test_file_finder_allows_whatsapp_phrase_and_scans_all_roots(tmp_path: Path):
    req = parse_find_send_request("send me my resume pdf on whatsapp")
    assert req is not None and req["kind"] == "find_send" and req["ext_filter"] == ".pdf"

    vault_root = tmp_path / "personal"
    r1 = tmp_path / "downloads"
    r2 = vault_root / "documents"
    r1.mkdir(parents=True)
    r2.mkdir(parents=True)
    target = r2 / "my_resume.pdf"
    try:
        from pypdf import PdfWriter

        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        with target.open("wb") as fh:
            w.write(fh)
    except ImportError:
        target.write_bytes(b"%PDF-1.4\n%%EOF\n")

    hits = find_shareable_files(["resume"], roots=[r1, r2], vault_root=vault_root, ext_filter=".pdf")
    assert [h["filename"] for h in hits] == ["my_resume.pdf"]


def test_share_file_blocks_outside_allowlisted_roots(tmp_path: Path):
    c = _make_container(tmp_path)
    outside = tmp_path / "outside.txt"
    outside.write_text("not in share roots", encoding="utf-8")

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        resp = client.post("/api/mobile/relay/share-file", json={"file_path": str(outside)})
        assert resp.status_code == 403
    finally:
        app.dependency_overrides.clear()


def test_relay_require_e2ee_blocks_plaintext_and_replay_keeps_attachment(tmp_path: Path):
    import json
    from app.mobile.crypto_e2ee import generate_e2ee_key
    from app.models.db import RemoteCommand
    from sqlmodel import Session

    c = _make_container(tmp_path, nexus_relay_require_e2ee=True)
    key = generate_e2ee_key()
    c.secrets.keyring.set_secret("nexus_relay_e2ee_key", key)

    blk = c.relay._process_one({"id": "plain-1", "command_text": "hello", "payload_enc": 0}, is_start_check=False)
    assert blk["status"] == "blocked" and blk["reason"] == "e2ee_required"

    # Seed completed command with attachment and verify replay restores it
    att = {"file_id": "f-99", "filename": "note.pdf", "size_bytes": 55, "enc": False, "nonce": ""}
    with Session(c.engine) as s:
        s.add(RemoteCommand(source="mobile_queue", cloud_id="rep-1", command_text="hi", status="completed", result_summary="ok", attachment_meta_json=json.dumps(att)))
        s.commit()

    posted = {}
    with patch.object(c.relay, "_post_result", side_effect=lambda *args, **kw: posted.update(kw)):
        rep = c.relay._process_one({"id": "rep-1", "command_text": "x", "payload_enc": 1, "nonce": "abc"}, is_start_check=False)
    assert rep["deduped"] is True
    assert posted.get("attachment", {}).get("file_id") == "f-99"


def test_youtube_channel_planner_strips_trailing_channel_suffix():
    from app.graph.planner import plan_youtube_graph

    plan = plan_youtube_graph("Open YouTube and search about Example Creator YouTube channel and click a video of it")
    assert plan is not None
    ch_steps = [s for s in plan["steps"] if s["node"] == "click_channel"]
    assert len(ch_steps) == 1
    assert ch_steps[0]["query"] == "Example Creator"

