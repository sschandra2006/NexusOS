from __future__ import annotations

from typing import Any, Dict
import httpx

from app.connectors.base import PlatformConnector
from app.core.security import SecretVault


class LinkedInConnector(PlatformConnector):
    platform = "linkedin"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def get_capabilities(self) -> Dict[str, bool]:
        return {
            "read_profile": True,
            "publish_post": True,
            "manual_fallback": True,
        }

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        extra = credentials.get("extra") or {}
        if not token:
            # Allow saving manual-only mode cleanly when user doesn't have LinkedIn OAuth app yet
            self.secrets.set_credentials(
                self.platform,
                {
                    "mode": "manual_only",
                    "account_label": account_label or "LinkedIn (Manual Handoff)",
                    "profile_url": extra.get("profile_url", ""),
                },
            )
            return {
                "status": "manual_only",
                "account_label": account_label or "LinkedIn (Manual Handoff)",
                "scopes": [],
            }

        author_urn = extra.get("author_urn", "")
        label = account_label
        if not author_urn:
            with httpx.Client(timeout=15.0) as client:
                resp = client.get(
                    "https://api.linkedin.com/v2/userinfo",
                    headers={"Authorization": f"Bearer {token}"},
                )
                if resp.status_code == 200:
                    info = resp.json()
                    sub = info.get("sub", "")
                    if sub:
                        author_urn = f"urn:li:person:{sub}"
                    label = label or info.get("name", "") or info.get("email", "")

        self.secrets.set_credentials(
            self.platform,
            {
                "mode": "oauth",
                "access_token": token,
                "author_urn": author_urn,
                "account_label": label or "LinkedIn",
                "scopes": ["w_member_social"],
            },
        )
        return {
            "status": "connected",
            "account_label": label or "LinkedIn",
            "scopes": ["w_member_social"],
        }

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
                "account_label": creds.get("account_label", "LinkedIn (Manual)"),
                "scopes": [],
            }
        return {
            "status": "connected",
            "account_label": creds.get("account_label", "LinkedIn"),
            "scopes": creds.get("scopes", ["w_member_social"]),
        }

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        if action_type != "publish_share":
            raise ValueError(f"Unsupported LinkedIn action: {action_type}")

        creds = self.secrets.get_credentials(self.platform)
        content = payload.get("content", "")
        if not creds or not creds.get("access_token") or not creds.get("author_urn"):
            return {
                "status": "manual_ready",
                "message": "LinkedIn API OAuth token/author URN not configured. Copy the approved post and publish directly on LinkedIn.",
                "handoff_url": "https://www.linkedin.com/feed/?shareActive=true",
                "manual_content": content,
            }

        body = {
            "author": creds["author_urn"],
            "lifecycleState": "PUBLISHED",
            "specificContent": {
                "com.linkedin.ugc.ShareContent": {
                    "shareCommentary": {"text": content},
                    "shareMediaCategory": "NONE",
                }
            },
            "visibility": {"com.linkedin.ugc.MemberNetworkVisibility": "PUBLIC"},
        }
        with httpx.Client(timeout=20.0) as client:
            resp = client.post(
                "https://api.linkedin.com/v2/ugcPosts",
                headers={
                    "Authorization": f"Bearer {creds['access_token']}",
                    "X-Restli-Protocol-Version": "2.0.0",
                },
                json=body,
            )
            resp.raise_for_status()
            post_id = resp.headers.get("x-restli-id", "") or resp.json().get("id", "")
        return {
            "status": "published",
            "published_url": f"https://www.linkedin.com/feed/update/{post_id}" if post_id else "https://www.linkedin.com/feed/",
        }
