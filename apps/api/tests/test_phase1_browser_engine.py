from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

from app.agent.browser_engine import BrowserEngine, _validate_http_url, parse_aria_snapshot_with_refs
from app.core.vault import VaultManager


def test_parse_aria_snapshot_assigns_refs_and_truncates():
    sample = (
        '- heading "Google" [level=1]\n'
        '- searchbox "Search"\n'
        '- button "Google Search"\n'
        '- link "About"\n'
        '- paragraph: Some description\n'
    )
    text, refs = parse_aria_snapshot_with_refs(sample, max_refs=10, max_chars=200)
    assert "[e1] searchbox \"Search\"" in text
    assert "[e2] button \"Google Search\"" in text
    assert "[e3] link \"About\"" in text
    assert refs["e1"] == {"role": "searchbox", "name": "Search"}
    assert refs["e2"] == {"role": "button", "name": "Google Search"}


def test_validate_http_url_blocks_dangerous_schemes():
    assert _validate_http_url("https://example.com") == "https://example.com"
    assert _validate_http_url("github.com") == "https://github.com"
    for bad in ("file:///etc/passwd", "javascript:alert(1)", "ftp://example.com"):
        try:
            _validate_http_url(bad)
            assert False, f"Expected block for {bad}"
        except ValueError:
            pass


def test_browser_engine_aria_snapshot_fill_click_and_password_block(tmp_path: Path):
    vault = VaultManager(tmp_path / "personal")
    eng = BrowserEngine(vault, cdp_port=9999)

    html = (
        "<html><body>"
        "<h1>NEXUS Test Page</h1>"
        "<input type='search' aria-label='Query' id='q' />"
        "<button onclick=\"document.getElementById('out').innerText='OK:' + document.getElementById('q').value\">Go</button>"
        "<div id='out'>WAIT</div>"
        "<input type='password' aria-label='Secret' id='pw' />"
        "<script>window.__ignored='nope'</script>"
        "</body></html>"
    )
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(html)

        raw_aria = page.locator("body").aria_snapshot(mode="ai", timeout=5000)
        snap_text, refs = parse_aria_snapshot_with_refs(raw_aria)
        eng._refs = refs
        assert refs, f"Expected refs from ARIA snapshot: {raw_aria}"

        q_ref = next(k for k, v in refs.items() if "query" in v["name"].lower())
        btn_ref = next(k for k, v in refs.items() if v["role"] == "button" and "go" in v["name"].lower())
        pw_ref = next(k for k, v in refs.items() if "secret" in v["name"].lower())

        # Password field must be blocked by safety check
        pw_loc = page.get_by_role(refs[pw_ref]["role"], name=refs[pw_ref]["name"]).first
        guard = eng._check_password_or_pause(page, pw_loc)
        assert guard is not None and guard.get("blocked") is True

        # Fill + click via ARIA refs works cleanly
        page.get_by_role(refs[q_ref]["role"], name=refs[q_ref]["name"]).first.fill("blackmythwukong")
        page.get_by_role(refs[btn_ref]["role"], name=refs[btn_ref]["name"]).first.click()
        assert page.locator("#out").inner_text() == "OK:blackmythwukong"

        # Text extraction excludes script content
        txt = page.evaluate(
            "() => { const c = document.body.cloneNode(true); c.querySelectorAll('script,style').forEach(n=>n.remove()); return c.innerText; }"
        )
        assert "NEXUS Test Page" in txt
        assert "__ignored" not in txt
        browser.close()
