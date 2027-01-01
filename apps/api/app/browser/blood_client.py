from __future__ import annotations

"""
L5 Tier-1 Ultra-Light Browser Client: Blood Browser (~29 MB RAM) -> Obscura -> Chrome CDP.

Clarification:
- `Blood Browser` (`context-dot-dev/blood-browser`) is the ~26 MB headless AI browser written
  in the Blood language (distinct from `Bloodshot`, which is a code-first video studio).
- On Windows, `blood-browser` is experimental (pre-alpha engine, partial JS/WebSocket/TLS),
  so this client uses it strictly for public/read-only web tasks and automatically falls
  back to `Obscura` -> `Chrome CDP` if unavailable or if a page requires login/full SPA JS.
"""

import shutil
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from app.core.config import REPO_ROOT

DEFAULT_BLOOD_BIN = REPO_ROOT / "vendor" / "blood-browser" / "blood-browser.exe"
_AUTH_HOST_HINTS = ("web.whatsapp.com", "mail.google.com", "accounts.google.com", "github.com/login", "linkedin.com/login")


def find_blood_browser_bin(override: str = "") -> Optional[Path]:
    if override and Path(override).exists():
        return Path(override)
    if DEFAULT_BLOOD_BIN.exists():
        return DEFAULT_BLOOD_BIN
    found = shutil.which("blood-browser") or shutil.which("blood-browser.exe")
    return Path(found) if found else None


class BloodBrowserClient:
    def __init__(self, *, bin_override: str = "", timeout_sec: int = 12, obscura_bin: str = "") -> None:
        self.bin_override = bin_override
        self.timeout_sec = max(3, min(30, int(timeout_sec)))
        self.obscura_bin = obscura_bin

    def status(self) -> Dict[str, Any]:
        bb = find_blood_browser_bin(self.bin_override)
        return {
            "blood_browser_ready": bb is not None,
            "blood_browser_path": str(bb) if bb else "",
            "est_ram_mb": 29 if bb is not None else 0,
            "fallback_chain": ["blood_browser", "obscura", "chrome_cdp"],
        }

    def fetch_public(self, url: str, *, max_chars: int = 2200) -> Dict[str, Any]:
        """Fetch a public URL using Blood Browser first, falling back to Obscura cleanly."""
        low = (url or "").lower()
        if any(h in low for h in _AUTH_HOST_HINTS):
            return {
                "ok": False,
                "fallback": "chrome_cdp",
                "error": "Authenticated SPA requires chrome_cdp (Blood Browser is public-only).",
            }

        bb = find_blood_browser_bin(self.bin_override)
        if bb is not None:
            try:
                proc = subprocess.run(
                    [str(bb), "markdown", url],
                    capture_output=True,
                    text=True,
                    timeout=self.timeout_sec,
                )
                txt = (proc.stdout or "").strip()
                if proc.returncode == 0 and len(txt) >= 80:
                    return {
                        "ok": True,
                        "engine": "blood_browser",
                        "url": url,
                        "text": txt[:max_chars],
                    }
            except Exception:
                pass

        # Automatic Tier-1 fallback -> existing Obscura read-only fetcher
        try:
            from app.agent.obscura_fetcher import fetch_with_obscura

            obs = fetch_with_obscura(
                url,
                obscura_bin=self.obscura_bin,
                timeout_sec=self.timeout_sec,
                max_chars=max_chars,
            )
            if obs.get("ok"):
                obs.setdefault("engine", "obscura")
                return obs
            return {
                "ok": False,
                "engine": "obscura",
                "fallback": "chrome_cdp",
                "error": str(obs.get("error") or "thin_js_spa"),
            }
        except Exception as exc:
            return {"ok": False, "fallback": "chrome_cdp", "error": str(exc)[:240]}
