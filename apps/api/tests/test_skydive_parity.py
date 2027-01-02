from __future__ import annotations

from pathlib import Path
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.desktop.capture import encode_frame_jpeg, render_practice_window_image
from app.desktop.overlay import ScreenOverlay, WDA_EXCLUDEFROMCAPTURE
from app.desktop.policy import verify_desktop_action
from app.desktop.takeover import TakeoverGuard
from app.live.tools import build_live_tool_declarations, execute_live_tool
from app.main import app


def _make_container(tmp_path: Path) -> AppContainer:
    return AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            nexus_remote_token="",
            gemini_api_key="",
        )
    )


def test_new_actions_and_safe_hotkey_allowlist():
    assert verify_desktop_action({"action": "double_click", "target": "Icon", "x": 0.4, "y": 0.5, "expected_change": "Opens", "reason": "Open"})["allowed"] is True
    assert verify_desktop_action({"action": "right_click", "target": "File", "x": 0.4, "y": 0.5, "expected_change": "Menu", "reason": "Context menu"})["allowed"] is True
    assert verify_desktop_action({"action": "drag", "target": "Slider", "x": 0.2, "y": 0.5, "to_x": 0.7, "to_y": 0.5, "expected_change": "Moves", "reason": "Drag"})["allowed"] is True
    assert verify_desktop_action({"action": "drag", "target": "Slider", "x": 0.2, "y": 0.5, "to_x": 1.4, "to_y": 0.5, "expected_change": "Moves", "reason": "Bad"})["allowed"] is False
    assert verify_desktop_action({"action": "hotkey", "target": "Copy", "keys": ["ctrl", "c"], "expected_change": "Copied", "reason": "Copy text"})["allowed"] is True
    assert verify_desktop_action({"action": "hotkey", "target": "Run", "keys": ["win", "r"], "expected_change": "Shell", "reason": "Blocked"})["allowed"] is False
    assert verify_desktop_action({"action": "hotkey", "target": "CAD", "keys": ["ctrl", "alt", "delete"], "expected_change": "Lock", "reason": "Blocked"})["allowed"] is False


def test_guide_mode_and_copilot_sensitive_confirmation():
    ann = verify_desktop_action({"action": "annotate", "target": "Settings button", "x": 0.8, "y": 0.1, "label": "Click here", "expected_change": "Shown", "reason": "Guide"}, mode="guide")
    assert ann["allowed"] is True and ann["requires_confirmation"] is False
    clk = verify_desktop_action({"action": "click", "target": "Button", "x": 0.5, "y": 0.5, "expected_change": "Opens", "reason": "Click"}, mode="guide")
    assert clk["allowed"] is False and clk["blocked_rule"] == "guide_mode_no_input"

    # Co-Pilot chains low-risk actions but MUST confirm Submit/Send/Delete
    low = verify_desktop_action({"action": "click", "target": "Next tab", "x": 0.5, "y": 0.2, "expected_change": "Switches", "reason": "Navigate"}, mode="copilot")
    assert low["allowed"] is True and low["requires_confirmation"] is False
    sens = verify_desktop_action({"action": "click", "target": "Submit application", "x": 0.5, "y": 0.8, "expected_change": "Sent", "reason": "Submit"}, mode="copilot")
    assert sens["allowed"] is True and sens["requires_confirmation"] is True


def test_takeover_ignores_own_ai_moves_and_double_esc():
    g = TakeoverGuard()
    g.record_ai_move(500, 300, now_mono=10.0)
    assert g.should_ignore_cursor_delta(504, 303, now_mono=10.05) is True
    assert g.is_human_takeover(560, 300, last_pos=(504, 303), now_mono=10.05) is False
    assert g.is_human_takeover(560, 300, last_pos=(504, 303), now_mono=10.50) is True
    assert g.check_double_esc(1.0) is False
    assert g.check_double_esc(1.3) is True
    assert g.check_double_esc(2.5) is False


def test_encode_frame_jpeg_and_overlay_capture_exclusion():
    png_bytes, _ = render_practice_window_image("Hello Live", 0)
    jpg = encode_frame_jpeg(png_bytes, max_width=480, quality=65)
    assert jpg[:2] == b"\xff\xd8"

    assert WDA_EXCLUDEFROMCAPTURE == 0x11
    ov = ScreenOverlay(headless=True)
    rec = ov.show_annotation("box", 100, 120, label="Click Settings", width=80, height=32, ttl_ms=2000)
    assert rec["label"] == "Click Settings"
    snap = ov.snapshot_state()
    assert snap["capture_excluded"] is True and len(snap["annotations"]) == 1
    ov.clear()
    assert len(ov.snapshot_state()["annotations"]) == 0


def test_live_tools_non_blocking_guide_and_no_secret_leak(tmp_path: Path):
    decls = build_live_tool_declarations()
    names = {d["name"] for d in decls}
    assert {"desktop_act", "overlay_annotate", "nexus_account_read", "nexus_propose_action", "session_pause"} <= names
    assert all(d.get("behavior") == "NON_BLOCKING" for d in decls)

    c = _make_container(tmp_path)
    c.secrets.set_credentials("github", {"access_token": "ghp_TOPSECRET1234567890"})
    blocked = execute_live_tool(
        "desktop_act",
        {"action": "click", "target": "Btn", "x": 0.5, "y": 0.5, "expected_change": "x", "reason": "y"},
        c,
        mode="guide",
        hwnd="practice://window",
    )
    assert blocked["allowed"] is False
    meta = execute_live_tool("nexus_account_read", {"platform": "github", "resource": "credentials_meta"}, c, mode="guide", hwnd="practice://window")
    assert "TOPSECRET" not in str(meta)

    ann = execute_live_tool("overlay_annotate", {"kind": "pointer", "x": 0.5, "y": 0.4, "label": "Practice field"}, c, mode="guide", hwnd="practice://window")
    assert ann["ok"] is True


def test_live_api_endpoints_smoke(tmp_path: Path):
    c = _make_container(tmp_path)

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    try:
        st = client.get("/api/live/status")
        assert st.status_code == 200
        body = st.json()
        assert body["model"] == "gemini-4-live"
        assert body["api_version"] == "v1beta"
        assert body["overlay_capture_excluded"] is True
        vc = client.get("/api/live/voices")
        assert vc.status_code == 200 and len(vc.json()["voices"]) > 0
        assert client.post("/api/live/stop").status_code == 200

        # WebSocket connects cleanly and reports missing_key when no GEMINI_API_KEY is set
        from unittest.mock import patch

        with patch("app.routers.live_router.get_container", return_value=c):
            with client.websocket_connect("/api/live/ws?mode=guide&hwnd=practice://window") as ws:
                first = ws.receive_json()
                assert first["type"] == "error" and first["code"] == "missing_key"
    finally:
        app.dependency_overrides.clear()
