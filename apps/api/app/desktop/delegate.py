from __future__ import annotations

"""
L4 Safe Delegation Handoff Executor.

Instead of forcing the 1.5B model to think deeply, generate essays, or troubleshoot,
this module cleanly hands tasks off to the user's audited projects & AI apps:
- `google` -> direct Google search URL (Blood Browser / Chrome)
- `chatgpt` -> open ChatGPT + copy redacted task to clipboard (NEVER auto-pastes secrets!)
- `rea` / `opengen` / `applier` / `content_ai` / `support_ai` -> open/launch project or run dry-run
- `antigravity` -> existing `run_antigravity` bridge
- `print_agent` -> internal safe `print_tool`
"""

import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import quote_plus

from app.core.hooks import pre_prompt_hook, pre_tool_hook, redact_secrets
from app.core.projects_registry import ProjectsRegistry


def _copy_to_clipboard(text: str) -> bool:
    if sys.platform != "win32":
        return False
    try:
        proc = subprocess.Popen(["clip"], stdin=subprocess.PIPE, close_fds=True)
        proc.communicate(input=(text or "").encode("utf-16-le"), timeout=3)
        return proc.returncode == 0
    except Exception:
        return False


def delegate_task(
    registry: ProjectsRegistry,
    target: str,
    task: str,
    *,
    dry_run: bool = False,
    browser_engine=None,
    channel: str = "local",
    allow_remote_edits: bool = False,
    agy_mode: str = "ui_first",
    timeout_sec: int = 180,
) -> Dict[str, Any]:
    """Route a task cleanly to an audited registered target (zero secret leaks)."""
    spec = registry.get(target)
    if spec is None:
        available = [t["id"] for t in registry.list_targets() if t["enabled"]]
        return {
            "ok": False,
            "target": target,
            "error": f"Unknown or disabled delegate target '{target}'. Available: {', '.join(available)}",
        }

    # Hard L2 safety gate even when delegate_task() is called directly outside dispatcher
    chk = pre_tool_hook("delegate", {"target": target, "task": task}, channel=channel)
    if not chk.allowed:
        return {
            "ok": False,
            "blocked": True,
            "target": target,
            "error": chk.reason,
            "error_class": chk.error_class,
        }

    # Redact secrets unconditionally before any external or cross-app handoff!
    clean_task, had_secret = redact_secrets((task or "").strip())
    tid = spec["id"]
    handoff = str(spec.get("handoff") or "open_folder")
    name = str(spec.get("display_name") or tid)

    if tid == "google" or handoff == "open_url":
        url_tmpl = str(spec.get("url") or "https://www.google.com/search?q={query}")
        url = url_tmpl.format(query=quote_plus(clean_task)) if "{query}" in url_tmpl else url_tmpl
        if dry_run:
            return {"ok": True, "dry_run": True, "target": tid, "url": url, "had_secret_redacted": had_secret, "message": f"[dry-run] Would open {name}: {url}"}
        if browser_engine is not None:
            res = browser_engine.open_url(url, new_tab=False)
            if res.get("ok"):
                return {"ok": True, "target": tid, "url": url, "message": f"Opened {name} search for '{clean_task[:60]}'."}
        webbrowser.open_new_tab(url)
        return {"ok": True, "target": tid, "url": url, "message": f"Opened {name} for '{clean_task[:60]}'."}

    if handoff == "open_url_with_clipboard":
        url = str(spec.get("url") or "")
        safe_prompt = pre_prompt_hook(clean_task).sanitized_text
        if dry_run:
            return {"ok": True, "dry_run": True, "target": tid, "url": url, "copied_text": safe_prompt, "had_secret_redacted": had_secret, "message": f"[dry-run] Would open {name} with sanitized prompt on clipboard."}
        copied = _copy_to_clipboard(safe_prompt)
        webbrowser.open_new_tab(url)
        note = "Prompt copied to clipboard — press Ctrl+V to send." if copied else "Opened ChatGPT (clipboard unavailable)."
        if had_secret:
            note += " (Secrets were automatically redacted.)"
        return {"ok": True, "target": tid, "url": url, "clipboard_copied": copied, "had_secret_redacted": had_secret, "message": f"Delegated to {name}. {note}"}

    if handoff == "agy_cli":
        if dry_run:
            return {"ok": True, "dry_run": True, "target": tid, "task": clean_task, "had_secret_redacted": had_secret, "message": f"[dry-run] Would delegate to {name}: {clean_task[:80]}"}
        from app.desktop.app_agent import execute_in_app_command

        return execute_in_app_command(
            {"kind": "agy_task", "prompt": clean_task},
            source="relay" if channel == "remote" else "desktop_ui",
            registry=registry,
            allow_remote_edits=allow_remote_edits,
            agy_mode=agy_mode,
            timeout_sec=timeout_sec,
        )

    local_path_raw = str(spec.get("local_path") or "").strip()
    local_path = Path(local_path_raw) if local_path_raw else None
    if local_path is not None:
        exists = local_path.exists()
        if dry_run:
            return {
                "ok": exists,
                "dry_run": True,
                "target": tid,
                "local_path": str(local_path),
                "task": clean_task,
                "had_secret_redacted": had_secret,
                "message": f"[dry-run] Would delegate to {name} ({local_path}) with task: {clean_task[:80]}" if exists else f"Local project path missing: {local_path}",
            }
        if not exists:
            return {"ok": False, "target": tid, "error": f"Local project not found at '{local_path}'."}
        if channel == "remote":
            from app.desktop.app_agent import execute_in_app_command

            return execute_in_app_command(
                {"kind": "agy_task", "prompt": clean_task, "project": tid},
                source="relay",
                registry=registry,
                allow_remote_edits=allow_remote_edits,
                timeout_sec=timeout_sec,
            )
        copied = _copy_to_clipboard(clean_task)
        if sys.platform == "win32":
            code_exe = shutil.which("code")
            if code_exe:
                subprocess.Popen([code_exe, str(local_path)], close_fds=True)
            else:
                subprocess.Popen(["explorer", str(local_path)], close_fds=True)
        return {
            "ok": True,
            "target": tid,
            "local_path": str(local_path),
            "clipboard_copied": copied,
            "had_secret_redacted": had_secret,
            "message": f"Opened {name} ({local_path.name}). Task copied to clipboard — ready to run.",
        }

    return {"ok": False, "target": tid, "error": f"No runnable handoff configured for '{tid}'."}
