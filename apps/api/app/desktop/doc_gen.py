from __future__ import annotations

"""
NEXUS Safe Document, Text, Arithmetic & Folder Helpers (100% Local, Zero Extra Deps).

- `generate_docx()` uses already-installed `python-docx` to create properly formatted
  Word documents strictly inside `personal/documents/generated/`.
- `generate_text_file()` creates plain-text creative/note files for Notepad.
- `safe_eval_arithmetic()` evaluates math expressions using Python `ast` (never `eval()`).
- `create_safe_folder()` creates folders strictly inside `personal/documents/`.
"""

import ast
import json
import operator
import os
import re
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parents[4]
DEFAULT_DOCS_ROOT = REPO_ROOT / "personal" / "documents"
DEFAULT_GENERATED_DIR = DEFAULT_DOCS_ROOT / "generated"

_INVALID_WIN_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')


def _safe_filename(raw_name: str, default_stem: str, ext: str) -> str:
    """Sanitize a filename strictly to a safe single-segment basename (blocks path traversal)."""
    candidate = (raw_name or "").strip().replace("\\", "/").split("/")[-1]
    candidate = _INVALID_WIN_CHARS.sub("_", candidate).strip(" .")
    if candidate.startswith("..") or not candidate:
        candidate = default_stem
    # Strip existing matching extension before re-appending
    ext_norm = ext if ext.startswith(".") else f".{ext}"
    if candidate.lower().endswith(ext_norm.lower()):
        stem = candidate[: -len(ext_norm)].strip(" .")
    elif "." in candidate:
        stem = candidate.rsplit(".", 1)[0].strip(" .")
    else:
        stem = candidate
    stem = re.sub(r"\s+", "_", stem)[:64].strip("._") or default_stem
    return f"{stem}{ext_norm}"


def _resolve_inside_dir(base_dir: Path, filename: str) -> Path:
    base = base_dir.resolve()
    base.mkdir(parents=True, exist_ok=True)
    target = (base / filename).resolve()
    if base not in target.parents:
        raise ValueError("Blocked path outside allowed documents directory.")
    return target


def _fallback_outline(topic: str, doc_kind: str) -> Dict[str, Any]:
    clean_topic = (topic or "Untitled Topic").strip().rstrip(".")
    title = clean_topic[:1].upper() + clean_topic[1:]
    kind = (doc_kind or "document").lower()
    if "resume" in kind:
        return {
            "title": f"Resume — {title}",
            "sections": [
                {"heading": "Professional Summary", "paragraphs": [f"Results-focused professional targeting roles in {clean_topic}. Experienced in delivering clean, reliable work and collaborating across teams."], "bullets": []},
                {"heading": "Core Skills", "paragraphs": [], "bullets": ["Problem Solving & System Design", "Technical Communication", "Project Execution & Delivery", f"Domain Focus: {clean_topic}"]},
                {"heading": "Experience & Projects", "paragraphs": ["Add your key roles, measurable outcomes, and links to repositories or portfolios here."], "bullets": ["Project 1 — Objective, stack, and outcome", "Project 2 — Objective, stack, and outcome"]},
                {"heading": "Education", "paragraphs": ["Degree, Institution, Graduation Year"], "bullets": []},
            ],
        }
    if "cover letter" in kind:
        return {
            "title": f"Cover Letter — {title}",
            "sections": [
                {"heading": "Introduction", "paragraphs": [f"I am writing to express my strong interest in the {clean_topic} opportunity. My background combines practical execution with careful attention to quality."], "bullets": []},
                {"heading": "Relevant Highlights", "paragraphs": ["Across recent projects, I have focused on building maintainable solutions and communicating clearly with stakeholders."], "bullets": ["Delivered reliable end-to-end results on schedule", "Debugged complex issues systematically"]},
                {"heading": "Closing", "paragraphs": ["Thank you for considering my application. I look forward to discussing how I can contribute to your team.", "Sincerely, Owner"], "bullets": []},
            ],
        }
    return {
        "title": title,
        "sections": [
            {"heading": "Overview", "paragraphs": [f"This {kind} introduces {clean_topic}, outlining its purpose, core concepts, and practical impact."], "bullets": []},
            {"heading": "Key Points", "paragraphs": [f"Important dimensions of {clean_topic} to consider:"], "bullets": ["Background and context", "Core principles and current applications", "Benefits, trade-offs, and practical challenges"]},
            {"heading": "Conclusion & Next Steps", "paragraphs": [f"Understanding {clean_topic} provides a clear foundation for deeper research, implementation, and review."], "bullets": []},
        ],
    }


def _draft_outline_with_llm(topic: str, doc_kind: str, llm=None) -> Dict[str, Any]:
    if llm is None:
        return _fallback_outline(topic, doc_kind)
    prompt = (
        f'Create a structured {doc_kind} about: "{topic}".\n'
        "Return ONLY valid JSON matching:\n"
        '{"title":"...","sections":[{"heading":"...","paragraphs":["..."],"bullets":["..."]}]}'
    )
    try:
        fast_fn = getattr(llm, "generate_fast_json", None)
        raw = fast_fn(prompt=prompt, system_prompt="Output strict JSON only. No markdown.") if callable(fast_fn) else None
        if raw:
            start = raw.find("{")
            end = raw.rfind("}")
            if start != -1 and end > start:
                parsed = json.loads(raw[start : end + 1])
                if isinstance(parsed, dict) and parsed.get("title") and isinstance(parsed.get("sections"), list) and parsed["sections"]:
                    return parsed
    except Exception:
        pass
    return _fallback_outline(topic, doc_kind)


def generate_docx(
    topic: str,
    *,
    doc_kind: str = "document",
    filename: str = "",
    llm=None,
    output_dir: Optional[Path] = None,
    open_after: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate a formatted `.docx` file inside `personal/documents/generated/`."""
    from docx import Document  # type: ignore

    target_dir = Path(output_dir) if output_dir else DEFAULT_GENERATED_DIR
    raw_stem = re.sub(r"[^a-zA-Z0-9 _-]+", "", topic or doc_kind).strip() or f"{doc_kind}_{int(time.time())}"
    safe_name = _safe_filename(filename or raw_stem[:40], f"{doc_kind}_{int(time.time())}", ".docx")
    out_path = _resolve_inside_dir(target_dir, safe_name)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "provider": "doc_gen",
            "path": str(out_path),
            "filename": safe_name,
            "message": f"Would create Word {doc_kind} '{safe_name}' about '{topic}'.",
        }

    outline = _draft_outline_with_llm(topic, doc_kind, llm=llm)
    doc = Document()
    doc.add_heading(str(outline.get("title") or topic), level=0)
    for sec in outline.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        heading = str(sec.get("heading") or "").strip()
        if heading:
            doc.add_heading(heading, level=1)
        for p in sec.get("paragraphs") or []:
            txt = str(p).strip()
            if txt:
                doc.add_paragraph(txt)
        for b in sec.get("bullets") or []:
            txt = str(b).strip()
            if txt:
                doc.add_paragraph(txt, style="List Bullet")

    doc.save(str(out_path))
    opened = False
    if open_after and sys.platform == "win32":
        try:
            os.startfile(str(out_path))  # type: ignore[attr-defined]
            opened = True
        except Exception:
            pass
    return {
        "ok": True,
        "provider": "doc_gen",
        "path": str(out_path),
        "filename": safe_name,
        "opened": opened,
        "message": f"Created Word {doc_kind} '{safe_name}'{' and opened it' if opened else ''} at {out_path}.",
    }


def generate_text_file(
    topic: str,
    *,
    doc_kind: str = "note",
    filename: str = "",
    llm=None,
    output_dir: Optional[Path] = None,
    open_after: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Generate a plain-text creative file (poem/story/note) and optionally open in Notepad."""
    target_dir = Path(output_dir) if output_dir else DEFAULT_GENERATED_DIR
    raw_stem = re.sub(r"[^a-zA-Z0-9 _-]+", "", topic or doc_kind).strip() or f"{doc_kind}_{int(time.time())}"
    safe_name = _safe_filename(filename or raw_stem[:40], f"{doc_kind}_{int(time.time())}", ".txt")
    out_path = _resolve_inside_dir(target_dir, safe_name)

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "provider": "doc_gen",
            "path": str(out_path),
            "filename": safe_name,
            "message": f"Would create text {doc_kind} '{safe_name}' about '{topic}'.",
        }

    content = ""
    if llm is not None:
        try:
            res = llm.generate(
                prompt=f"Write a concise {doc_kind} about {topic}.",
                system_prompt="Return only the final text without commentary.",
                fallback_text="",
            )
            txt = str((res or {}).get("text") or "").strip()
            if txt and (res or {}).get("provider") not in {"offline", "gemini_error", "gemini_unavailable"}:
                content = txt
        except Exception:
            pass
    if not content:
        outline = _fallback_outline(topic, doc_kind)
        lines: List[str] = [str(outline["title"]), "=" * min(60, len(str(outline["title"]))), ""]
        for sec in outline["sections"]:
            lines.append(str(sec.get("heading") or ""))
            for p in sec.get("paragraphs") or []:
                lines.append(str(p))
            for b in sec.get("bullets") or []:
                lines.append(f"- {b}")
            lines.append("")
        content = "\n".join(lines).strip() + "\n"

    out_path.write_text(content, encoding="utf-8")
    opened = False
    if open_after and sys.platform == "win32":
        try:
            import subprocess

            subprocess.Popen(["notepad.exe", str(out_path)], close_fds=True)
            opened = True
        except Exception:
            pass
    return {
        "ok": True,
        "provider": "doc_gen",
        "path": str(out_path),
        "filename": safe_name,
        "opened": opened,
        "message": f"Created '{safe_name}'{' and opened it in Notepad' if opened else ''} at {out_path}.",
    }


_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return float(node.value)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _eval_node(node.left)
        right = _eval_node(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise ValueError("Exponent too large.")
        return _BIN_OPS[type(node.op)](left, right)
    raise ValueError("Unsupported expression.")


def safe_eval_arithmetic(expr_text: str) -> Dict[str, Any]:
    """Safely evaluate natural-language or symbolic arithmetic without `eval()`."""
    norm = (expr_text or "").strip().lower()
    for word, sym in (
        ("multiplied by", "*"),
        ("times", "*"),
        ("divided by", "/"),
        ("over", "/"),
        ("plus", "+"),
        ("minus", "-"),
        ("x", "*"),
    ):
        norm = re.sub(rf"\b{re.escape(word)}\b", f" {sym} ", norm)
    norm = re.sub(r"[^0-9+\-*/().%\s]", "", norm).strip()
    if not norm:
        return {"ok": False, "error": f"Could not parse math expression from '{expr_text}'."}
    try:
        tree = ast.parse(norm, mode="eval")
        val = _eval_node(tree)
        formatted = int(val) if val.is_integer() else round(val, 6)
        return {"ok": True, "provider": "safe_math", "expression": norm, "result": formatted, "message": f"{norm} = {formatted}"}
    except Exception as exc:
        return {"ok": False, "error": f"Invalid math expression: {exc}"}


def create_safe_folder(
    folder_name: str,
    *,
    root_dir: Optional[Path] = None,
    open_after: bool = True,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Create a folder strictly inside `personal/documents/` (never system folders)."""
    clean_name = (folder_name or "").strip().replace("\\", "/").split("/")[-1]
    clean_name = _INVALID_WIN_CHARS.sub("_", clean_name).strip(" .")
    if not clean_name or clean_name in {".", ".."} or ".." in folder_name:
        return {"ok": False, "blocked": True, "error": f"Invalid folder name '{folder_name}'."}
    base = (Path(root_dir) if root_dir else DEFAULT_DOCS_ROOT).resolve()
    base.mkdir(parents=True, exist_ok=True)
    target = (base / clean_name).resolve()
    if base not in target.parents:
        return {"ok": False, "blocked": True, "error": "Folder path outside allowed documents directory."}
    if dry_run:
        return {"ok": True, "dry_run": True, "provider": "safe_fs", "path": str(target), "message": f"Would create folder '{clean_name}' in {base}."}
    target.mkdir(parents=True, exist_ok=True)
    opened = False
    if open_after and sys.platform == "win32":
        try:
            import subprocess

            subprocess.Popen(["explorer.exe", str(target)], close_fds=True)
            opened = True
        except Exception:
            pass
    return {
        "ok": True,
        "provider": "safe_fs",
        "path": str(target),
        "opened": opened,
        "message": f"Created folder '{clean_name}' at {target}.",
    }
