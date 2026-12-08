from __future__ import annotations

from typing import Any, Dict
from urllib.parse import quote
import httpx

from app.connectors.base import PlatformConnector
from app.core.security import SecretVault


class XPlatformConnector(PlatformConnector):
    platform = "x"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def get_capabilities(self) -> Dict[str, bool]:
        return {"publish_post": True, "manual_fallback": True}

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        if not token:
            self.secrets.set_credentials(
                self.platform,
                {"mode": "manual_only", "account_label": account_label or "X (Manual Handoff)"},
            )
            return {
                "status": "manual_only",
                "account_label": account_label or "X (Manual Handoff)",
                "scopes": [],
            }
        self.secrets.set_credentials(
            self.platform,
            {
                "mode": "oauth",
                "access_token": token,
                "account_label": account_label or "X",
                "scopes": ["tweet.write"],
            },
        )
        return {"status": "connected", "account_label": account_label or "X", "scopes": ["tweet.write"]}

    def disconnect(self) -> Dict[str, Any]:
        self.secrets.delete_credentials(self.platform)
        return {"status": "disconnected"}

    def health_check(self) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds:
            return {"status": "disconnected", "account_label": "", "scopes": []}
        if creds.get("mode") == "manual_only" or not creds.get("access_token"):
            return {
                "status": "manual_only",
                "account_label": creds.get("account_label", "X (Manual)"),
                "scopes": [],
            }
        return {
            "status": "connected",
            "account_label": creds.get("account_label", "X"),
            "scopes": creds.get("scopes", ["tweet.write"]),
        }

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if action_type != "publish_share":
            raise ValueError(f"Unsupported X action: {action_type}")
        creds = self.secrets.get_credentials(self.platform)
        content = payload.get("content", "")
        if not creds or not creds.get("access_token"):
            return {
                "status": "manual_ready",
                "message": "X OAuth token not configured; open composer link to post manually.",
                "handoff_url": f"https://x.com/intent/tweet?text={quote(content[:280])}",
                "manual_content": content,
            }

        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://api.twitter.com/2/tweets",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                json={"text": content[:280]},
            )
            resp.raise_for_status()
            data = resp.json().get("data", {})
        tweet_id = data.get("id", "")
        return {
            "status": "published",
            "published_url": f"https://x.com/i/web/status/{tweet_id}" if tweet_id else "https://x.com",
        }
