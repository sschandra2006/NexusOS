from __future__ import annotations

"""
Safe Allowlisted PDF / Document Finder & Laptop->Phone Handoff.

Security invariants:
- Searches ONLY allowlisted roots (~/Downloads, ~/Documents, ~/Desktop, <vault_dir>/documents,
  plus optional NEXUS_MOBILE_SHARE_ROOTS). Never walks repo secrets, SSH keys, or browser profiles.
- Bounded walk (max depth 3, max 2,000 entries) with symlink escape protection.
- Validates every candidate via `validate_shareable_file()` AND `%PDF-` magic header (`validate_pdf_file()`)
  for `.pdf` files.
- Ambiguous (2+) matches return a concise numbered list instead of guessing — user replies "send #N".
- Never returns full local directory trees to the remote client.
"""

import os
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.desktop.print_tool import validate_pdf_file
from app.mobile.relay_sync import MAX_RELAY_FILE_BYTES, validate_shareable_file

MAX_SCAN_DEPTH = 3
MAX_SCAN_FILES = 2000
SELECTION_TTL_SEC = 600.0
DIRECT_TOKEN_TTL_SEC = 600.0

_SKIP_DIR_NAMES = frozenset({
    "node_modules", ".git", ".venv", "venv", "__pycache__", "secrets", "browser_profiles", ".ssh",
})

_SELECT_NUM_RE = re.compile(
    r"^(?:(?:please|send|share|get|download|pick|choose|give\s+me)\s+)?(?:#|no\.?\s*|number\s+|option\s+)?(\d{1,2})[.!?]*$",
    flags=re.IGNORECASE,
)

_SEND_FILE_RE = re.compile(
    r"\b(?:send|share|grab|fetch|email|transfer|give\s+me|get\s+me|find\s+and\s+send)\b",
    flags=re.IGNORECASE,
)
_FILE_HINT_RE = re.compile(
    r"\b(?:pdf|pdfs|file|doc|docx|document|resume|cv|report|notes?|invoice|receipt|slides?|pptx|xlsx|csv|txt)\b|\.[a-z0-9]{2,5}\b",
    flags=re.IGNORECASE,
)
_LATEST_RE = re.compile(r"\b(?:latest|newest|most\s+recent|last|recent)\b", flags=re.IGNORECASE)
_STOPWORDS = frozenset({
    "send", "share", "grab", "fetch", "find", "and", "get", "give", "me", "my", "the", "a", "an",
    "to", "from", "on", "in", "of", "for", "with", "that", "this", "it", "please", "can", "you",
    "could", "laptop", "pc", "computer", "phone", "mobile", "here", "latest", "newest", "most",
    "recent", "last", "file", "document", "called", "named", "small", "back", "myself", "self",
})

_ALLOWED_EXT_KEYWORDS = {
    "pdf": ".pdf",
    "pdfs": ".pdf",
    "docx": ".docx",
    "doc": ".docx",
    "txt": ".txt",
    "csv": ".csv",
    "xlsx": ".xlsx",
    "pptx": ".pptx",
    "slides": ".pptx",
    "md": ".md",
}


class EphemeralFileTransferStore:
    """Tracks recent multi-match selections ('send #2') and single-use direct HTTPS download tokens."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._last_results: Dict[str, Tuple[float, List[Path]]] = {}
        self._download_tokens: Dict[str, Tuple[float, Path, str]] = {}

    def save_choices(self, key: str, paths: List[Path]) -> None:
        with self._lock:
            self._last_results[key] = (time.monotonic() + SELECTION_TTL_SEC, list(paths))

    def pick_choice(self, key: str, one_based_index: int) -> Optional[Path]:
        with self._lock:
            entry = self._last_results.get(key)
            if not entry:
                return None
            exp, paths = entry
            if time.monotonic() > exp:
                self._last_results.pop(key, None)
                return None
            if 1 <= one_based_index <= len(paths):
                return paths[one_based_index - 1]
            return None

    def register_direct_token(self, file_path: Path, filename: str) -> str:
        tok = secrets.token_urlsafe(24)
        with self._lock:
            now = time.monotonic()
            expired = [k for k, (e, _, _) in self._download_tokens.items() if now > e]
            for k in expired:
                self._download_tokens.pop(k, None)
            self._download_tokens[tok] = (now + DIRECT_TOKEN_TTL_SEC, file_path, filename)
        return tok

    def consume_direct_token(self, tok: str) -> Optional[Tuple[Path, str]]:
        with self._lock:
            entry = self._download_tokens.pop(tok, None)
            if not entry:
                return None
            exp, path, name = entry
            if time.monotonic() > exp:
                return None
            return path, name


def default_share_roots(vault_root: Path, extra_roots: str = "") -> List[Path]:
    """Portable allowlist of user document folders (zero hardcoded usernames/drives)."""
    home = Path.home()
    candidates = [
        home / "Downloads",
        home / "Documents",
        home / "Desktop",
        vault_root / "documents",
    ]
    for raw in (extra_roots or "").split(","):
        cleaned = raw.strip()
        if cleaned:
            candidates.append(Path(cleaned).expanduser())
    seen: set[Path] = set()
    out: List[Path] = []
    for c in candidates:
        try:
            r = c.resolve()
        except Exception:
            continue
        if r.is_dir() and r not in seen:
            seen.add(r)
            out.append(r)
    return out


def parse_find_send_request(command: str) -> Optional[Dict[str, Any]]:
    """Parse remote 'send me my resume pdf' or follow-up 'send #2' requests."""
    raw = (command or "").strip()
    if not raw:
        return None
    m_sel = _SELECT_NUM_RE.match(raw)
    if m_sel:
        return {"kind": "select_index", "index": int(m_sel.group(1))}

    if not (_SEND_FILE_RE.search(raw) and _FILE_HINT_RE.search(raw)):
        return None
    # Never hijack explicit project/web/print/whatsapp-watch prompts
    low = raw.lower()
    if any(w in low for w in ("print ", "whatsapp watch", "watch whatsapp", "antigravity", "in project ", "prompt ")):
        return None

    ext_filter: Optional[str] = None
    m_ext = re.search(r"\b[a-z0-9._-]+\.(pdf|docx|txt|csv|xlsx|pptx|md)\b", low)
    if m_ext:
        ext_filter = f".{m_ext.group(1)}"
    else:
        for kw, ext in _ALLOWED_EXT_KEYWORDS.items():
            if re.search(rf"\b{re.escape(kw)}\b", low):
                ext_filter = ext
                break

    tokens = [
        t for t in re.findall(r"[a-z0-9_-]{2,}", low)
        if t not in _STOPWORDS and t not in _ALLOWED_EXT_KEYWORDS
    ]
    return {
        "kind": "find_send",
        "query": " ".join(tokens),
        "tokens": tokens,
        "ext_filter": ext_filter,
        "latest_only": bool(_LATEST_RE.search(low)),
    }


def _is_within_root(candidate: Path, root: Path) -> bool:
    try:
        r = candidate.resolve(strict=True)
        return r == root or root in r.parents
    except Exception:
        return False


def _human_size(num_bytes: int) -> str:
    if num_bytes < 1024:
        return f"{num_bytes} B"
    if num_bytes < 1024 * 1024:
        return f"{round(num_bytes / 1024)} KB"
    return f"{round(num_bytes / (1024 * 1024), 2)} MB"


def find_shareable_files(
    tokens: List[str],
    *,
    roots: List[Path],
    vault_root: Path,
    ext_filter: Optional[str] = None,
    limit: int = 5,
    max_bytes: int = MAX_RELAY_FILE_BYTES,
) -> List[Dict[str, Any]]:
    """Scan allowlisted roots safely (per-root cap so huge Downloads never starves Documents)."""
    per_root_cap = 800
    seen_resolved: set[Path] = set()
    matches: List[Tuple[float, float, Path, int]] = []

    for root in roots:
        root_scanned = 0
        root_r = root.resolve()
        for dirpath, dirnames, filenames in os.walk(root_r, followlinks=False):
            if root_scanned >= per_root_cap:
                break
            rel = Path(dirpath).resolve().relative_to(root_r)
            if len(rel.parts) >= MAX_SCAN_DEPTH:
                dirnames[:] = []
            else:
                dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIR_NAMES and not d.startswith(".")]

            for fname in filenames:
                if root_scanned >= per_root_cap:
                    break
                root_scanned += 1
                p = Path(dirpath) / fname
                if ext_filter and p.suffix.lower() != ext_filter.lower():
                    continue
                if not _is_within_root(p, root_r):
                    continue
                ok, _, resolved = validate_shareable_file(p, vault_root=vault_root, max_bytes=max_bytes)
                if not ok or resolved is None or resolved in seen_resolved:
                    continue

                stem_low = resolved.name.lower()
                if tokens:
                    hits = sum(1 for t in tokens if t in stem_low)
                    if hits == 0:
                        continue
                    score = float(hits) / len(tokens)
                else:
                    score = 1.0

                if resolved.suffix.lower() == ".pdf":
                    pdf_ok, _, _ = validate_pdf_file(
                        resolved,
                        max_mb=max_bytes / (1024 * 1024),
                        max_pages=0,  # Sending, not printing — allow any valid page count <= 25 MB
                    )
                    if not pdf_ok:
                        continue

                st = resolved.stat()
                seen_resolved.add(resolved)
                matches.append((score, st.st_mtime, resolved, st.st_size))

    matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
    out: List[Dict[str, Any]] = []
    for score, mtime, path, size in matches[:limit]:
        out.append({
            "path": path,
            "filename": path.name,
            "size_bytes": size,
            "size_label": _human_size(size),
            "mtime": mtime,
            "score": round(score, 2),
        })
    return out


def prepare_file_handoff(
    container,
    file_path: Path,
    *,
    source: str,
    skip_whatsapp: bool = False,
) -> Dict[str, Any]:
    """Deliver validated file via WhatsApp Web self-chat first (default), falling back to R2 / direct HTTPS."""
    ok, reason, resolved = validate_shareable_file(file_path, vault_root=container.vault.root)
    if not ok or resolved is None:
        return {"ok": False, "reply": f"Cannot send file: {reason}"}
    if resolved.suffix.lower() == ".pdf":
        pdf_ok, _, pdf_msg = validate_pdf_file(resolved, max_mb=MAX_RELAY_FILE_BYTES / (1024 * 1024), max_pages=0)
        if not pdf_ok:
            return {"ok": False, "reply": f"Cannot send PDF: {pdf_msg}"}

    size = resolved.stat().st_size
    settings = getattr(container, "settings", None)
    delivery_mode = (str(getattr(settings, "nexus_pdf_delivery_mode", "whatsapp_first") or "whatsapp_first")).strip().lower()
    self_chat = str(getattr(settings, "nexus_whatsapp_self_chat", "Message yourself") or "Message yourself").strip()
    wa_note = ""

    if delivery_mode == "whatsapp_first" and not skip_whatsapp:
        be = getattr(container, "browser_engine", None)
        send_fn = getattr(be, "send_whatsapp_document", None)
        if callable(send_fn):
            try:
                wa_res = send_fn(resolved, self_chat_query=self_chat)
            except Exception as exc:
                wa_res = {"ok": False, "status": "error", "error": str(exc)[:120]}
            if wa_res.get("ok"):
                return {
                    "ok": True,
                    "delivery": "whatsapp_web",
                    "reply": f"Sent `{resolved.name}` ({_human_size(size)}) to WhatsApp ({wa_res.get('chat', self_chat)}).",
                }
            wa_reason = str(wa_res.get("status") or wa_res.get("error") or "unavailable")
            wa_note = f" (WhatsApp fallback: {wa_reason})"

    use_relay = delivery_mode == "relay_only" or (
        delivery_mode != "direct_only"
        and (
            source in {"mobile_queue", "relay"}
            or (getattr(container, "relay", None) and container.relay.is_configured() and source != "mobile")
        )
    )
    if use_relay:
        up = container.relay.upload_relay_file(resolved, ttl_sec=3600)
        if not up.get("ok"):
            return {
                "ok": False,
                "reply": f"Found `{resolved.name}` ({_human_size(size)}), but Relay R2 upload failed ({up.get('error', 'r2_not_configured')}){wa_note}.",
            }
        att = {
            "file_id": up["file_id"],
            "filename": up.get("filename") or resolved.name,
            "size_bytes": int(up.get("size_bytes") or size),
            "enc": bool(up.get("enc", False)),
            "nonce": str(up.get("nonce") or ""),
            "download_path": up.get("download_path") or f"/api/relay/files/{up['file_id']}",
            "source": "relay",
        }
        return {
            "ok": True,
            "delivery": "relay_r2",
            "reply": f"Sent `{resolved.name}` ({_human_size(size)}) — link expires in 1 hour{wa_note}.",
            "attachment": att,
        }

    # Direct HTTPS (Tailscale / LAN) one-time download token (zero R2 needed!)
    tok = container.file_transfers.register_direct_token(resolved, resolved.name)
    att = {
        "file_id": tok,
        "filename": resolved.name,
        "size_bytes": size,
        "enc": False,
        "nonce": "",
        "download_path": f"/api/mobile/files/{tok}",
        "source": "direct",
    }
    return {
        "ok": True,
        "delivery": "direct_https",
        "reply": f"Ready: `{resolved.name}` ({_human_size(size)}) — tap Download (expires in 10 min){wa_note}.",
        "attachment": att,
    }
