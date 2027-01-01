from __future__ import annotations

import subprocess
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from app.agent import obscura_fetcher
from app.agent.tools import dispatch_tool, select_tools_for_command


@pytest.mark.parametrize(
    "bad_url",
    [
        "file:///etc/passwd",
        "http://127.0.0.1:8000/api/health",
        "http://169.254.169.254/latest/meta-data",
        "http://192.168.1.1/",
        "http://10.0.0.5/internal",
        "http://localhost:11434/api/tags",
    ],
)
def test_ssrf_blocks_localhost_private_and_file_urls(bad_url: str):
    res = obscura_fetcher.research_fetch(bad_url)
    assert res["ok"] is False
    assert res["engine"] == "blocked"
    assert res["text"] == ""


def test_obscura_mock_success_and_char_cap(tmp_path: Path):
    fake_exe = tmp_path / "obscura.exe"
    fake_exe.write_bytes(b"MZ")
    long_md = ("# FastAPI Docs\n\n" + "Detailed explanation line. " * 200)
    mock_proc = MagicMock(returncode=0, stdout=long_md, stderr="")
    with patch.object(obscura_fetcher, "validate_public_http_url", return_value="https://example.com/docs"), patch(
        "app.agent.obscura_fetcher.subprocess.run", return_value=mock_proc
    ) as mock_run:
        res = obscura_fetcher.research_fetch("https://example.com/docs", max_chars=2200, obscura_bin=str(fake_exe))
    assert res["ok"] is True
    assert res["engine"] == "obscura"
    assert len(res["text"]) <= 2220
    assert res["fallback_recommended"] is None
    called_cmd = mock_run.call_args[0][0]
    assert "--dump" in called_cmd and "markdown" in called_cmd
    assert "--allow-private-network" not in called_cmd


def test_obscura_thin_spa_recommends_chrome_fallback(tmp_path: Path):
    fake_exe = tmp_path / "obscura.exe"
    fake_exe.write_bytes(b"MZ")
    mock_proc = MagicMock(returncode=0, stdout="Loading...", stderr="")
    with patch.object(obscura_fetcher, "validate_public_http_url", return_value="https://spa.example.com"), patch(
        "app.agent.obscura_fetcher.subprocess.run", return_value=mock_proc
    ):
        res = obscura_fetcher.research_fetch("https://spa.example.com", obscura_bin=str(fake_exe))
    assert res["ok"] is False
    assert res["error"] == "thin_js_spa"
    assert res["fallback_recommended"] == "browser_open"


def test_obscura_timeout_returns_clean_error(tmp_path: Path):
    fake_exe = tmp_path / "obscura.exe"
    fake_exe.write_bytes(b"MZ")
    with patch.object(obscura_fetcher, "validate_public_http_url", return_value="https://slow.example.com"), patch(
        "app.agent.obscura_fetcher.subprocess.run",
        side_effect=subprocess.TimeoutExpired(cmd="obscura", timeout=12),
    ):
        res = obscura_fetcher.research_fetch("https://slow.example.com", timeout_sec=10, obscura_bin=str(fake_exe))
    assert res["ok"] is False
    assert "timeout" in (res["error"] or "").lower()
    assert res["fallback_recommended"] == "browser_open"


def test_missing_obscura_uses_httpx_fallback(tmp_path: Path):
    html = (
        "<html><head><script>evil()</script><style>.a{color:red}</style></head>"
        "<body><h1>Guide</h1><p>" + ("Useful documentation content. " * 10) + "</p></body></html>"
    )
    fake_resp = MagicMock(status_code=200, text=html, headers={})
    fake_resp.raise_for_status.return_value = None
    fake_client = MagicMock()
    fake_client.__enter__.return_value = fake_client
    fake_client.get.return_value = fake_resp

    with patch.object(obscura_fetcher, "locate_obscura_bin", return_value=None), patch.object(
        obscura_fetcher, "validate_public_http_url", return_value="https://docs.example.com"
    ), patch("app.agent.obscura_fetcher.httpx.Client", return_value=fake_client):
        res = obscura_fetcher.research_fetch("https://docs.example.com")
    assert res["ok"] is True
    assert res["engine"] == "httpx_fallback"
    assert "evil()" not in res["text"]
    assert "Useful documentation content." in res["text"]


def test_select_tools_injects_research_fetch_only_for_research_intents():
    r_tools = select_tools_for_command("research fastapi background tasks docs")
    assert "research_fetch" in r_tools
    assert len(r_tools) <= 7

    for cmd in (
        "open notepad",
        "turn up volume",
        "open youtube and play music",
        "run pytest in antigravity",
    ):
        assert "research_fetch" not in select_tools_for_command(cmd), cmd


def test_dispatch_tool_research_fetch_is_read_only_and_redacts():
    blocked = dispatch_tool(
        "research_fetch",
        {"url": "https://example.com/?api_key=gsk_super_secret_123456"},
        browser_engine=MagicMock(),
        desktop_engine=MagicMock(),
    )
    assert blocked["blocked"] is True

    with patch(
        "app.agent.obscura_fetcher.research_fetch",
        return_value={"ok": True, "engine": "obscura", "text": "Key was gsk_super_secret_1234567890", "chars": 34},
    ):
        res = dispatch_tool(
            "research_fetch",
            {"url": "https://example.com/article"},
            browser_engine=MagicMock(),
            desktop_engine=MagicMock(),
        )
    assert res["ok"] is True
    assert "gsk_super_secret_1234567890" not in res["text"]
