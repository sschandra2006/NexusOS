from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from app.agent.desktop_engine import DesktopUIEngine, serialize_uia_controls
from app.core.vault import VaultManager
from app.desktop.app_agent import parse_in_app_command


def test_serialize_uia_controls_dedupes_and_filters():
    raw = [
        ("Button", "Save", object()),
        ("Button", "Save", object()),  # duplicate
        ("Text", "Decorative label", object()),  # filtered non-interactive
        ("Edit", "", object()),  # Edit allowed without label
        ("Button", "", object()),  # Empty button skipped
        ("TabItem", "File", object()),
    ]
    txt, refs = serialize_uia_controls(raw, max_elements=10)
    assert len(refs) == 3
    assert '[u1] Button "Save"' in txt
    assert "[u2] Edit" in txt
    assert '[u3] TabItem "File"' in txt


def test_desktop_engine_datetime_media_and_safety(tmp_path: Path):
    eng = DesktopUIEngine(VaultManager(tmp_path / "personal"))
    dt = eng.get_datetime()
    assert dt["ok"] is True and "It is " in dt["message"]

    bad_media = eng.system_media("format_drive")
    assert bad_media["ok"] is False

    # Close refuses protected window title
    with patch("app.agent.desktop_engine._find_window_by_keyword", return_value=123), patch(
        "app.agent.desktop_engine.is_hwnd_elevated", return_value=False
    ), patch("ctypes.windll.user32.GetWindowTextLengthW", return_value=12), patch(
        "ctypes.windll.user32.GetWindowTextW",
        side_effect=lambda _h, buf, _n: setattr(buf, "value", "Task Manager"),
    ):
        res = eng.window_manage("close", title_query="task")
    assert res["ok"] is False and res.get("blocked") is True


def test_ui_act_blocks_password_controls_and_unsafe_hotkeys(tmp_path: Path):
    eng = DesktopUIEngine(VaultManager(tmp_path / "personal"))
    eng._refs = {"u1": {"control_type": "Edit", "name": "Password Box", "ctrl": object()}}
    with patch("app.agent.desktop_engine.is_hwnd_elevated", return_value=False):
        r1 = eng.ui_act("type_text", ref="u1", text="secret", hwnd=123)
        assert r1["ok"] is False and r1.get("blocked") is True
        r2 = eng.ui_act("hotkey", keys=["alt", "f4"], hwnd=123)
        assert r2["ok"] is False and r2.get("blocked") is True
