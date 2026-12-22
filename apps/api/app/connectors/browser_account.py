from __future__ import annotations

from typing import Any, Dict

from app.connectors.base import PlatformConnector
from app.core.security import SecretVault


class BrowserAccountConnector(PlatformConnector):
    """Tier 3 connector for any website without an API, backed by isolated persistent Chromium profiles."""

    platform = "browser"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def _cred_key(self, account_id: str = "") -> str:
        return account_id or self.platform

    def get_capabilities(self) -> Dict[str, bool]:
        return {
            "persistent_session": True,
            "interactive_login": True,
            "supervised_fill": True,
            "manual_captcha_mfa_handoff": True,
        }

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        extra = credentials.get("extra") or {}
        account_id = (credentials.get("account_id") or "").strip()
        site_url = (extra.get("site_url") or credentials.get("site_url") or "").strip()
        profile_dir = (extra.get("browser_profile_dir") or "").strip()
        key = self._cred_key(account_id)
        self.secrets.set_credentials(
            key,
            {
                "mode": "browser_session",
                "account_label": account_label or site_url or "Website Session",
                "site_url": site_url,
                "browser_profile_dir": profile_dir,
                "scopes": ["local_browser_session"],
            },
        )
        return {
            "status": "manual_only",
            "account_label": account_label or site_url or "Website Session",
            "scopes": ["local_browser_session"],
            "auth_tier": "browser_session",
        }

    def disconnect(self, account_id: str = "") -> Dict[str, Any]:
        self.secrets.delete_credentials(self._cred_key(account_id))
        return {"status": "disconnected"}

    def health_check(self, account_id: str = "") -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        if not creds:
            return {"status": "disconnected", "account_label": "", "scopes": []}
        return {
            "status": "manual_only",
            "account_label": creds.get("account_label", "Website Session"),
            "scopes": creds.get("scopes", ["local_browser_session"]),
        }

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "status": "manual_ready",
            "message": "Browser session actions run through the supervised Playwright/DeskDive worker after local confirmation (CAPTCHA/MFA/payments always pause for you).",
            "site_url": payload.get("site_url", ""),
            "action_type": action_type,
        }
