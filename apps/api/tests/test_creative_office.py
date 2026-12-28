from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

from app.agent.tools import _MODEL_MAP
from app.desktop.app_agent import execute_in_app_command, parse_in_app_command
from app.desktop.doc_gen import create_safe_folder, generate_docx, generate_text_file, safe_eval_arithmetic
from app.desktop.image_gen import generate_drawing
from app.live.local_actions import parse_safe_local_action


def test_paint_drawing_prompts_and_png_generation(tmp_path: Path):
    for raw in (
        "open paint and draw a house",
        "open paint and make it draw a circle",
        "draw a smiley face in paint",
        "draw a star",
        "select the brush tool and draw a line",
        "change color to red and draw a heart",
    ):
        a = parse_in_app_command(raw, active_title="Untitled - Paint")
        assert a is not None and a["kind"] == "create_drawing", f"Failed on: {raw} -> {a}"

    with patch("app.desktop.app_agent.shutil.which", return_value=None):
        missing = parse_in_app_command("open paint")
        assert missing is not None and missing["kind"] == "paint_unavailable"
        msg = execute_in_app_command(missing)
        assert msg["ok"] is False and "not installed" in msg["message"].lower()

    from PIL import Image

    for subject, color in (("house", ""), ("circle", "blue"), ("star", ""), ("heart", "red"), ("smiley face", "")):
        res = generate_drawing(subject, color=color, output_dir=tmp_path, open_after=False)
        assert res["ok"] is True
        fp = Path(res["path"])
        assert fp.exists() and fp.stat().st_size > 1000
        with Image.open(fp) as im:
            assert im.size == (800, 600)


def test_word_notepad_no_literal_typing_bug_and_docx_generation(tmp_path: Path):
    # Must generate document/text file — NEVER literally type the instruction string!
    w1 = parse_in_app_command("open word and prepare a document about AI")
    assert w1 is not None and w1["kind"] == "create_document" and w1["topic"] == "AI"

    w2 = parse_in_app_command("open word and write an essay about climate change")
    assert w2 is not None and w2["kind"] == "create_document" and w2["doc_kind"] == "essay"

    w3 = parse_in_app_command("open word and create a resume for a python developer")
    assert w3 is not None and w3["kind"] == "create_document" and w3["doc_kind"] == "resume"

    w4 = parse_in_app_command("open word and draft a project report on NexusOS")
    assert w4 is not None and w4["kind"] == "create_document"

    w5 = parse_in_app_command("prepare a document about machine learning", active_title="Document1 - Word")
    assert w5 is not None and w5["kind"] == "create_document"

    # Literal typing still works cleanly for literal payloads
    wt = parse_in_app_command("open word and type hello world")
    assert wt is not None and wt["kind"] == "type_text" and wt["text"] == "hello world"

    # Notepad poem generates text file instead of typing "a poem about rain"
    np = parse_in_app_command("open notepad and write a poem about rain")
    assert np is not None and np["kind"] == "create_text_file" and np["doc_kind"] == "poem"

    # Real .docx creation + path traversal blocked to basename inside output_dir
    from docx import Document

    res = generate_docx("Artificial Intelligence", doc_kind="report", filename="../evil.docx", output_dir=tmp_path, open_after=False)
    assert res["ok"] is True
    fp = Path(res["path"])
    assert fp.parent == tmp_path.resolve()
    doc = Document(str(fp))
    all_text = "\n".join(p.text for p in doc.paragraphs)
    assert "Artificial Intelligence" in all_text

    # Real .txt creation for Notepad
    txt_res = generate_text_file("rain", doc_kind="poem", output_dir=tmp_path, open_after=False)
    assert txt_res["ok"] is True and Path(txt_res["path"]).exists()


def test_compound_office_calc_folder_snip_slide_save_as(tmp_path: Path):
    # local_actions must NOT swallow compound calculator / explorer tasks
    assert parse_safe_local_action("open calculator and calculate 25 times 4") is None
    assert parse_safe_local_action("open file explorer and create a new folder called reports") is None

    calc = parse_in_app_command("open calculator and calculate 25 times 4")
    assert calc is not None and calc["kind"] == "safe_math"
    m_res = safe_eval_arithmetic(calc["expression"])
    assert m_res["ok"] is True and m_res["result"] == 100
    assert safe_eval_arithmetic("__import__('os').system('echo hi')")["ok"] is False

    fld = parse_in_app_command("open file explorer and create a new folder called reports")
    assert fld is not None and fld["kind"] == "create_folder" and fld["name"] == "reports"
    f_res = create_safe_folder("reports", root_dir=tmp_path, open_after=False)
    assert f_res["ok"] is True and (tmp_path / "reports").is_dir()
    assert create_safe_folder("../escape", root_dir=tmp_path, open_after=False)["ok"] is False

    snip = parse_in_app_command("open snipping tool and take a screenshot")
    assert snip is not None and snip["kind"] == "media" and snip["action"] == "screenshot"

    slide = parse_in_app_command("create a new slide about roadmap", active_title="Presentation1 - PowerPoint")
    assert slide is not None and slide["kind"] == "hotkey" and slide["keys"] == ["ctrl", "m"]

    save_as = parse_in_app_command("save this document as report.docx", active_title="Document1 - Word")
    assert save_as is not None and save_as["kind"] == "save_as" and save_as["filename"] == "report.docx"

    # New agent tools registered
    assert "create_document" in _MODEL_MAP
    assert "create_drawing" in _MODEL_MAP
