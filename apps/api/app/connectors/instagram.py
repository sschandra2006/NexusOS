from __future__ import annotations

from typing import Any, Dict
import httpx

from app.connectors.base import PlatformConnector
from app.core.security import SecretVault


class InstagramConnector(PlatformConnector):
    """Instagram connector: Meta Graph API for Business/Creator, Browser/Manual fallback for Personal accounts."""

    platform = "instagram"
    GRAPH_BASE = "https://graph.instagram.com/v21.0"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def _cred_key(self, account_id: str = "") -> str:
        return account_id or self.platform

    def get_capabilities(self) -> Dict[str, bool]:
        return {
            "read_profile": True,
            "read_media": True,
            "publish_post": True,
            "browser_session_fallback": True,
        }

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        extra = credentials.get("extra") or {}
        account_id = (credentials.get("account_id") or "").strip()
        ig_user_id = (extra.get("ig_user_id") or "").strip()
        account_type = (extra.get("account_type") or "personal").lower()
        key = self._cred_key(account_id)

        if not token:
            self.secrets.set_credentials(
                key,
                {
                    "mode": "browser_session" if account_type == "personal" else "manual_only",
                    "account_label": account_label or "Instagram (Personal / Browser)",
                    "account_type": account_type,
                    "scopes": [],
                },
            )
            return {
                "status": "manual_only",
                "account_label": account_label or "Instagram (Personal / Browser)",
                "scopes": [],
                "auth_tier": "browser_session" if account_type == "personal" else "manual_only",
            }

        self.secrets.set_credentials(
            key,
            {
                "mode": "oauth",
                "access_token": token,
                "ig_user_id": ig_user_id,
                "account_label": account_label or "Instagram Business/Creator",
                "account_type": "business_creator",
                "scopes": ["instagram_basic", "instagram_content_publish"],
            },
        )
        return {
            "status": "connected",
            "account_label": account_label or "Instagram Business/Creator",
            "scopes": ["instagram_basic", "instagram_content_publish"],
            "auth_tier": "oauth",
        }

    def disconnect(self, account_id: str = "") -> Dict[str, Any]:
        self.secrets.delete_credentials(self._cred_key(account_id))
        return {"status": "disconnected"}

    def health_check(self, account_id: str = "") -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        if not creds:
            return {"status": "disconnected", "account_label": "", "scopes": []}
        if not creds.get("access_token"):
            return {
                "status": "manual_only",
                "account_label": creds.get("account_label", "Instagram (Manual/Browser)"),
                "scopes": [],
            }
        return {
            "status": "connected",
            "account_label": creds.get("account_label", "Instagram"),
            "scopes": creds.get("scopes", ["instagram_basic"]),
        }

    def read(self, resource: str = "media", **kwargs: Any) -> Dict[str, Any]:
        account_id = str(kwargs.get("account_id") or "")
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        if not creds or not creds.get("access_token"):
            return {
                "platform": self.platform,
                "resource": resource,
                "items": [],
                "note": "Personal Instagram accounts use Tier 3 browser sessions or manual handoff (official Graph API requires Business/Creator).",
            }
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                f"{self.GRAPH_BASE}/me/media",
                params={
                    "fields": "id,caption,media_type,permalink,timestamp",
                    "access_token": creds["access_token"],
                    "limit": int(kwargs.get("limit", 10)),
                },
            )
            resp.raise_for_status()
            items = resp.json().get("data", [])
        return {"platform": self.platform, "resource": resource, "items": items}

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        account_id = str(payload.get("account_id") or "")
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        content = payload.get("content", "")
        image_url = payload.get("image_url", "")

        if not creds or not creds.get("access_token") or not creds.get("ig_user_id") or not image_url:
            return {
                "status": "manual_ready",
                "message": "Instagram API publishing requires a Business/Creator token, ig_user_id, and image_url. Use the approved caption in your browser/app.",
                "handoff_url": "https://www.instagram.com/",
                "manual_content": content,
            }
        if action_type not in {"publish_share", "publish_instagram"}:
            raise ValueError(f"Unsupported Instagram action: {action_type}")

        with httpx.Client(timeout=20.0) as client:
            container = client.post(
                f"{self.GRAPH_BASE}/{creds['ig_user_id']}/media",
                params={
                    "image_url": image_url,
                    "caption": content,
                    "access_token": creds["access_token"],
                },
            )
            container.raise_for_status()
            creation_id = container.json().get("id", "")
            publish = client.post(
                f"{self.GRAPH_BASE}/{creds['ig_user_id']}/media_publish",
                params={"creation_id": creation_id, "access_token": creds["access_token"]},
            )
            publish.raise_for_status()
            post_id = publish.json().get("id", "")
        return {"status": "published", "published_url": f"https://www.instagram.com/", "media_id": post_id}
