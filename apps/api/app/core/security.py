from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from cryptography.fernet import Fernet


_SECRET_PATTERNS = [
    re.compile(r"(ghp_[A-Za-z0-9]{12,})"),
    re.compile(r"(github_pat_[A-Za-z0-9_]{12,})"),
    re.compile(r"(gho_[A-Za-z0-9]{12,})"),
    re.compile(r"(sk-[A-Za-z0-9\-_]{16,})"),
    re.compile(r"(gsk_[A-Za-z0-9\-_]{12,})"),  # Groq API keys
    re.compile(r"(AIza[A-Za-z0-9\-_]{16,})"),
    re.compile(r"(ya29\.[A-Za-z0-9\-_]{16,})"),
    re.compile(r"(EAA[A-Za-z0-9]{20,})"),  # Meta/Instagram Graph API tokens
    re.compile(r"(cf_[A-Za-z0-9\-_]{16,})"),  # Cloudflare scoped tokens
    re.compile(r"(Bearer\s+[A-Za-z0-9\-\._~\+\/]+=*)", re.IGNORECASE),
    re.compile(r"((?:password|passwd|secret|api_key|access_token|refresh_token|token|cookie)\s*[:=]\s*['\"]?)([^\s'\",;]{4,})", re.IGNORECASE),
]

_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"system\s*:\s*", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|tool_call|instruction)\s*>", re.IGNORECASE),
]

HARD_GATED_ACTIONS = {
    "payment",
    "billing_change",
    "security_setting",
    "password_change",
    "delete_account",
    "delete_repo",
    "delete_zone",
    "delete_dns",
    "delete_bucket",
    "force_push",
    "send_email",
    "publish_share",
    "publish_instagram",
    "submit_application",
    "cloudflare_deploy",
}

SENSITIVE_TEXT_KEYWORDS = [
    "password",
    "passcode",
    "one-time code",
    "2fa",
    "otp",
    "credit card",
    "cvv",
    "bank account",
    "wire transfer",
    "billing",
    "uac",
    "administrator",
    "rm -rf",
    "format c:",
    "delete account",
    "revoke access",
]

KEYRING_SERVICE_NAME = "NexusOS.Vault"


def redact_secrets(text: str) -> str:
    """Redact common API keys, OAuth tokens, passwords, and cookies before logging."""
    cleaned = text or ""
    for idx, pattern in enumerate(_SECRET_PATTERNS):
        if idx == len(_SECRET_PATTERNS) - 1:
            cleaned = pattern.sub(r"\1[REDACTED]", cleaned)
        else:
            cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def redact_dict(data: Any) -> Any:
    """Recursively redact sensitive keys and secret patterns in dicts/lists."""
    sensitive_keys = {
        "access_token",
        "refresh_token",
        "api_key",
        "client_secret",
        "password",
        "passwd",
        "secret",
        "cookie",
        "cookies",
        "authorization",
        "raw_token",
        "master_key",
        "token",
    }
    if isinstance(data, dict):
        out: Dict[str, Any] = {}
        for k, v in data.items():
            if str(k).lower() in sensitive_keys:
                out[k] = "[REDACTED]" if v else ""
            else:
                out[k] = redact_dict(v)
        return out
    if isinstance(data, list):
        return [redact_dict(item) for item in data]
    if isinstance(data, str):
        return redact_secrets(data)
    return data


def sanitize_untrusted_text(text: str) -> str:
    """Mark and neutralize obvious prompt-injection tokens in external job/email/screen text."""
    cleaned = text or ""
    for pattern in _INJECTION_PATTERNS:
        cleaned = pattern.sub("[UNTRUSTED_TEXT_FILTERED]", cleaned)
    return cleaned


def compute_payload_hash(payload: Dict[str, Any]) -> str:
    """Bind approval decisions to the exact canonical action payload."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def compute_bytes_sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def compute_expiry_iso(ttl_seconds: int = 300) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=max(1, ttl_seconds))).isoformat()


def is_expired_iso(iso_ts: Optional[str]) -> bool:
    if not iso_ts:
        return False
    try:
        target = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        if target.tzinfo is None:
            target = target.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) > target
    except ValueError:
        return True


def classify_risk_tier(action_type: str, target_platform: str = "") -> str:
    """Classify an action as 'low', 'medium', 'high', or 'critical'."""
    act = (action_type or "").lower().strip()
    if act in {
        "payment",
        "billing_change",
        "security_setting",
        "password_change",
        "delete_account",
        "delete_repo",
        "delete_repository",
        "delete_zone",
        "delete_bucket",
        "force_push",
    } or any(
        tok in act
        for tok in (
            "delete_",
            "destroy_",
            "drop_",
            "password",
            "payment",
            "billing",
            "transfer_money",
            "force_push",
            "revoke_all",
        )
    ):
        return "critical"
    if act in {
        "send_email",
        "publish_share",
        "publish_instagram",
        "submit_application",
        "cloudflare_dns_update",
        "cloudflare_deploy",
        "delete_dns",
        "update_github_readme",
        "desktop_act",
        "browser_submit",
    }:
        return "high"
    if act in {"create_calendar_event", "create_draft", "browser_fill", "antigravity_task"}:
        return "medium"
    return "low"


def is_remote_approvable(risk_tier: str) -> bool:
    """Only low/medium/selected high actions can be approved remotely; critical requires physical local confirmation."""
    return (risk_tier or "").lower() not in {"critical"}


_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})
_PROXY_HEADERS = (
    "x-forwarded-for",
    "x-forwarded-host",
    "forwarded",
    "tailscale-user-login",
    "cf-connecting-ip",
)


def is_true_loopback_request(request: Any) -> bool:
    """Return True ONLY for direct local requests (never reverse-proxied Tailscale/Cloudflare calls)."""
    client_host = (request.client.host if getattr(request, "client", None) else "").strip().lower()
    if client_host not in _LOOPBACK_HOSTS:
        return False
    headers = getattr(request, "headers", {}) or {}
    for h in _PROXY_HEADERS:
        if headers.get(h):
            return False
    host_hdr = str(headers.get("host") or "").strip().lower()
    if host_hdr:
        # Strip optional :port while preserving bracketed IPv6 [::1]
        if host_hdr.startswith("["):
            host_only = host_hdr.split("]", 1)[0].lstrip("[")
        else:
            host_only = host_hdr.split(":", 1)[0]
        if host_only not in _LOOPBACK_HOSTS:
            return False
    return True


class KeyringBackend:
    """Wrapper over Windows Credential Manager / macOS Keychain via keyring with memory-only fallback."""

    def __init__(self, enabled: bool = True, service_name: str = KEYRING_SERVICE_NAME) -> None:
        self.service_name = service_name
        self._memory: Dict[str, str] = {}
        self.available = False
        self.backend_name = "memory_only"
        if enabled:
            try:
                import keyring  # type: ignore

                backend = keyring.get_keyring()
                name = type(backend).__name__
                # Avoid insecure fail/null backends
                if "Fail" not in name and "Null" not in name:
                    self._keyring = keyring
                    self.available = True
                    self.backend_name = name
                else:
                    self._keyring = None
            except Exception:
                self._keyring = None
        else:
            self._keyring = None

    def get_secret(self, key: str) -> Optional[str]:
        if self.available and self._keyring is not None:
            try:
                val = self._keyring.get_password(self.service_name, key)
                if val is not None:
                    return val
            except Exception:
                pass
        return self._memory.get(key)

    def set_secret(self, key: str, value: str) -> str:
        if self.available and self._keyring is not None:
            try:
                self._keyring.set_password(self.service_name, key, value)
                return self.backend_name
            except Exception:
                pass
        self._memory[key] = value
        return "memory_only"

    def delete_secret(self, key: str) -> None:
        if self.available and self._keyring is not None:
            try:
                self._keyring.delete_password(self.service_name, key)
            except Exception:
                pass
        self._memory.pop(key, None)

    def status(self) -> Dict[str, Any]:
        return {
            "keyring_available": self.available,
            "backend": self.backend_name,
            "service": self.service_name,
        }


class SecretVault:
    """Encrypts and stores all OAuth tokens and PATs inside personal/secrets/, keyed via OS keyring when available."""

    def __init__(self, secrets_dir: Path, use_keyring: bool = True) -> None:
        self.secrets_dir = secrets_dir.resolve()
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        self.key_path = self.secrets_dir / "master.key"
        self.tokens_path = self.secrets_dir / "oauth_tokens.enc"
        self.keyring = KeyringBackend(enabled=use_keyring)
        self._fernet = Fernet(self._load_or_create_key())
        self._frozen = False

    def _load_or_create_key(self) -> bytes:
        if self.key_path.exists():
            key = self.key_path.read_bytes().strip()
            if self.keyring.available:
                self.keyring.set_secret("master_key", key.decode("ascii"))
            return key
        kr_val = self.keyring.get_secret("master_key")
        if kr_val:
            key = kr_val.encode("ascii")
            self.key_path.write_bytes(key)
            return key
        key = Fernet.generate_key()
        self.key_path.write_bytes(key)
        if self.keyring.available:
            self.keyring.set_secret("master_key", key.decode("ascii"))
        return key

    def _read_all(self) -> Dict[str, Dict[str, Any]]:
        if not self.tokens_path.exists():
            return {}
        encrypted = self.tokens_path.read_bytes()
        if not encrypted:
            return {}
        decrypted = self._fernet.decrypt(encrypted)
        return json.loads(decrypted.decode("utf-8"))

    def _write_all(self, data: Dict[str, Dict[str, Any]]) -> None:
        raw = json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")
        self.tokens_path.write_bytes(self._fernet.encrypt(raw))

    def set_credentials(self, key: str, credentials: Dict[str, Any]) -> None:
        if self._frozen:
            raise ValueError("Vault is frozen (Panic Revoke active). Unfreeze before writing credentials.")
        data = self._read_all()
        data[key] = credentials
        self._write_all(data)

    def get_credentials(self, key: str) -> Optional[Dict[str, Any]]:
        if self._frozen:
            return None
        return self._read_all().get(key)

    def get_credentials_meta(self, key: str) -> Dict[str, Any]:
        """Return non-secret metadata only — safe for MCP/UI inspection."""
        data = self._read_all().get(key)
        if not data:
            return {"stored": False, "frozen": self._frozen, "storage": self.keyring.backend_name}
        return {
            "stored": True,
            "frozen": self._frozen,
            "mode": data.get("mode", "token"),
            "account_label": data.get("account_label", ""),
            "scopes": data.get("scopes", []),
            "has_access_token": bool(data.get("access_token")),
            "has_refresh_token": bool(data.get("refresh_token")),
            "expires_at": data.get("expires_at"),
            "storage": f"fernet+{self.keyring.backend_name}",
        }

    def delete_credentials(self, key: str) -> bool:
        if self._frozen:
            raise ValueError("Vault is frozen (Panic Revoke active). Unfreeze before modifying credentials.")
        data = self._read_all()
        if key in data:
            del data[key]
            self._write_all(data)
            return True
        return False

    def list_platforms(self) -> List[str]:
        return sorted(self._read_all().keys())

    def set_frozen(self, frozen: bool) -> None:
        self._frozen = frozen

    def is_frozen(self) -> bool:
        return self._frozen

    def panic_purge_memory(self) -> Dict[str, Any]:
        """Freeze vault credential reads/writes immediately and purge in-memory keyring entries."""
        self._frozen = True
        keys = list(self.keyring._memory.keys())
        for k in keys:
            self.keyring._memory.pop(k, None)
        return {"frozen": True, "purged_memory_keys": len(keys)}
