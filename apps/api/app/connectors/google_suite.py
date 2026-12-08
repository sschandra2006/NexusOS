from __future__ import annotations

import base64
from email.message import EmailMessage
from typing import Any, Dict, List
import httpx

from app.connectors.base import PlatformConnector
from app.core.security import SecretVault


class GmailConnector(PlatformConnector):
    platform = "gmail"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def get_capabilities(self) -> Dict[str, bool]:
        return {"read_messages": True, "draft_reply": True, "send_email": True}

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        if not token:
            raise ValueError("Gmail OAuth access token is required.")
        self.secrets.set_credentials(
            self.platform,
            {
                "access_token": token,
                "refresh_token": credentials.get("refresh_token", ""),
                "account_label": account_label or "Gmail",
                "scopes": ["gmail.readonly", "gmail.compose"],
            },
        )
        return {
            "status": "connected",
            "account_label": account_label or "Gmail",
            "scopes": ["gmail.readonly", "gmail.compose"],
        }

    def disconnect(self) -> Dict[str, Any]:
        self.secrets.delete_credentials(self.platform)
        return {"status": "disconnected"}

    def health_check(self) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds or not creds.get("access_token"):
            return {"status": "disconnected", "account_label": "", "scopes": []}
        return {
            "status": "connected",
            "account_label": creds.get("account_label", "Gmail"),
            "scopes": creds.get("scopes", []),
        }

    def read(self, resource: str = "recruitment_emails", **kwargs: Any) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds or not creds.get("access_token"):
            raise ValueError("Gmail is not connected.")
        token = creds["access_token"]
        query = kwargs.get(
            "q",
            "interview OR application OR recruiter OR offer OR coding assessment",
        )
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages",
                headers={"Authorization": f"Bearer {token}"},
                params={"q": query, "maxResults": int(kwargs.get("limit", 10))},
            )
            resp.raise_for_status()
            messages = resp.json().get("messages", [])
            items: List[Dict[str, Any]] = []
            for msg in messages[:10]:
                detail = client.get(
                    f"https://gmail.googleapis.com/gmail/v1/users/me/messages/{msg['id']}",
                    headers={"Authorization": f"Bearer {token}"},
                    params={"format": "metadata", "metadataHeaders": ["From", "Subject", "Date"]},
                )
                if detail.status_code != 200:
                    continue
                payload = detail.json()
                headers = {
                    h["name"].lower(): h["value"]
                    for h in payload.get("payload", {}).get("headers", [])
                }
                items.append(
                    {
                        "id": msg["id"],
                        "sender": headers.get("from", ""),
                        "subject": headers.get("subject", "(No Subject)"),
                        "date": headers.get("date", ""),
                        "snippet": payload.get("snippet", ""),
                    }
                )
        return {"platform": self.platform, "resource": resource, "items": items}

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds or not creds.get("access_token"):
            return {
                "status": "manual_ready",
                "message": "Gmail is not connected; copy this reply manually.",
                "manual_content": payload.get("body", ""),
            }
        if action_type != "send_email":
            raise ValueError(f"Unsupported Gmail action: {action_type}")

        msg = EmailMessage()
        msg["To"] = payload["to"]
        msg["Subject"] = payload["subject"]
        msg.set_content(payload["body"])
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")

        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://gmail.googleapis.com/gmail/v1/users/me/messages/send",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                json={"raw": raw},
            )
            resp.raise_for_status()
            data = resp.json()
        return {"status": "sent", "message_id": data.get("id", "")}


class GoogleCalendarConnector(PlatformConnector):
    platform = "calendar"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def get_capabilities(self) -> Dict[str, bool]:
        return {"read_events": True, "create_event": True}

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        if not token:
            raise ValueError("Google Calendar OAuth access token is required.")
        self.secrets.set_credentials(
            self.platform,
            {
                "access_token": token,
                "refresh_token": credentials.get("refresh_token", ""),
                "account_label": account_label or "Google Calendar",
                "scopes": ["calendar.events"],
            },
        )
        return {
            "status": "connected",
            "account_label": account_label or "Google Calendar",
            "scopes": ["calendar.events"],
        }

    def disconnect(self) -> Dict[str, Any]:
        self.secrets.delete_credentials(self.platform)
        return {"status": "disconnected"}

    def health_check(self) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds or not creds.get("access_token"):
            return {"status": "disconnected", "account_label": "", "scopes": []}
        return {
            "status": "connected",
            "account_label": creds.get("account_label", "Google Calendar"),
            "scopes": creds.get("scopes", []),
        }

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds or not creds.get("access_token"):
            return {
                "status": "manual_ready",
                "message": "Google Calendar is not connected; add this interview event manually.",
                "manual_content": payload,
            }
        if action_type != "create_calendar_event":
            raise ValueError(f"Unsupported Calendar action: {action_type}")

        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                json={
                    "summary": payload["summary"],
                    "description": payload.get("description", ""),
                    "start": {"dateTime": payload["start_iso"]},
                    "end": {"dateTime": payload["end_iso"]},
                },
            )
            resp.raise_for_status()
            data = resp.json()
        return {"status": "created", "event_url": data.get("htmlLink", "")}
