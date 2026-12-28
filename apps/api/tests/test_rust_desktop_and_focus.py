from __future__ import annotations

import json
import subprocess

from app.core.orchestrator import is_unaddressable_fragment
from app.desktop.app_agent import _EXE_ALIAS_MAP, _is_window_cloaked
from app.desktop.policy import (
    RustDesktopClient,
    locate_rust_policy_binary,
    verify_desktop_action,
)


def test_persistent_rust_desktop_client_all_actions_and_epoch():
    client = RustDesktopClient()
    if not client.available:
        return
    try:
        # Allowed browser hotkey newly synced to Rust SAFE_HOTKEYS
        v_hk = verify_desktop_action(
            {
                "action": "hotkey",
                "target": "Address bar",
                "expected_change": "Focuses URL bar",
                "reason": "Navigate",
                "keys": ["ctrl", "l"],
            },
            rust_client=client,
        )
        assert v_hk["allowed"] is True and v_hk["engine"] == "rust_nexus_desktop"

        # Blocked keyword newly synced to Rust BLOCKED_KEYWORDS
        v_bad = verify_desktop_action(
            {
                "action": "type_text",
                "target": "Terminal",
                "expected_change": "Runs",
                "reason": "Test",
                "text": "schtasks /create",
            },
            rust_client=client,
        )
        assert v_bad["allowed"] is False and v_bad["blocked_rule"] == "sensitive_keyword"

        # Atomic ExecutionEpoch revocation invalidates stale proposals
        old_ep = client.epoch
        assert client.revoke_epoch() == old_ep + 1
        v_stale = verify_desktop_action(
            {
                "action": "click",
                "target": "Next",
                "expected_change": "Advances",
                "reason": "Step",
                "x": 0.5,
                "y": 0.5,
            },
            rust_client=client,
            epoch=old_ep,
        )
        assert v_stale["allowed"] is False and v_stale["blocked_rule"] == "stale_epoch"

        # Fast XXH3 frame hashing
        h1 = client.hash_bytes(b"nexus-frame-1")
        h2 = client.hash_bytes(b"nexus-frame-2")
        assert h1 and h2 and h1 != h2
    finally:
        client.close()


def test_rust_policy_cli_verify_approval_binding():
    exe = locate_rust_policy_binary()
    if not exe:
        return
    ok_proc = subprocess.run(
        [str(exe)],
        input=json.dumps(
            {
                "cmd": "verify_approval_binding",
                "approved_hwnd": "123",
                "current_hwnd": "123",
                "approved_frame_sha256": "abc",
                "current_frame_sha256": "abc",
                "now_epoch_sec": 100,
                "expires_epoch_sec": 200,
            }
        ),
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert json.loads(ok_proc.stdout.strip())["ok"] is True

    exp_proc = subprocess.run(
        [str(exe)],
        input=json.dumps(
            {
                "cmd": "verify_approval_binding",
                "approved_hwnd": "123",
                "current_hwnd": "123",
                "approved_frame_sha256": "abc",
                "current_frame_sha256": "abc",
                "now_epoch_sec": 300,
                "expires_epoch_sec": 200,
            }
        ),
        capture_output=True,
        text=True,
        timeout=5,
    )
    assert json.loads(exp_proc.stdout.strip())["ok"] is False


def test_addressability_gate_and_focus_helpers():
    assert is_unaddressable_fragment("Don't have no...") is True
    assert is_unaddressable_fragment("To have a video") is True
    assert is_unaddressable_fragment("When that phone have website") is True
    assert is_unaddressable_fragment("hello") is False
    assert is_unaddressable_fragment("open chrome") is False
    assert is_unaddressable_fragment("Play this boom boom video") is False
    assert _EXE_ALIAS_MAP["vscode"] == "code.exe"
    assert _is_window_cloaked(0) is False
