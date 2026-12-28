from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from app.agent.browser_engine import BrowserEngine
from app.core.vault import VaultManager
from app.desktop.app_agent import execute_in_app_command, parse_in_app_command


def test_universal_media_parser_all_websites():
    # Non-YouTube websites route to play_media_on_page (stay on the site!)
    c1 = parse_in_app_command("Play this lo-fi track", active_title="Spotify - Web Player - Google Chrome")
    assert c1 is not None and c1["kind"] == "play_media_on_page" and c1["query"].lower() == "lo-fi"

    c2 = parse_in_app_command("Play that stranger things episode", active_title="Netflix - Google Chrome")
    assert c2 is not None and c2["kind"] == "play_media_on_page" and c2["query"].lower() == "stranger things"

    c3 = parse_in_app_command("Watch the rust tutorial video", active_title="Vimeo - Google Chrome")
    assert c3 is not None and c3["kind"] == "play_media_on_page" and c3["query"].lower() == "rust tutorial"

    c4 = parse_in_app_command("Play the dune movie", active_title="Prime Video - Microsoft Edge")
    assert c4 is not None and c4["kind"] == "play_media_on_page" and c4["query"].lower() == "dune"

    c5 = parse_in_app_command("Listen to the tech talk podcast", active_title="SoundCloud - Google Chrome")
    assert c5 is not None and c5["kind"] == "play_media_on_page" and c5["query"].lower() == "tech talk"

    # YouTube keeps play_youtube_on_page for backward compatibility
    yt = parse_in_app_command("Play this boom boom video", active_title="YouTube - Google Chrome")
    assert yt is not None and yt["kind"] == "play_youtube_on_page" and yt["query"].lower() == "boom boom"

    # Without CDP browser on non-YouTube site, returns honest failure (NEVER hijacks to YouTube search!)
    err = execute_in_app_command(c2, browser_engine=None)
    assert err["ok"] is False and "9222" in err["message"]


def test_universal_media_matcher_clicks_generic_website_card(tmp_path: Path):
    """Real Playwright DOM test proving play_matching_media works on a generic non-YouTube site."""
    from playwright.sync_api import sync_playwright

    eng = BrowserEngine(VaultManager(tmp_path / "personal"))
    html = """
    <html><head><title>MyCourse Stream</title></head><body>
      <article class="card">
        <h3>Intro to Docker</h3>
        <button aria-label="Play Intro to Docker" onclick="window.__played='docker'">Play</button>
      </article>
      <article class="card">
        <h3>Boom Boom Beats</h3>
        <button aria-label="Play Boom Boom Beats" onclick="window.__played='boom'">Play</button>
      </article>
    </body></html>
    """
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content(html)
        try:
            with patch.object(eng, "_with_page", side_effect=lambda fn: fn(browser.contexts[0], page)):
                res = eng.play_matching_media("boom boom")
                assert res["ok"] is True
                assert "boom" in res["title"].lower()
                assert page.evaluate("() => window.__played") == "boom"
        finally:
            browser.close()
