from __future__ import annotations

r"""
L5 Safe PDF Print Tool (strict %PDF- validation + safe Ctrl+P or portable SumatraPDF spooler).

Features:
- Strict `%PDF-` magic-header + size + optional `pypdf` page-count validation (blocks fake PDFs,
  empty files, and executable payloads renamed to `.pdf`).
- Default mode `ctrl_p`: opens PDF safely and opens Ctrl+P dialog for human confirmation.
- Optional mode `spooler`: silent background print via `SumatraPDF.exe` (auto-detected via
  `NEXUS_SUMATRA_BIN` env var, bundled `vendor/sumatra/SumatraPDF.exe`, or `PATH`) ONLY when
  `user_confirmed_printer=True`.
- Supports `dry_run=True` for safe testing and unit tests.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

from app.core.config import REPO_ROOT
from app.core.hooks import sha256_file

BUNDLED_SUMATRA = REPO_ROOT / "vendor" / "sumatra" / "SumatraPDF.exe"


def validate_pdf_file(file_path: Path, *, max_mb: float = 25.0, max_pages: int = 15) -> Tuple[bool, int, str]:
    """Validate a PDF via magic header (%PDF-), file size, and optional pypdf page count."""
    if not file_path.exists() or not file_path.is_file():
        return False, 0, f"File not found: {file_path}"
    if file_path.suffix.lower() != ".pdf":
        return False, 0, f"Refusing non-PDF file extension: '{file_path.suffix}'"
    size = file_path.stat().st_size
    if size == 0:
        return False, 0, "PDF file is empty (0 bytes)."
    if size > int(max_mb * 1024 * 1024):
        return False, 0, f"PDF exceeds max allowed size ({round(size / (1024*1024), 2)} MB > {max_mb} MB)."
    try:
        with file_path.open("rb") as fh:
            header = fh.read(5)
        if header != b"%PDF-":
            return False, 0, "Invalid PDF magic header (expected '%PDF-'). File rejected."
    except Exception as exc:
        return False, 0, f"Could not read PDF header: {exc}"

    pages = 1
    try:
        from pypdf import PdfReader  # type: ignore

        reader = PdfReader(str(file_path))
        pages = len(reader.pages)
        if pages <= 0:
            return False, 0, "PDF contains 0 pages."
        if max_pages > 0 and pages > max_pages:
            return False, pages, f"PDF has {pages} pages (exceeds safety cap of {max_pages} pages)."
    except ImportError:
        pages = -1  # header validated; pypdf optional
    except Exception as exc:
        return False, 0, f"PDF structure invalid/corrupt: {exc}"

    return True, pages, "PDF is valid."


def find_sumatra_pdf() -> Optional[Path]:
    env_bin = (os.environ.get("NEXUS_SUMATRA_BIN") or "").strip()
    if env_bin and Path(env_bin).exists():
        return Path(env_bin)
    if BUNDLED_SUMATRA.exists():
        return BUNDLED_SUMATRA
    found = shutil.which("SumatraPDF") or shutil.which("SumatraPDF.exe")
    return Path(found) if found else None


def print_pdf(
    file_path: str | Path,
    *,
    method: str = "ctrl_p",
    copies: int = 1,
    max_pages: int = 15,
    max_mb: float = 25.0,
    user_confirmed_printer: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    """Validate and print a PDF safely (`ctrl_p` confirm default or opt-in silent `spooler`)."""
    p = Path(file_path)
    ok, pages, msg = validate_pdf_file(p, max_mb=max_mb, max_pages=max_pages)
    if not ok:
        return {"ok": False, "blocked": True, "error": msg, "file": str(p)}

    copies = max(1, min(5, int(copies or 1)))
    digest = sha256_file(p)
    chosen = (method or "ctrl_p").strip().lower()

    if chosen == "spooler" and not user_confirmed_printer and not dry_run:
        return {
            "ok": False,
            "requires_confirm": True,
            "sha256": digest,
            "pages": pages,
            "error": "Silent spooler printing requires user_confirmed_printer=True.",
        }

    if dry_run:
        return {
            "ok": True,
            "dry_run": True,
            "method": chosen,
            "file": str(p),
            "pages": pages,
            "copies": copies,
            "sha256": digest,
            "message": f"[dry-run] Validated PDF ({pages if pages > 0 else '?'} pages) — ready to print via '{chosen}' ({copies} copy).",
        }

    if chosen == "spooler":
        sumatra = find_sumatra_pdf()
        if sumatra is not None:
            cmd = [str(sumatra), "-print-to-default", "-silent", "-print-settings", f"{copies}x", str(p)]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
            if res.returncode == 0:
                return {"ok": True, "method": "sumatra_spooler", "file": str(p), "pages": pages, "copies": copies, "sha256": digest, "message": f"Sent {p.name} ({copies}x) to default printer via SumatraPDF."}
            return {"ok": False, "method": "sumatra_spooler", "error": (res.stderr or f"SumatraPDF exited {res.returncode}")[:240]}
        if sys.platform == "win32":
            try:
                import win32api  # type: ignore

                win32api.ShellExecute(0, "print", str(p), None, ".", 0)
                return {"ok": True, "method": "win32_print", "file": str(p), "pages": pages, "copies": copies, "sha256": digest, "message": f"Sent {p.name} to default Windows printer."}
            except Exception as exc:
                return {"ok": False, "method": "win32_print", "error": f"Windows print spooler failed: {exc}"}
        return {"ok": False, "error": "Silent spooler requires SumatraPDF or Windows pywin32."}

    # Safe default: open PDF and trigger Ctrl+P print dialog so user confirms physical printer
    if sys.platform == "win32":
        import os
        import time

        os.startfile(str(p))  # type: ignore[attr-defined]
        time.sleep(0.8)
        try:
            import ctypes
            from app.desktop.win_input import send_hotkey

            hwnd = int(ctypes.windll.user32.GetForegroundWindow())
            if hwnd:
                send_hotkey(["ctrl", "p"], expected_hwnd=hwnd)
        except Exception:
            pass
        return {
            "ok": True,
            "method": "ctrl_p_dialog",
            "requires_confirm": True,
            "file": str(p),
            "pages": pages,
            "copies": copies,
            "sha256": digest,
            "message": f"Opened {p.name} and triggered Ctrl+P print dialog — please confirm printer to print.",
        }
    return {"ok": False, "error": "Ctrl+P dialog is only supported on Windows."}
