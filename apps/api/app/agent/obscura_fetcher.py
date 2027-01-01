from __future__ import annotations

"""
Opt-in Obscura Browser (`h4ckf0r0day/obscura`) read-only AI research fetcher.

Keeps persistent Chrome CDP (`:9222`, `browser_engine.py`) completely untouched for
interactive SPAs, logins, YouTube playback, and `aria_snapshot(mode='ai')`.
Uses Obscura (`~30-43 MB` RAM, Rust/V8 headless) strictly for read-only web research:
- Double SSRF defense: validates public `http(s)` URLs in Python (resolved IP check
  blocking loopback, link-local, multicast, reserved, and RFC1918 private networks)
  AND never passes `--allow-private-network` to Obscura.
- Caps output cleanly at `max_chars` (default `2200` for local 2K context).
- Returns `fallback_recommended: "browser_open"` on thin client-rendered SPAs (<120 chars).
- Falls back cleanly to `httpx` + `BeautifulSoup` text extraction when Obscura isn't installed.
"""

import ipaddress
import os
import re
import shutil
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.parse import urlparse

import httpx
from bs4 import BeautifulSoup

from app.core.security import redact_secrets

_MIN_USEFUL_CHARS = 120
_SPACE_RE = re.compile(r"\n{3,}")


def _is_blocked_ip(ip_obj: ipaddress._BaseAddress) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_public_http_url(url: str) -> str:
    """Validate that `url` is a public `http(s)` URL (blocks SSRF / local / metadata targets)."""
    raw = (url or "").strip()
    if not raw:
        raise ValueError("URL is required.")
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError(f"Blocked non-http(s) URL: '{raw[:80]}'")
    host = parsed.hostname.strip().lower().rstrip(".")
    if host in {"localhost"} or host.endswith(".localhost") or host.endswith(".local"):
        raise ValueError(f"Blocked local hostname: '{host}'")

    # Literal IP check
    try:
        ip_lit = ipaddress.ip_address(host)
        if _is_blocked_ip(ip_lit):
            raise ValueError(f"Blocked private/reserved IP: '{host}'")
        return raw
    except ValueError as exc:
        if "Blocked private/reserved IP" in str(exc):
            raise

    # DNS resolution check (guards against DNS names resolving to private/metadata IPs)
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"Could not resolve hostname '{host}': {exc}") from exc

    for _fam, _type, _proto, _canon, sockaddr in infos:
        ip_str = sockaddr[0]
        try:
            if _is_blocked_ip(ipaddress.ip_address(ip_str)):
                raise ValueError(f"Blocked resolved private/reserved IP '{ip_str}' for host '{host}'")
        except ValueError as exc:
            if "Blocked resolved private/reserved IP" in str(exc):
                raise
    return raw


def locate_obscura_bin(configured: str = "") -> Optional[Path]:
    """Locate `obscura.exe` from explicit config, env, PATH, or gitignored `vendor/obscura/`."""
    for candidate in (configured, os.environ.get("OBSCURA_BIN", "")):
        raw = (candidate or "").strip()
        if raw and Path(raw).is_file():
            return Path(raw)
    on_path = shutil.which("obscura")
    if on_path:
        return Path(on_path)
    repo_root = Path(__file__).resolve().parents[4]
    bundled = repo_root / "vendor" / "obscura" / ("obscura.exe" if sys.platform == "win32" else "obscura")
    if bundled.is_file():
        return bundled
    return None


def _clean_text(text: str, max_chars: int) -> str:
    cleaned = (text or "").replace("\r\n", "\n").strip()
    cleaned = _SPACE_RE.sub("\n\n", cleaned)
    if len(cleaned) > max_chars:
        return cleaned[:max_chars].rstrip() + "\n... (truncated)"
    return cleaned


def _html_to_text(html: str) -> str:
    soup = BeautifulSoup(html or "", "html.parser")
    for tag in soup(["script", "style", "noscript", "svg", "nav", "footer", "header"]):
        tag.decompose()
    lines = [ln.strip() for ln in soup.get_text("\n").splitlines() if ln.strip()]
    return "\n".join(lines)


def research_fetch(
    url: str,
    *,
    max_chars: int = 2200,
    timeout_sec: float = 12.0,
    obscura_bin: str = "",
    dump_format: str = "markdown",
) -> Dict[str, Any]:
    """Fetch a public webpage cleanly for read-only AI research (Obscura first, httpx fallback)."""
    t0 = time.perf_counter()
    cap = max(200, min(6000, int(max_chars or 2200)))
    timeout_s = max(2.0, min(30.0, float(timeout_sec or 12.0)))

    try:
        safe_url = validate_public_http_url(url)
    except ValueError as exc:
        return {
            "ok": False,
            "url": redact_secrets(str(url)[:200]),
            "engine": "blocked",
            "text": "",
            "chars": 0,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "fallback_recommended": None,
            "error": str(exc),
        }

    fmt = dump_format if dump_format in {"markdown", "text"} else "markdown"
    exe = locate_obscura_bin(obscura_bin)
    if exe is not None:
        cmd = [
            str(exe),
            "fetch",
            "--dump",
            fmt,
            "--quiet",
            "--timeout",
            str(int(timeout_s)),
            "--obey-robots",
            safe_url,
        ]
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_s + 2.0,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
            if proc.returncode != 0:
                err = redact_secrets((proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()[:200])
                return {
                    "ok": False,
                    "url": safe_url,
                    "engine": "obscura",
                    "text": "",
                    "chars": 0,
                    "elapsed_ms": elapsed,
                    "fallback_recommended": "browser_open",
                    "error": f"Obscura fetch failed: {err}",
                }
            text = _clean_text(proc.stdout or "", cap)
            if len(text) < _MIN_USEFUL_CHARS:
                return {
                    "ok": False,
                    "url": safe_url,
                    "engine": "obscura",
                    "text": text,
                    "chars": len(text),
                    "elapsed_ms": elapsed,
                    "fallback_recommended": "browser_open",
                    "error": "thin_js_spa",
                }
            return {
                "ok": True,
                "url": safe_url,
                "engine": "obscura",
                "text": text,
                "chars": len(text),
                "elapsed_ms": elapsed,
                "fallback_recommended": None,
                "error": None,
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "url": safe_url,
                "engine": "obscura",
                "text": "",
                "chars": 0,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "fallback_recommended": "browser_open",
                "error": f"Obscura fetch timeout after {timeout_s:.0f}s",
            }
        except Exception as exc:
            return {
                "ok": False,
                "url": safe_url,
                "engine": "obscura",
                "text": "",
                "chars": 0,
                "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                "fallback_recommended": "browser_open",
                "error": redact_secrets(str(exc)[:200]),
            }

    # Lightweight httpx + BeautifulSoup fallback when OBSCURA_BIN is absent
    try:
        with httpx.Client(timeout=timeout_s, follow_redirects=False) as client:
            cur_url = safe_url
            resp = None
            for _ in range(6):
                resp = client.get(cur_url, headers={"User-Agent": "NexusOS-Research/1.0"})
                if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                    cur_url = validate_public_http_url(str(httpx.URL(cur_url).join(resp.headers["location"])))
                    continue
                break
            assert resp is not None
            resp.raise_for_status()
            text = _clean_text(_html_to_text(resp.text), cap)
        elapsed = round((time.perf_counter() - t0) * 1000.0, 1)
        if len(text) < _MIN_USEFUL_CHARS:
            return {
                "ok": False,
                "url": safe_url,
                "engine": "httpx_fallback",
                "text": text,
                "chars": len(text),
                "elapsed_ms": elapsed,
                "fallback_recommended": "browser_open",
                "error": "thin_js_spa",
            }
        return {
            "ok": True,
            "url": safe_url,
            "engine": "httpx_fallback",
            "text": text,
            "chars": len(text),
            "elapsed_ms": elapsed,
            "fallback_recommended": None,
            "error": None,
        }
    except Exception as exc:
        return {
            "ok": False,
            "url": safe_url,
            "engine": "httpx_fallback",
            "text": "",
            "chars": 0,
            "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 1),
            "fallback_recommended": "browser_open",
            "error": redact_secrets(str(exc)[:200]),
        }
