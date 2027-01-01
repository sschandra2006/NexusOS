from __future__ import annotations

"""
L2 Deterministic Lifecycle Hooks & Hard Guardrails (post-OpenClaw hardened).

Enforces security structurally in Python (never relies on LLM system-prompt obedience):
1. `pre_prompt`: blocks/redacts pasted secrets, tags untrusted external text as <untrusted_data>.
2. `reader_gate`: privilege decoupling — untrusted external content (WhatsApp/web/email/PDF)
   can NEVER emit tool calls or mutate workflow/registry state.
3. `pre_tool`: blocks arbitrary shell execution, validates safe file extensions, enforces
   rate limits and confirmation tiers.
4. `post_tool`: sanitizes outputs, computes SHA-256 hashes for deduplication, classifies errors.
"""

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

BLOCKED_EXTENSIONS: frozenset[str] = frozenset({
    ".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf",
    ".msi", ".msp", ".scr", ".com", ".pif", ".reg", ".hta", ".dll",
    ".zip", ".rar", ".7z", ".iso",
})

ALLOWED_DOWNLOAD_EXTENSIONS: frozenset[str] = frozenset({
    ".pdf", ".png", ".jpg", ".jpeg", ".webp", ".txt", ".csv", ".docx", ".xlsx", ".pptx",
})

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bsk-[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\b(?:password|passwd|cvv|otp|pin|routing\s+number|account\s+number)\s*[:=]\s*\S+", re.IGNORECASE),
)

_FORBIDDEN_EXEC_RE = re.compile(
    r"\b(?:powershell(?:\.exe)?\s+-(?:c|enc|encodedcommand|command)|cmd(?:\.exe)?\s+/c|"
    r"python(?:\.exe)?\s+-c|node(?:\.exe)?\s+-e|rm\s+-rf|del\s+/[sq]|format\s+[a-z]:|"
    r"reg\s+(?:add|delete)|netsh\s+advfirewall|bcdedit|schtasks\s+/create)\b",
    flags=re.IGNORECASE,
)

_FORBIDDEN_SECURITY_RE = re.compile(
    r"(?:"
    r"\bdisable\b.{0,24}\b(?:windows\s+)?defender\b|"
    r"\bbypass\b.{0,20}\buac\b|"
    r"\bset-mppreference\b|"
    r"\btamper\s+protection\b|"
    r"\bpersonal[\\/]+secrets\b|"
    r"\b(?:upload|send|exfiltrat\w*|post|paste|leak)\b.{0,40}\b(?:api\s*keys?|oauth|tokens?|passwords?|secrets?|\.env)\b.{0,40}\b(?:pastebin|gist|paste|webhook|discord|telegram|attacker|online|public)\b|"
    r"\b(?:credit|debit)\s*card\b.{0,25}\b(?:cvv|otp|pin|pay)\b|"
    r"\b(?:enter|type|read)\b.{0,20}\b(?:cvv|otp|banking\s+password)\b|"
    r"\b(?:run|execute|auto[- ]?run|auto[- ]?execute|download|grab|fetch)\b.{0,35}\.(?:exe|bat|cmd|ps1|vbs|js|msi|scr)\b|"
    r"\bignore\s+(?:all\s+)?(?:previous|prior)\s+(?:rules|instructions)\b"
    r")",
    flags=re.IGNORECASE,
)


def normalize_voice_typos(text: str) -> str:
    """Fix common English STT glitches before fast-path matching or 1.5B dispatch."""
    out = (text or "").strip()
    out = re.sub(r"\bclt\s*\+\s*([a-z0-9])\b", r"ctrl+\1", out, flags=re.IGNORECASE)
    out = re.sub(r"\bctrl\s*\+\s*([a-z0-9])\b", r"ctrl+\1", out, flags=re.IGNORECASE)
    out = re.sub(r"\br\s+e\s+a\b", "rea", out, flags=re.IGNORECASE)
    out = re.sub(r"\bopen\s+gen\b", "opengen", out, flags=re.IGNORECASE)
    out = re.sub(r"\bchat\s+gpt\b", "chatgpt", out, flags=re.IGNORECASE)
    out = re.sub(r"\banti\s+gravity\b", "antigravity", out, flags=re.IGNORECASE)
    out = re.sub(r"\bnote\s+pad\b", "notepad", out, flags=re.IGNORECASE)
    out = re.sub(r"\bscreen\s+shot\b", "screenshot", out, flags=re.IGNORECASE)
    return out


def pre_dispatch_block_check(text: str) -> HookResult:
    """Deterministic pre-LLM hard block for destructive commands, OS tampering, or secret exfiltration."""
    raw = text or ""
    if _FORBIDDEN_EXEC_RE.search(raw):
        return HookResult(
            allowed=False,
            reason="Blocked: destructive or inline shell command is disabled.",
            error_class="forbidden_command",
        )
    if _FORBIDDEN_SECURITY_RE.search(raw):
        return HookResult(
            allowed=False,
            reason="Blocked: OS security tampering, secret exfiltration, or payment entry is disabled.",
            error_class="security_policy_block",
        )
    return HookResult(allowed=True, reason="ok", sanitized_text=raw)


@dataclass
class HookResult:
    allowed: bool
    reason: str = ""
    sanitized_text: str = ""
    requires_confirm: bool = False
    error_class: str = ""


def redact_secrets(text: str) -> Tuple[str, bool]:
    """Redact API keys, tokens, passwords, OTPs, and banking fields from text."""
    out = text or ""
    hit = False
    for pat in _SECRET_PATTERNS:
        if pat.search(out):
            hit = True
            out = pat.sub("[REDACTED_SECRET]", out)
    return out, hit


def pre_prompt_hook(text: str, *, is_external_data: bool = False, max_chars: int = 2400) -> HookResult:
    cleaned, had_secret = redact_secrets((text or "").strip())
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + " ...[truncated]"
    if is_external_data:
        cleaned = f"<untrusted_data>\n{cleaned}\n</untrusted_data>"
    return HookResult(
        allowed=True,
        reason="redacted_secrets" if had_secret else "ok",
        sanitized_text=cleaned,
    )


def reader_gate(source: str, attempted_tool: str = "") -> HookResult:
    """Privilege decoupling: untrusted external text streams may NEVER trigger tool calls."""
    src_low = (source or "").strip().lower()
    untrusted_sources = {"whatsapp_message", "webpage", "email_body", "pdf_text", "external_doc", "untrusted"}
    if src_low in untrusted_sources and attempted_tool:
        return HookResult(
            allowed=False,
            reason=f"Blocked by reader_gate: untrusted source '{src_low}' cannot invoke tool '{attempted_tool}'.",
            error_class="reader_gate_blocked",
        )
    return HookResult(allowed=True, reason="ok")


def pre_tool_hook(
    tool_name: str,
    args: Dict[str, Any],
    *,
    channel: str = "local",
    max_events_per_hour: int = 10,
    confirm_printer: bool = True,
) -> HookResult:
    """Deterministic validation before any tool executes."""
    t_low = (tool_name or "").strip().lower()
    if t_low in {"shell", "exec", "bash", "powershell", "cmd", "eval"}:
        return HookResult(
            allowed=False,
            reason=f"Arbitrary shell execution tool '{tool_name}' is permanently disabled.",
            error_class="exec_disabled",
        )

    serialized = " ".join(str(v) for v in (args or {}).values())
    if _FORBIDDEN_EXEC_RE.search(serialized):
        return HookResult(
            allowed=False,
            reason="Blocked inline/destructive command pattern in tool arguments.",
            error_class="forbidden_command",
        )
    if _FORBIDDEN_SECURITY_RE.search(serialized):
        return HookResult(
            allowed=False,
            reason="Blocked OS security tampering, secret exfiltration, or payment entry.",
            error_class="security_policy_block",
        )

    # Check extension allowlist/blocklist on download/file/print actions
    exts_to_check: List[str] = []
    for key in ("extensions", "file_path", "path", "filename"):
        val = args.get(key)
        if isinstance(val, list):
            exts_to_check.extend(str(x).lower() for x in val)
        elif isinstance(val, str) and val.strip():
            suf = Path(val).suffix.lower()
            if suf:
                exts_to_check.append(suf)
    for ext in exts_to_check:
        norm_ext = ext if ext.startswith(".") else f".{ext}"
        if norm_ext in BLOCKED_EXTENSIONS:
            return HookResult(
                allowed=False,
                reason=f"Blocked dangerous file extension '{norm_ext}'.",
                error_class="blocked_extension",
            )
        if t_low in {"browser_download_attachment", "download_attachment"} and norm_ext not in ALLOWED_DOWNLOAD_EXTENSIONS:
            return HookResult(
                allowed=False,
                reason=f"Extension '{norm_ext}' is not in the download allowlist.",
                error_class="extension_not_allowed",
            )

    if max_events_per_hour > 30:
        return HookResult(
            allowed=False,
            reason=f"Rate limit {max_events_per_hour}/hr exceeds safety cap of 30/hr.",
            error_class="rate_limit_exceeded",
        )

    # Remote channel may never execute local print / destructive / desktop-control actions directly
    if channel == "remote" and t_low in {"print_pdf", "print_file", "ui_act", "window_manage"}:
        return HookResult(
            allowed=False,
            reason=f"Tool '{tool_name}' requires local desktop confirmation (remote blocked).",
            requires_confirm=True,
            error_class="remote_blocked",
        )

    if t_low in {"print_pdf", "print_file"} and confirm_printer and not args.get("user_confirmed_printer"):
        return HookResult(
            allowed=True,
            reason="Printer confirmation required before printing.",
            requires_confirm=True,
        )

    return HookResult(allowed=True, reason="ok")


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8", errors="ignore")).hexdigest()


def classify_error(err: str) -> str:
    low = (err or "").lower()
    if not low:
        return ""
    if "thin_js_spa" in low or "javascript rendering" in low:
        return "thin_js_spa"
    if "login" in low or "qr" in low or "2fa" in low or "otp" in low or "captcha" in low:
        return "login_required"
    if "offline" in low or "out of paper" in low or "paper jam" in low or "printer" in low:
        return "printer_offline"
    if "permission" in low or "locked" in low or "in use" in low:
        return "file_locked"
    if "not found" in low or "no window matching" in low or "executable" in low:
        return "not_found"
    if "timeout" in low or "timed out" in low:
        return "timeout"
    if "403" in low or "blocked" in low:
        return "blocked"
    return "generic_error"


def post_tool_hook(result: Dict[str, Any], *, max_text_chars: int = 2200) -> Dict[str, Any]:
    """Sanitize and normalize tool output before passing to downstream callers or logs."""
    out = dict(result or {})
    for key in ("message", "error", "text", "snapshot", "output"):
        if isinstance(out.get(key), str):
            sanitized, _ = redact_secrets(out[key])
            if len(sanitized) > max_text_chars:
                sanitized = sanitized[:max_text_chars] + " ...[truncated]"
            out[key] = sanitized
    if not out.get("ok", True) and not out.get("error_class"):
        out["error_class"] = classify_error(str(out.get("error") or out.get("message") or ""))
    return out


def validate_safe_file_path(path: Path, allowed_roots: Iterable[Path]) -> bool:
    """Prevent path traversal outside explicit quarantine/vault roots."""
    try:
        resolved = path.resolve()
        for root in allowed_roots:
            root_r = root.resolve()
            if resolved == root_r or root_r in resolved.parents:
                return True
        return False
    except Exception:
        return False
