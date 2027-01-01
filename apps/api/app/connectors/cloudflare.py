from __future__ import annotations

from typing import Any, Dict, List
import httpx

from app.connectors.base import PlatformConnector
from app.core.security import SecretVault


class CloudflareConnector(PlatformConnector):
    """Tier 1 Cloudflare connector using least-privilege Scoped API Tokens (never Global API Key)."""

    platform = "cloudflare"
    API_BASE = "https://api.cloudflare.com/client/v4"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def _cred_key(self, account_id: str = "") -> str:
        return account_id or self.platform

    def get_capabilities(self) -> Dict[str, bool]:
        return {
            "read_zones": True,
            "read_dns": True,
            "update_dns": True,
            "read_workers": True,
            "read_pages": True,
            "read_d1_r2": True,
        }

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        extra = credentials.get("extra") or {}
        account_id = (credentials.get("account_id") or "").strip()
        cf_account_id = (extra.get("cf_account_id") or "").strip()

        if not token:
            raise ValueError("Cloudflare scoped API token is required (do NOT use Global API Key).")
        if extra.get("global_api_key") or (len(token) == 37 and extra.get("email")):
            raise ValueError("Global API Key is blocked for security. Create a least-privilege Scoped API Token in Cloudflare.")

        scopes: List[str] = extra.get("scopes") or ["zones:read", "dns:read"]
        if extra.get("verify", True):
            try:
                with httpx.Client(timeout=15.0) as client:
                    resp = client.get(
                        f"{self.API_BASE}/user/tokens/verify",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    if resp.status_code == 200:
                        data = resp.json()
                        if not data.get("success"):
                            raise ValueError("Cloudflare token verification returned failure.")
                    elif resp.status_code in {401, 403}:
                        raise ValueError(f"Cloudflare token rejected (HTTP {resp.status_code}). Check token permissions.")
                    else:
                        raise ValueError(f"Cloudflare token verification failed (HTTP {resp.status_code}).")
            except ValueError:
                raise
            except Exception:
                # Allow offline storage if user explicitly saves behind a captive/offline environment
                pass

        key = self._cred_key(account_id)
        self.secrets.set_credentials(
            key,
            {
                "mode": "scoped_token",
                "access_token": token,
                "cf_account_id": cf_account_id,
                "account_label": account_label or "Cloudflare",
                "scopes": scopes,
            },
        )
        return {
            "status": "connected",
            "account_label": account_label or "Cloudflare",
            "scopes": scopes,
            "auth_tier": "scoped_token",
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
            "account_label": creds.get("account_label", "Cloudflare"),
            "scopes": creds.get("scopes", ["zones:read"]),
        }

    def read(self, resource: str = "zones", **kwargs: Any) -> Dict[str, Any]:
        account_id = str(kwargs.get("account_id") or "")
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        if not creds or not creds.get("access_token"):
            raise ValueError("Cloudflare is not connected.")
        headers = {"Authorization": f"Bearer {creds['access_token']}"}
        cf_account_id = str(kwargs.get("cf_account_id") or creds.get("cf_account_id") or "")

        with httpx.Client(timeout=15.0) as client:
            if resource == "zones":
                resp = client.get(f"{self.API_BASE}/zones", headers=headers, params={"per_page": 50})
                resp.raise_for_status()
                items = [
                    {
                        "id": z.get("id", ""),
                        "name": z.get("name", ""),
                        "status": z.get("status", ""),
                        "name_servers": z.get("name_servers", []),
                    }
                    for z in resp.json().get("result", [])
                ]
                return {"platform": self.platform, "resource": resource, "items": items}

            if resource == "dns_records":
                zone_id = str(kwargs.get("zone_id") or "")
                if not zone_id:
                    raise ValueError("zone_id is required to read DNS records.")
                resp = client.get(
                    f"{self.API_BASE}/zones/{zone_id}/dns_records",
                    headers=headers,
                    params={"per_page": 100},
                )
                resp.raise_for_status()
                items = [
                    {
                        "id": r.get("id", ""),
                        "type": r.get("type", ""),
                        "name": r.get("name", ""),
                        "content": r.get("content", ""),
                        "proxied": r.get("proxied", False),
                        "ttl": r.get("ttl", 1),
                    }
                    for r in resp.json().get("result", [])
                ]
                return {"platform": self.platform, "resource": resource, "items": items}

            if resource in {"workers", "pages"} and cf_account_id:
                endpoint = (
                    f"{self.API_BASE}/accounts/{cf_account_id}/workers/scripts"
                    if resource == "workers"
                    else f"{self.API_BASE}/accounts/{cf_account_id}/pages/projects"
                )
                resp = client.get(endpoint, headers=headers)
                resp.raise_for_status()
                return {"platform": self.platform, "resource": resource, "items": resp.json().get("result", [])}

        return {"platform": self.platform, "resource": resource, "items": []}

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        account_id = str(payload.get("account_id") or "")
        creds = self.secrets.get_credentials(self._cred_key(account_id))
        if not creds or not creds.get("access_token"):
            raise ValueError("Cloudflare is not connected.")

        if action_type != "cloudflare_dns_update":
            raise ValueError(f"Unsupported Cloudflare approved action: {action_type}")

        zone_id = payload.get("zone_id", "")
        if not zone_id:
            raise ValueError("zone_id is required.")

        record_id = payload.get("record_id", "")
        body = {
            "type": payload.get("record_type", "A"),
            "name": payload["name"],
            "content": payload["content"],
            "proxied": bool(payload.get("proxied", False)),
            "ttl": int(payload.get("ttl", 1)),
        }
        headers = {"Authorization": f"Bearer {creds['access_token']}"}
        with httpx.Client(timeout=20.0) as client:
            if record_id:
                resp = client.put(
                    f"{self.API_BASE}/zones/{zone_id}/dns_records/{record_id}",
                    headers=headers,
                    json=body,
                )
            else:
                resp = client.post(
                    f"{self.API_BASE}/zones/{zone_id}/dns_records",
                    headers=headers,
                    json=body,
                )
            resp.raise_for_status()
            data = resp.json().get("result", {})
        return {"status": "updated", "record_id": data.get("id", ""), "name": data.get("name", "")}
