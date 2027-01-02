from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient


def _write_real_pdf(path: Path) -> None:
    """Create a minimal structurally valid 1-page PDF using pypdf (or fallback header)."""
    try:
        from pypdf import PdfWriter

        w = PdfWriter()
        w.add_blank_page(width=200, height=200)
        with path.open("wb") as fh:
            w.write(fh)
    except ImportError:
        path.write_bytes(b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n")

from app.core.config import Settings
from app.core.hooks import pre_tool_hook
from app.deps import AppContainer, get_container, get_session
from app.desktop.app_agent import execute_in_app_command
from app.desktop.delegate import delegate_task
from app.main import app
from app.mobile.crypto_e2ee import (
    decrypt_bytes,
    decrypt_command,
    encrypt_bytes,
    generate_e2ee_key,
)
from app.mobile.file_finder import (
    EphemeralFileTransferStore,
    find_shareable_files,
    parse_find_send_request,
)


def _make_container(tmp_path: Path, **setting_overrides) -> AppContainer:
    defaults = dict(
        nexus_data_dir=str(tmp_path / "personal"),
        nexus_use_keyring=False,
        nexus_scheduler_enabled=False,
        nexus_remote_token="tok-test-remote-99999",
        nexus_mdns_enabled=False,
        nexus_dispatcher_enabled=False,
        nexus_pdf_delivery_mode="direct_only",
        nexus_remote_agy_mode="headless_only",
    )
    defaults.update(setting_overrides)
    return AppContainer(Settings(**defaults))


def test_bytes_e2ee_pdf_roundtrip_and_tamper():
    key = generate_e2ee_key()
    sample = b"%PDF-1.4\n1 0 obj<<>>endobj\n%%EOF\n"
    ct, nonce = encrypt_bytes(sample, key)
    assert ct != sample
    assert decrypt_bytes(ct, nonce, key) == sample

    tampered = bytes([ct[0] ^ 0xFF]) + ct[1:]
    with pytest.raises(Exception):
        decrypt_bytes(tampered, nonce, key)


def test_relay_post_result_redacts_secrets_and_encrypts(tmp_path: Path):
    c = _make_container(
        tmp_path,
        nexus_relay_url="https://relay.example.workers.dev",
        nexus_relay_token="desk-tok-123",
    )
    key = generate_e2ee_key()
    c.secrets.keyring.set_secret("nexus_relay_e2ee_key", key)

    captured = {}

    def _fake_post(url, json=None, headers=None, timeout=None):
        captured["url"] = url
        captured["json"] = json
        return SimpleNamespace(status_code=200, content=b"{}")

    with patch.object(c.relay._http, "post", side_effect=_fake_post):
        c.relay._post_result(
            "cid-1",
            "completed",
            "Done! leaked sk-abcdefghijklmnop1234567890",
            "agy_cli",
            "in_app",
            attachment={"file_id": "f-1", "filename": "report.pdf", "size_bytes": 1234, "enc": True, "nonce": "abc"},
        )

    body = captured["json"]
    assert body["result_enc"] is True
    assert body["result_nonce"]
    assert "sk-abcdefgh" not in body["result_summary"]
    assert body["attachment_file_id"] == "f-1"
    decrypted = decrypt_command(body["result_summary"], body["result_nonce"], key)
    assert "[REDACTED_SECRET]" in decrypted
    assert "sk-abcdefgh" not in decrypted


def test_mobile_queue_enforces_remote_channel_and_blocks_gui(tmp_path: Path):
    c = _make_container(tmp_path)
    assert pre_tool_hook("print_pdf", {"file_path": "a.pdf"}, channel="remote").allowed is False
    assert pre_tool_hook("ui_act", {"action": "hotkey"}, channel="remote").allowed is False
    assert pre_tool_hook("window_manage", {"action": "close"}, channel="remote").allowed is False

    # execute_in_app_command also rejects non-agy GUI actions on remote sources
    res = execute_in_app_command({"kind": "type_text", "text": "hi"}, source="mobile_queue")
    assert res["ok"] is False and res["blocked"] is True

    # delegate_task propagates channel='remote' to pre_tool_hook
    out = delegate_task(c.projects_registry, "antigravity", "run something", dry_run=True, channel="remote")
    assert out["ok"] is True


def test_remote_agy_headless_plan_mode_and_project_allowlist(tmp_path: Path):
    c = _make_container(tmp_path)
    proj_dir = tmp_path / "my_proj"
    proj_dir.mkdir()
    c.projects_registry._entries["demo"] = {
        "display_name": "Demo",
        "kind": "local_project",
        "local_path": str(proj_dir),
        "enabled": True,
    }

    # Unknown project is blocked remotely
    bad = execute_in_app_command(
        {"kind": "agy_task", "prompt": "check", "project": "evil_unknown"},
        source="mobile_queue",
        registry=c.projects_registry,
    )
    assert bad["ok"] is False and bad["blocked"] is True

    # Known enabled project runs headless with --mode plan and --add-dir, redacting stdout secrets
    calls = []

    def _fake_run(args, **kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0, stdout="Summary ok key=sk-secretvalue1234567890", stderr="")

    with patch("app.desktop.app_agent.shutil.which", return_value="agy.exe"), patch(
        "app.desktop.app_agent.subprocess.run", side_effect=_fake_run
    ):
        ok = execute_in_app_command(
            {"kind": "agy_task", "prompt": "summarize README", "project": "demo"},
            source="mobile_queue",
            registry=c.projects_registry,
            allow_remote_edits=False,
            agy_mode="headless_only",
        )

    assert ok["ok"] is True
    assert ok["provider"] == "agy_cli"
    assert ok["mode"] == "plan"
    assert "--mode" in calls[0] and "plan" in calls[0]
    assert "--add-dir" in calls[0] and str(proj_dir) in calls[0]
    assert "[REDACTED_SECRET]" in ok["message"]
    assert "sk-secretvalue" not in ok["message"]


def test_file_finder_allowlist_pdf_magic_and_disambiguation(tmp_path: Path):
    vault_root = tmp_path / "personal"
    docs = vault_root / "documents"
    secrets_dir = vault_root / "secrets"
    docs.mkdir(parents=True)
    secrets_dir.mkdir(parents=True)

    valid_pdf1 = docs / "resume_2026.pdf"
    valid_pdf2 = docs / "resume_final.pdf"
    fake_pdf = docs / "resume_fake.pdf"
    secret_env = docs / ".env"
    secret_pdf = secrets_dir / "resume_secret.pdf"
    exe_file = docs / "resume.exe"

    _write_real_pdf(valid_pdf1)
    _write_real_pdf(valid_pdf2)
    fake_pdf.write_bytes(b"NOT_A_PDF_PAYLOAD")
    secret_env.write_text("SECRET=123", encoding="utf-8")
    _write_real_pdf(secret_pdf)
    exe_file.write_bytes(b"MZfake")

    req = parse_find_send_request("send me my resume pdf")
    assert req and req["kind"] == "find_send" and req["ext_filter"] == ".pdf"
    sel = parse_find_send_request("send #2")
    assert sel == {"kind": "select_index", "index": 2}

    hits = find_shareable_files(
        req["tokens"],
        roots=[docs],
        vault_root=vault_root,
        ext_filter=".pdf",
        limit=5,
    )
    names = {h["filename"] for h in hits}
    assert names == {"resume_2026.pdf", "resume_final.pdf"}
    assert "resume_fake.pdf" not in names
    assert "resume_secret.pdf" not in names


def test_direct_one_time_download_token_and_end_to_end_mobile_route(tmp_path: Path):
    c = _make_container(tmp_path)
    docs = c.vault.root / "documents"
    docs.mkdir(parents=True, exist_ok=True)
    pdf = docs / "alpha_notes.pdf"
    _write_real_pdf(pdf)

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50001))
    try:
        # Patch default_share_roots to strictly point at our tmp docs folder
        with patch("app.mobile.file_finder.default_share_roots", return_value=[docs]):
            resp = client.post("/api/mobile/command", json={"command": "send me alpha_notes pdf"})
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "completed"
        att = body["attachment"]
        assert att and att["filename"] == "alpha_notes.pdf" and att["source"] == "direct"

        # Single-use token succeeds once, then 404 on replay
        dl1 = client.get(att["download_path"])
        assert dl1.status_code == 200 and dl1.content.startswith(b"%PDF-")
        dl2 = client.get(att["download_path"])
        assert dl2.status_code == 404

        # Ephemeral store helper sanity
        st = EphemeralFileTransferStore()
        st.save_choices("relay", [pdf])
        assert st.pick_choice("relay", 1) == pdf
        assert st.pick_choice("relay", 2) is None
    finally:
        app.dependency_overrides.clear()


def test_relay_freshness_gate_holds_stale_agy_command(tmp_path: Path):
    c = _make_container(tmp_path)
    res = c.relay._process_one(
        {
            "id": "stale-agy-1",
            "command_text": "in antigravity run status check",
            "created_at": "2020-01-01T00:00:00Z",
            "expires_at": "2099-01-01T00:00:00Z",
            "device_id": "phone",
        },
        is_start_check=True,
    )
    assert res["status"] == "needs_desktop"


def test_whatsapp_first_pdf_send_and_qr_fallback(tmp_path: Path):
    from app.mobile.file_finder import prepare_file_handoff

    c = _make_container(
        tmp_path,
        nexus_pdf_delivery_mode="whatsapp_first",
        nexus_whatsapp_self_chat="Message yourself",
    )
    docs = c.vault.root / "documents"
    docs.mkdir(parents=True, exist_ok=True)
    pdf = docs / "lab_report.pdf"
    _write_real_pdf(pdf)

    # 1. WhatsApp logged in -> delivers via WhatsApp self-chat, zero R2 / token needed
    wa_calls = []

    def _wa_ok(path, *, self_chat_query="Message yourself", caption="", timeout_ms=20000):
        wa_calls.append((Path(path).name, self_chat_query))
        return {"ok": True, "status": "sent_whatsapp", "filename": Path(path).name, "chat": self_chat_query}

    with patch.object(c.browser_engine, "send_whatsapp_document", side_effect=_wa_ok):
        out = prepare_file_handoff(c, pdf, source="mobile")
    assert out["ok"] is True
    assert out["delivery"] == "whatsapp_web"
    assert wa_calls == [("lab_report.pdf", "Message yourself")]
    assert "attachment" not in out

    # 2. WhatsApp QR expired -> falls back cleanly to Direct HTTPS token
    with patch.object(
        c.browser_engine,
        "send_whatsapp_document",
        return_value={"ok": False, "status": "waiting_login", "error": "QR required"},
    ):
        fb = prepare_file_handoff(c, pdf, source="mobile")
    assert fb["ok"] is True
    assert fb["delivery"] == "direct_https"
    assert "waiting_login" in fb["reply"]
    assert fb["attachment"]["filename"] == "lab_report.pdf"


def test_agy_ui_first_types_enter_and_falls_back_when_locked(tmp_path: Path):
    c = _make_container(tmp_path, nexus_remote_agy_mode="ui_first")
    proj_dir = tmp_path / "sample_repo"
    proj_dir.mkdir()
    c.projects_registry._entries["sample"] = {
        "display_name": "Sample",
        "kind": "local_project",
        "local_path": str(proj_dir),
        "enabled": True,
    }

    typed = []
    keys = []

    # 1. Unlocked desktop -> finds matching project window, focuses, types prompt, presses Enter
    with patch("app.desktop.app_agent._is_windows_locked", return_value=False), patch(
        "app.desktop.app_agent._find_antigravity_window_for_project", return_value=12345
    ), patch("app.desktop.app_agent._focus_hwnd", return_value=True), patch(
        "app.desktop.win_input.send_unicode_text",
        side_effect=lambda txt, expected_hwnd=None: (typed.append((txt, expected_hwnd)) or len(txt)),
    ), patch(
        "app.desktop.win_input.send_hotkey",
        side_effect=lambda hk, expected_hwnd=None: keys.append((hk, expected_hwnd)),
    ):
        res_ui = execute_in_app_command(
            {"kind": "agy_task", "prompt": "check status", "project": "sample"},
            source="mobile_queue",
            registry=c.projects_registry,
            agy_mode="ui_first",
        )
    assert res_ui["ok"] is True
    assert res_ui["provider"] == "antigravity_ui"
    assert typed == [("check status", 12345)]
    assert keys == [(["ctrl", "l"], 12345), (["enter"], 12345)]

    # 2. Locked desktop -> falls back cleanly to headless agy.exe --mode plan
    with patch("app.desktop.app_agent._is_windows_locked", return_value=True), patch(
        "app.desktop.app_agent.shutil.which", return_value="agy.exe"
    ), patch(
        "app.desktop.app_agent.subprocess.run",
        return_value=SimpleNamespace(returncode=0, stdout="headless ok", stderr=""),
    ):
        res_hd = execute_in_app_command(
            {"kind": "agy_task", "prompt": "check status", "project": "sample"},
            source="mobile_queue",
            registry=c.projects_registry,
            agy_mode="ui_first",
        )
    assert res_hd["ok"] is True
    assert res_hd["provider"] == "agy_cli"
    assert "PC locked -> headless fallback" in res_hd["message"]
