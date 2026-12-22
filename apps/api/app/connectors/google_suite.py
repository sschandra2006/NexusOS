from __future__ import annotations

import base64
import hashlib
import secrets as pysecrets
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlencode
import httpx

from app.connectors.base import PlatformConnector
from app.core.security import SecretVault

GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"

GOOGLE_DEFAULT_SCOPES = [
    "openid",
    "email",
    "profile",
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
    "https://www.googleapis.com/auth/calendar.events",
    "https://www.googleapis.com/auth/drive.readonly",
]


def build_google_pkce_auth_url(
    client_id: str,
    redirect_uri: str,
    scopes: Optional[List[str]] = None,
    state: Optional[str] = None,
) -> Dict[str, Any]:
    """Generate an OAuth 2.0 PKCE authorization URL for Google Suite."""
    if not client_id:
        raise ValueError("GOOGLE_CLIENT_ID is not configured in personal/secrets/.env.local.")
    verifier = pysecrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    chosen_state = state or pysecrets.token_urlsafe(24)
    chosen_scopes = scopes or GOOGLE_DEFAULT_SCOPES
    params = {
        "client_id": client_id,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": " ".join(chosen_scopes),
        "access_type": "offline",
        "prompt": "consent",
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": chosen_state,
    }
    return {
        "auth_url": f"{GOOGLE_AUTH_URL}?{urlencode(params)}",
        "code_verifier": verifier,
        "state": chosen_state,
        "scopes": chosen_scopes,
    }


def exchange_google_code(
    client_id: str,
    client_secret: str,
    redirect_uri: str,
    code: str,
    code_verifier: str,
) -> Dict[str, Any]:
    """Exchange OAuth authorization code + PKCE verifier for access & refresh tokens."""
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "code": code,
                "code_verifier": code_verifier,
                "grant_type": "authorization_code",
                "redirect_uri": redirect_uri,
            },
        )
        resp.raise_for_status()
        data = resp.json()
    expires_in = int(data.get("expires_in", 3600))
    data["expires_at"] = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    return data


def refresh_google_token(
    client_id: str,
    client_secret: str,
    refresh_token: str,
) -> Tuple[str, str]:
    """Refresh an expired Google OAuth access token using the stored refresh token."""
    with httpx.Client(timeout=20.0) as client:
        resp = client.post(
            GOOGLE_TOKEN_URL,
            data={
                "client_id": client_id,
                "client_secret": client_secret,
                "refresh_token": refresh_token,
                "grant_type": "refresh_token",
            },
        )
        resp.raise_for_status()
        data = resp.json()
    expires_in = int(data.get("expires_in", 3600))
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=expires_in)).isoformat()
    return data["access_token"], expires_at


class GmailConnector(PlatformConnector):
    platform = "gmail"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def _cred_key(self, account_id: str = "") -> str:
        return account_id or self.platform

    def get_capabilities(self) -> Dict[str, bool]:
        return {"read_messages": True, "draft_reply": True, "send_email": True, "oauth_refresh": True}

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        if not token:
            raise ValueError("Gmail OAuth access token is required (or use OAuth PKCE flow).")
        extra = credentials.get("extra") or {}
        key = self._cred_key(credentials.get("account_id", ""))
        scopes = extra.get("scopes") or ["gmail.readonly", "gmail.compose"]
        self.secrets.set_credentials(
            key,
            {
                "mode": "oauth",
                "access_token": token,
                "refresh_token": credentials.get("refresh_token", ""),
                "expires_at": extra.get("expires_at"),
                "account_label": account_label or "Gmail",
                "scopes": scopes,
            },
        )
        return {
            "status": "connected",
            "account_label": account_label or "Gmail",
            "scopes": scopes,
            "auth_tier": "oauth",
        }

    def disconnect(self, account_id: str = "") -> Dict[str, Any]:
        self.secrets.delete_credentials(self._cred_key(account_id))
        return {"status": "disconnected"}

    def health_check(self, account_id: str = "") -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        if not creds or not creds.get("access_token"):
            return {"status": "disconnected", "account_label": "", "scopes": []}
        return {
            "status": "connected",
            "account_label": creds.get("account_label", "Gmail"),
            "scopes": creds.get("scopes", []),
            "expires_at": creds.get("expires_at"),
        }

    def read(self, resource: str = "recruitment_emails", **kwargs: Any) -> Dict[str, Any]:
        key = self._cred_key(str(kwargs.get("account_id") or ""))
        creds = self.secrets.get_credentials(key)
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
        key = self._cred_key(str(payload.get("account_id") or ""))
        creds = self.secrets.get_credentials(key)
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

    def _cred_key(self, account_id: str = "") -> str:
        return account_id or self.platform

    def get_capabilities(self) -> Dict[str, bool]:
        return {"read_events": True, "create_event": True, "oauth_refresh": True}

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        if not token:
            raise ValueError("Google Calendar OAuth access token is required.")
        extra = credentials.get("extra") or {}
        key = self._cred_key(credentials.get("account_id", ""))
        scopes = extra.get("scopes") or ["calendar.events"]
        self.secrets.set_credentials(
            key,
            {
                "mode": "oauth",
                "access_token": token,
                "refresh_token": credentials.get("refresh_token", ""),
                "expires_at": extra.get("expires_at"),
                "account_label": account_label or "Google Calendar",
                "scopes": scopes,
            },
        )
        return {
            "status": "connected",
            "account_label": account_label or "Google Calendar",
            "scopes": scopes,
            "auth_tier": "oauth",
        }

    def disconnect(self, account_id: str = "") -> Dict[str, Any]:
        self.secrets.delete_credentials(self._cred_key(account_id))
        return {"status": "disconnected"}

    def health_check(self, account_id: str = "") -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        if not creds or not creds.get("access_token"):
            return {"status": "disconnected", "account_label": "", "scopes": []}
        return {
            "status": "connected",
            "account_label": creds.get("account_label", "Google Calendar"),
            "scopes": creds.get("scopes", []),
            "expires_at": creds.get("expires_at"),
        }

    def read(self, resource: str = "upcoming_events", **kwargs: Any) -> Dict[str, Any]:
        key = self._cred_key(str(kwargs.get("account_id") or ""))
        creds = self.secrets.get_credentials(key)
        if not creds or not creds.get("access_token"):
            raise ValueError("Google Calendar is not connected.")
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                "https://www.googleapis.com/calendar/v3/calendars/primary/events",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                params={
                    "maxResults": int(kwargs.get("limit", 10)),
                    "singleEvents": True,
                    "orderBy": "startTime",
                    "timeMin": datetime.now(timezone.utc).isoformat(),
                },
            )
            resp.raise_for_status()
            items = [
                {
                    "id": ev.get("id", ""),
                    "summary": ev.get("summary", ""),
                    "start": ev.get("start", {}).get("dateTime") or ev.get("start", {}).get("date", ""),
                    "hangoutLink": ev.get("hangoutLink", ""),
                    "htmlLink": ev.get("htmlLink", ""),
                }
                for ev in resp.json().get("items", [])
            ]
        return {"platform": self.platform, "resource": resource, "items": items}

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        key = self._cred_key(str(payload.get("account_id") or ""))
        creds = self.secrets.get_credentials(key)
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


class GoogleDriveConnector(PlatformConnector):
    """Google Drive / Docs / Sheets read & prepare connector via OAuth."""

    platform = "drive"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def _cred_key(self, account_id: str = "") -> str:
        return account_id or self.platform

    def get_capabilities(self) -> Dict[str, bool]:
        return {"list_files": True, "read_metadata": True, "oauth_refresh": True}

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        if not token:
            raise ValueError("Google Drive OAuth access token is required.")
        extra = credentials.get("extra") or {}
        key = self._cred_key(credentials.get("account_id", ""))
        scopes = extra.get("scopes") or ["drive.readonly"]
        self.secrets.set_credentials(
            key,
            {
                "mode": "oauth",
                "access_token": token,
                "refresh_token": credentials.get("refresh_token", ""),
                "expires_at": extra.get("expires_at"),
                "account_label": account_label or "Google Drive",
                "scopes": scopes,
            },
        )
        return {
            "status": "connected",
            "account_label": account_label or "Google Drive",
            "scopes": scopes,
            "auth_tier": "oauth",
        }

    def disconnect(self, account_id: str = "") -> Dict[str, Any]:
        self.secrets.delete_credentials(self._cred_key(account_id))
        return {"status": "disconnected"}

    def health_check(self, account_id: str = "") -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        if not creds or not creds.get("access_token"):
            return {"status": "disconnected", "account_label": "", "scopes": []}
        return {
            "status": "connected",
            "account_label": creds.get("account_label", "Google Drive"),
            "scopes": creds.get("scopes", []),
            "expires_at": creds.get("expires_at"),
        }

    def read(self, resource: str = "files", **kwargs: Any) -> Dict[str, Any]:
        key = self._cred_key(str(kwargs.get("account_id") or ""))
        creds = self.secrets.get_credentials(key)
        if not creds or not creds.get("access_token"):
            raise ValueError("Google Drive is not connected.")
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                "https://www.googleapis.com/drive/v3/files",
                headers={"Authorization": f"Bearer {creds['access_token']}"},
                params={
                    "pageSize": int(kwargs.get("limit", 15)),
                    "fields": "files(id,name,mimeType,modifiedTime,webViewLink)",
                },
            )
            resp.raise_for_status()
            items = resp.json().get("files", [])
        return {"platform": self.platform, "resource": resource, "items": items}

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "status": "manual_ready",
            "message": "Drive write operations require explicit Drive write scope; open the file link directly or re-authorize.",
            "action_type": action_type,
        }
