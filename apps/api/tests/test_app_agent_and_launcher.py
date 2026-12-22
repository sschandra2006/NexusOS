from __future__ import annotations

import sys
from app.desktop.app_agent import execute_in_app_command, parse_in_app_command
from app.live.local_actions import discover_start_menu_apps, execute_safe_local_action, parse_safe_local_action


def test_antigravity_app_launches_desktop_not_chrome():
    apps = discover_start_menu_apps()
    if sys.platform == "win32" and "antigravity" in apps:
        res = parse_safe_local_action("I mean open antigravity app in this desktop.")
        assert res is not None
        assert res["kind"] == "open_desktop_app"
        assert "Antigravity" in res["label"]
        assert res["shortcut_path"].lower().endswith(".lnk")
        dry = execute_safe_local_action(res, dry_run=True)
        assert dry["dry_run"] is True

    # Explicit website request still goes to Chrome
    web = parse_safe_local_action("open antigravity website in chrome")
    assert web is not None and web["kind"] == "open_url"
    assert web["url"] == "https://antigravity.google.com"


def test_in_app_command_parsing_and_dry_run():
    a1 = parse_in_app_command("in antigravity run pytest")
    assert a1 is not None and a1["kind"] == "agy_task" and "pytest" in a1["prompt"]

    a2 = parse_in_app_command("in notepad type hello founder labs")
    assert a2 is not None and a2["kind"] == "type_text" and a2["target"] == "notepad"
    assert a2["text"] == "hello founder labs"
    assert execute_in_app_command(a2, dry_run=True)["ok"] is True

    a3 = parse_in_app_command("click Save button")
    assert a3 is not None and a3["kind"] == "uia_click" and a3["label"] == "Save"

    a4 = parse_in_app_command("press ctrl+s")
    assert a4 is not None and a4["kind"] == "hotkey" and a4["keys"] == ["ctrl", "s"]

    a5 = parse_in_app_command("list buttons")
    assert a5 is not None and a5["kind"] == "uia_inspect"

    a6 = parse_in_app_command("scroll down")
    assert a6 is not None and a6["kind"] == "scroll" and a6["delta"] < 0
