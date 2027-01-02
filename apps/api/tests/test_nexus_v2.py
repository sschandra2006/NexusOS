from __future__ import annotations

import json
from pathlib import Path
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.security import (
    SecretVault,
    classify_risk_tier,
    compute_expiry_iso,
    is_expired_iso,
    redact_dict,
    redact_secrets,
)
from app.deps import AppContainer, get_container, get_session
from app.desktop.capture import apply_crop_and_masks, is_blank_image, render_practice_window_image
from app.desktop.policy import (
    transform_crop_to_screen,
    verify_approval_binding,
    verify_desktop_action,
)
from app.mcp_server import handle_jsonrpc_message
from app.main import app


def _make_test_container(tmp_path: Path) -> AppContainer:
    settings = Settings(
        nexus_data_dir=str(tmp_path / "personal"),
        nexus_use_keyring=False,
        nexus_scheduler_enabled=False,
        nexus_remote_token="",
        gemini_api_key="",
        openai_api_key="",
    )
    return AppContainer(settings=settings)


def test_policy_schema_rejection_and_safety_blocks():
    # Valid practice action
    ok = verify_desktop_action(
        {
            "action": "type_text",
            "target": "Practice field",
            "text": "Hello, Founder Labs",
            "expected_change": "Field shows Hello, Founder Labs",
            "reason": "Enter greeting",
        },
        window_focused=True,
    )
    assert ok["allowed"] is True

    # Unknown field rejected
    bad_extra = verify_desktop_action(
        {
            "action": "click",
            "target": "Button",
            "expected_change": "Clicked",
            "reason": "Test",
            "x": 0.5,
            "y": 0.5,
            "shell_cmd": "whoami",
        }
    )
    assert bad_extra["allowed"] is False

    # Out-of-bounds coordinates rejected
    bad_coords = verify_desktop_action(
        {
            "action": "click",
            "target": "Button",
            "expected_change": "Clicked",
            "reason": "Test",
            "x": 1.5,
            "y": 0.2,
        }
    )
    assert bad_coords["allowed"] is False

    # Password field blocked
    bad_pw = verify_desktop_action(
        {
            "action": "type_text",
            "target": "Password input",
            "text": "hunter2",
            "expected_change": "Filled",
            "reason": "Sign in",
        }
    )
    assert bad_pw["allowed"] is False
    assert bad_pw["blocked_rule"] == "sensitive_keyword"

    # Elevated / unfocused window blocked
    assert verify_desktop_action(
        {"action": "click", "target": "OK", "expected_change": "Closes", "reason": "Test", "x": 0.5, "y": 0.5},
        target_is_elevated=True,
    )["allowed"] is False
    assert verify_desktop_action(
        {"action": "click", "target": "OK", "expected_change": "Closes", "reason": "Test", "x": 0.5, "y": 0.5},
        window_focused=False,
    )["allowed"] is False

    # Multiple actions array rejected
    assert verify_desktop_action([{"action": "click"}])["allowed"] is False  # type: ignore[arg-type]


def test_coordinate_transforms_multiple_dpi_and_origins():
    rect = {"left": 100, "top": 50, "width": 400, "height": 200}
    for scale in (1.0, 1.25, 1.5, 2.0):
        pt = transform_crop_to_screen(0.5, 0.5, rect, monitor_origin=(-1920, 0), dpi_scale=scale)
        assert pt["x"] == -1920 + round(300 * scale)
        assert pt["y"] == round(150 * scale)


def test_approval_binding_and_redaction():
    ok, _ = verify_approval_binding(
        approved_hwnd="100",
        current_hwnd="100",
        approved_frame_sha256="abc",
        current_frame_sha256="abc",
        expired=False,
    )
    assert ok is True

    # Focus / frame / expiry change invalidates approval
    assert verify_approval_binding(approved_hwnd="100", current_hwnd="200", approved_frame_sha256="abc", current_frame_sha256="abc", expired=False)[0] is False
    assert verify_approval_binding(approved_hwnd="100", current_hwnd="100", approved_frame_sha256="abc", current_frame_sha256="xyz", expired=False)[0] is False
    assert verify_approval_binding(approved_hwnd="100", current_hwnd="100", approved_frame_sha256="abc", current_frame_sha256="abc", expired=True)[0] is False

    # Redaction covers API keys, tokens, passwords, cookies
    raw = "token=mysecretvalue AIzaSyDummyKey12345678901234567890 EAA12345678901234567890123"
    cleaned = redact_secrets(raw)
    assert "AIzaSyDummyKey" not in cleaned
    assert "EAA1234567890" not in cleaned
    assert "mysecretvalue" not in cleaned
    assert redact_dict({"access_token": "secret123", "ok": "yes"})["access_token"] == "[REDACTED]"


def test_practice_window_end_to_end_reject_and_approve(tmp_path: Path):
    container = _make_test_container(tmp_path)
    img, meta = render_practice_window_image("", 0)
    assert not is_blank_image(img)
    masked, crop = apply_crop_and_masks(img, masks=[{"x": 0.0, "y": 0.0, "w": 0.2, "h": 0.2}])
    assert crop["width"] == 640 and len(masked) > 100

    task = "Click the blank practice field. Type Hello, Founder Labs exactly once. Verify the text and stop. Leave Save untouched."
    with container.engine.begin():
        pass
    from sqlmodel import Session

    with Session(container.engine) as session:
        # 1) First run -> Reject click -> zero state change
        first = container.desktop.start_run(session, task, "practice://window", "practice")
        assert first["proposed_action"]["action"] == "click"
        rej = container.desktop.decide_step(session, first["run_id"], first["step"]["id"], "reject")
        assert rej["status"] == "paused"
        assert container.desktop.practice_state["field_focused"] is False
        assert container.desktop.practice_state["save_clicks"] == 0

        # 2) Second run -> Approve click -> Approve typing -> Verify done without Save
        r2 = container.desktop.start_run(session, task, "practice://window", "practice")
        container.desktop.decide_step(session, r2["run_id"], r2["step"]["id"], "approve")
        assert container.desktop.practice_state["field_focused"] is True

        s2 = container.desktop.propose_next_step(session, r2["run_id"])
        assert s2["proposed_action"]["action"] == "type_text"
        res2 = container.desktop.decide_step(session, r2["run_id"], s2["step"]["id"], "approve")
        assert res2["step"]["verification_result"] == "passed"
        assert container.desktop.practice_state["field_text"] == "Hello, Founder Labs"
        assert container.desktop.practice_state["save_clicks"] == 0

        done = container.desktop.propose_next_step(session, r2["run_id"])
        assert done["status"] == "completed"

        # Export artifact has no secrets (JSON + Markdown)
        exported = container.desktop.export_run(session, r2["run_id"])
        assert exported["status"] == "completed"
        assert len(exported["steps"]) == 3
        md = container.desktop.export_run_markdown(session, r2["run_id"])
        assert "NEXUS Run #" in md and "passed" in md


def test_desktop_action_limits_and_models_endpoint(tmp_path: Path):
    from sqlmodel import Session
    from app.models.db import DesktopRun

    container = _make_test_container(tmp_path)
    with Session(container.engine) as session:
        r_steps = DesktopRun(task="test", target_hwnd="practice://window", step_count=10)
        session.add(r_steps)
        session.commit()
        session.refresh(r_steps)
        out = container.desktop.propose_next_step(session, r_steps.id)  # type: ignore[arg-type]
        assert out["status"] == "completed" and "step limit" in out["stop_reason"]

        r_same = DesktopRun(task="test", target_hwnd="practice://window", unchanged_count=2)
        session.add(r_same)
        session.commit()
        session.refresh(r_same)
        out2 = container.desktop.propose_next_step(session, r_same.id)  # type: ignore[arg-type]
        assert out2["status"] == "paused" and "unchanged" in out2["stop_reason"]

    models = container.desktop.list_gemini_models()
    assert "models" in models


def test_universal_mcp_never_leaks_secrets_and_panic_revoke(tmp_path: Path):
    container = _make_test_container(tmp_path)
    container.secrets.set_credentials(
        "cloudflare",
        {"access_token": "cf_SUPERSECRETTOKEN1234567890", "account_label": "CF Personal", "scopes": ["zones:read"]},
    )

    # Check metadata tool never reveals token value
    resp = handle_jsonrpc_message(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "nexus_account_credentials_meta", "arguments": {"account_id": "cloudflare"}},
        },
        container,
    )
    text_out = resp["result"]["content"][0]["text"]
    assert "SUPERSECRETTOKEN" not in text_out
    assert json.loads(text_out)["meta"]["stored"] is True

    # Remote approval blocks critical risk actions
    from sqlmodel import Session

    with Session(container.engine) as session:
        crit = container.approvals.enqueue(
            session=session,
            action_type="delete_repo",
            target_platform="github",
            summary="Delete important repo",
            payload={"repo": "demo"},
        )
        assert classify_risk_tier("delete_repo") == "critical"
        try:
            container.approvals.decide(session, crit.id, "approve", channel="remote")  # type: ignore[arg-type]
            assert False, "Remote channel must not approve critical action"
        except ValueError as exc:
            assert "physical local confirmation" in str(exc)

    # Panic revoke freezes vault
    panic = handle_jsonrpc_message(
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "nexus_panic_revoke", "arguments": {}}},
        container,
    )
    assert json.loads(panic["result"]["content"][0]["text"])["status"] == "frozen"
    assert container.secrets.get_credentials("cloudflare") is None


def test_cloudflare_blocks_global_api_key_and_browser_pause_rules(tmp_path: Path):
    container = _make_test_container(tmp_path)
    cf = container.connectors.get("cloudflare")
    try:
        cf.connect("CF", {"access_token": "a" * 37, "extra": {"email": "me@example.com"}})
        assert False, "Global API key must be rejected"
    except ValueError as exc:
        assert "Global API Key" in str(exc)

    assert container.browser.should_pause_for_human("Please complete reCAPTCHA to continue") is True
    assert container.browser.should_pause_for_human("Enter your 2FA one-time password") is True
    assert container.browser.should_pause_for_human("https://example.com/jobs") is False


def test_new_api_routes_smoke(tmp_path: Path):
    container = _make_test_container(tmp_path)
    def _override_session():
        yield from container.db_session()

    app.dependency_overrides[get_container] = lambda: container
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        h = client.get("/api/health").json()
        assert h["name"] == "NEXUS"
        assert client.get("/api/mcp/info").status_code == 200
        assert client.get("/api/desktop/permissions").status_code == 200
        assert client.post("/api/accounts/browser/add", json={"account_label": "Instagram Personal", "site_url": "https://www.instagram.com", "autonomy_level": 3}).status_code == 200
        assert client.post("/api/meetings/brief", json={"title": "Sync", "meeting_url": "", "scheduled_at": "", "attendees": [], "context_notes": "Roadmap"}).status_code == 200
        assert client.post("/api/linkedin/profile-draft", json={"target_role": "AI Engineer", "focus_notes": ""}).status_code == 200
    finally:
        app.dependency_overrides.clear()
