from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.core.config import REPO_ROOT, Settings
from app.deps import AppContainer, get_container, get_session
from app.main import app
from app.mobile.relay_sync import validate_shareable_file
from app.rag.cyber_corpus import CyberCorpusStore


def _make_client(tmp_path: Path):
    c = AppContainer(
        Settings(
            nexus_data_dir=str(tmp_path / "personal"),
            nexus_use_keyring=False,
            nexus_scheduler_enabled=False,
        )
    )
    seed_path = REPO_ROOT / "apps" / "api" / "app" / "rag" / "data" / "cyber_seed.json"
    entries = json.loads(seed_path.read_text(encoding="utf-8"))
    c.cyber_corpus.upsert_entries(entries)

    def _override_session():
        yield from c.db_session()

    app.dependency_overrides[get_container] = lambda: c
    app.dependency_overrides[get_session] = _override_session
    return c, TestClient(app, base_url="http://127.0.0.1:8000", client=("127.0.0.1", 50000))


def test_cyber_corpus_fts5_bm25_and_ctf_categories(tmp_path: Path):
    db = tmp_path / "cyber_corpus.db"
    store = CyberCorpusStore(db)
    seed = json.loads((REPO_ROOT / "apps" / "api" / "app" / "rag" / "data" / "cyber_seed.json").read_text(encoding="utf-8"))
    n = store.upsert_entries(seed)
    assert n >= 40

    stats = store.stats()
    assert stats["total_entries"] == n
    assert "owasp" in stats["categories"] and "ctf_forensics" in stats["categories"]

    xss_hits = store.search("CWE-79 innerHTML XSS mitigation")
    assert xss_hits and xss_hits[0]["citation"] == "[CWE-79]"

    pcap_hits = store.search("wireshark tshark dns flag", category="ctf_forensics")
    assert pcap_hits and "tshark" in pcap_hits[0]["content"].lower()

    # Special characters must never crash FTS5 MATCH
    safe_hits = store.search('"; DROP TABLE entries; -- (((foo)))')
    assert isinstance(safe_hits, list)


def test_mobile_zero_mcp_search_and_ssrf_block(tmp_path: Path):
    _c, client = _make_client(tmp_path)
    try:
        st = client.get("/api/mobile/corpus/stats")
        assert st.status_code == 200
        assert st.json()["mode"] == "local_sqlite_fts5_zero_mcp"
        assert st.json()["total_entries"] >= 40

        res = client.get("/api/mobile/search", params={"q": "JWT alg none validation", "limit": 3})
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True and body["count"] >= 1
        assert any("JWT" in r["title"] for r in body["results"])

        # SSRF blocks: http://, localhost, loopback IP, metadata IP
        for bad_url in (
            "http://example.com/docs",
            "https://localhost/admin",
            "https://127.0.0.1/secret",
            "https://169.254.169.254/latest/meta-data/",
            "https://metadata.google.internal/",
        ):
            r = client.post("/api/mobile/search", json={"query": "ssrf", "fetch_url": bad_url})
            assert r.status_code == 400, f"Expected 400 for {bad_url}, got {r.status_code}"

        # Public HTTPS fetch wraps output in <untrusted_data>
        fake_addr = [(2, 1, 6, "", ("93.184.216.34", 0))]
        with patch("app.routers.mobile_router.socket.getaddrinfo", return_value=fake_addr), patch(
            "app.browser.blood_client.BloodBrowserClient.fetch_public",
            return_value={"ok": True, "engine": "blood_browser", "url": "https://example.com", "text": "Reference text."},
        ):
            r = client.post("/api/mobile/search", json={"query": "owasp", "fetch_url": "https://example.com"})
            assert r.status_code == 200
            wf = r.json()["web_fetch"]
            assert wf["ok"] is True and wf["engine"] == "blood_browser"
            assert "<untrusted_data" in wf["untrusted_content"]
    finally:
        app.dependency_overrides.clear()


def test_relay_file_validation_blocks_secrets_and_exes(tmp_path: Path):
    vault_root = tmp_path / "personal"
    secrets_dir = vault_root / "secrets"
    secrets_dir.mkdir(parents=True)

    sec_file = secrets_dir / "notes.pdf"
    sec_file.write_bytes(b"%PDF-1.4 fake")
    ok, reason, _ = validate_shareable_file(sec_file, vault_root=vault_root)
    assert ok is False and "secrets" in reason.lower()

    exe_file = tmp_path / "tool.exe"
    exe_file.write_bytes(b"MZ fake")
    ok, _, _ = validate_shareable_file(exe_file, vault_root=vault_root)
    assert ok is False

    env_file = tmp_path / ".env.local"
    env_file.write_text("KEY=123", encoding="utf-8")
    ok, _, _ = validate_shareable_file(env_file, vault_root=vault_root)
    assert ok is False

    safe_pdf = tmp_path / "lab_report.pdf"
    safe_pdf.write_bytes(b"%PDF-1.4 clean report")
    ok, reason, resolved = validate_shareable_file(safe_pdf, vault_root=vault_root)
    assert ok is True and resolved == safe_pdf.resolve()
