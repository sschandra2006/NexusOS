from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.deps import AppContainer, get_container, get_session
from app.main import app
from app.mobile.crypto_e2ee import decrypt_command, encrypt_command, generate_e2ee_key
from app.mobile.discovery import NexusMdnsAdvertiser, PairingCodeManager


def test_pairing_code_single_use_and_lockout():
    mgr = PairingCodeManager(ttl_sec=60.0, max_attempts=3)
    issued = mgr.issue()
    code = issued["code"]
    assert len(code) == 6 and code.isdigit() and mgr.has_active_code()

    # Valid code works once and is consumed atomically
    assert mgr.exchange(code) is True
    assert mgr.exchange(code) is False

    # 3 wrong attempts lock out the code
    issued2 = mgr.issue()
    assert mgr.exchange("000000" if issued2["code"] != "000000" else "111111") is False
    assert mgr.exchange("000000" if issued2["code"] != "000000" else "111111") is False
    assert mgr.exchange("000000" if issued2["code"] != "000000" else "111111") is False
    assert mgr.exchange(issued2["code"]) is False


def test_aes_256_gcm_e2ee_roundtrip_and_tamper():
    key = generate_e2ee_key()
    ct, nonce = encrypt_command("Open Notepad safely", key)
    assert ct != "Open Notepad safely"
    assert decrypt_command(ct, nonce, key) == "Open Notepad safely"

    # Tampered ciphertext must fail authentication
    bad_ct = ("A" if ct[0] != "A" else "B") + ct[1:]
    with pytest.raises(Exception):
        decrypt_command(bad_ct, nonce, key)

    # Wrong key must fail
    with pytest.raises(Exception):
        decrypt_command(ct, nonce, generate_e2ee_key())


def test_pair_info_exchange_and_e2ee_relay_sync(tmp_path: Path):
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
            nexus_remote_token="secret-remote-tok-12345",
            nexus_mdns_enabled=False,
        )
    )

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    client = TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))
    remote_client = TestClient(app, base_url="http://127.0.0.1:8000", client=("203.0.113.10", 50000))
    try:
        # mDNS advertiser never raises and never leaks tokens
        adv = NexusMdnsAdvertiser(port=8000, fingerprint="abc123def456", has_relay=True, enabled=False)
        assert adv.status()["fingerprint"] == "abc123def456"

        # Non-loopback callers MUST NOT issue pairing codes or rotate E2EE keys
        assert remote_client.post("/api/mobile/pair/code").status_code in {401, 403}
        assert remote_client.post("/api/mobile/relay/e2ee/rotate").status_code in {401, 403}

        info = client.get("/api/mobile/pair-info")
        assert info.status_code == 200
        body = info.json()
        assert "secret-remote-tok-12345" not in str(body)
        assert "qr_payload" in body and body["qr_payload"]["fingerprint"]

        rot = client.post("/api/mobile/relay/e2ee/rotate")
        assert rot.status_code == 200 and rot.json()["e2ee_configured"] is True
        key = c.secrets.keyring.get_secret("nexus_relay_e2ee_key")
        assert key

        issued = client.post("/api/mobile/pair/code")
        assert issued.status_code == 200
        code = issued.json()["code"]

        ex = client.post("/api/mobile/pair/exchange", json={"code": code})
        assert ex.status_code == 200
        ex_body = ex.json()
        assert ex_body["remote_token"] == "secret-remote-tok-12345"
        assert ex_body["e2ee_key"] == key

        # Reuse fails cleanly
        assert client.post("/api/mobile/pair/exchange", json={"code": code}).status_code == 401

        # Encrypted command processed cleanly through relay_sync._process_one
        ct, nonce = encrypt_command("Give me a quick status check", key)
        res_ok = c.relay._process_one(
            {"id": "enc-1", "command_text": ct, "payload_enc": 1, "nonce": nonce, "device_id": "test-phone"},
            is_start_check=False,
        )
        assert res_ok["status"] not in {"failed"}

        # Tampered encrypted command fails safely
        res_bad = c.relay._process_one(
            {"id": "enc-2", "command_text": ct[:-2] + "AA", "payload_enc": 1, "nonce": nonce, "device_id": "test-phone"},
            is_start_check=False,
        )
        assert res_bad["status"] == "failed" and res_bad["reason"] == "e2ee_auth_failed"
    finally:
        app.dependency_overrides.clear()
