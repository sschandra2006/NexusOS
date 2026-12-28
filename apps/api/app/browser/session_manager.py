from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List

from app.core.vault import VaultManager

PAUSE_PAGE_PATTERNS = [
    "captcha",
    "recaptcha",
    "hcaptcha",
    "turnstile",
    "verify you are human",
    "two-factor",
    "2fa",
    "one-time password",
    "checkout",
    "payment",
    "change password",
]


class BrowserSessionManager:
    """Manages isolated persistent Chromium profiles inside personal/browser_profiles/ (Tier 3)."""

    def __init__(self, vault: VaultManager) -> None:
        self.vault = vault

    def status(self) -> Dict[str, Any]:
        playwright_installed = False
        try:
            import playwright  # type: ignore  # noqa: F401
            playwright_installed = True
        except ImportError:
            pass
        profiles = [
            p.name for p in self.vault.browser_profiles_dir.iterdir() if p.is_dir()
        ] if self.vault.browser_profiles_dir.exists() else []
        return {
            "playwright_installed": playwright_installed,
            "profiles_dir": str(self.vault.browser_profiles_dir),
            "profiles": sorted(profiles),
            "install_hint": "Run `.\\.venv\\Scripts\\python.exe -m pip install playwright && .\\.venv\\Scripts\\python.exe -m playwright install chromium` to enable interactive login windows.",
        }

    def should_pause_for_human(self, page_text_or_url: str) -> bool:
        low = (page_text_or_url or "").lower()
        return any(p in low for p in PAUSE_PAGE_PATTERNS)

    def launch_login_window(self, account_id: str, site_url: str) -> Dict[str, Any]:
        slug = account_id.split(":", 1)[-1]
        profile_dir = self.vault.resolve_safe(f"browser_profiles/{slug}")
        profile_dir.mkdir(parents=True, exist_ok=True)
        try:
            import playwright  # type: ignore  # noqa: F401
        except ImportError:
            return {
                "status": "playwright_missing",
                "message": "Playwright is not installed yet. Install it inside apps/api/.venv, or open the site directly in your normal browser.",
                "site_url": site_url,
                "profile_dir": str(profile_dir),
            }

        # Launch a detached visible Chromium window bound to this account's isolated profile
        script = (
            "import sys\n"
            "from playwright.sync_api import sync_playwright\n"
            "profile_dir, site_url = sys.argv[1], sys.argv[2]\n"
            "with sync_playwright() as p:\n"
            "    ctx = p.chromium.launch_persistent_context(profile_dir, headless=False)\n"
            "    page = ctx.pages[0] if ctx.pages else ctx.new_page()\n"
            "    page.goto(site_url)\n"
            "    input('Sign in manually (including 2FA/CAPTCHA), then press Enter here to save & close...')\n"
            "    ctx.close()\n"
        )
        subprocess.Popen(
            [sys.executable, "-c", script, str(profile_dir), str(site_url)],
            creationflags=subprocess.CREATE_NEW_CONSOLE if sys.platform == "win32" else 0,
        )
        self.vault.append_audit("browser_login_window_opened", {"account_id": account_id, "site_url": site_url})
        return {"status": "opened", "site_url": site_url, "profile_dir": str(profile_dir)}
