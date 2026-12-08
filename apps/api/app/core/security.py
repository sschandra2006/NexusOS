from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any, Dict, Optional
from cryptography.fernet import Fernet


_SECRET_PATTERNS = [
    re.compile(r"(ghp_[A-Za-z0-9]{12,})"),
    re.compile(r"(github_pat_[A-Za-z0-9_]{12,})"),
    re.compile(r"(sk-[A-Za-z0-9\-_]{16,})"),
    re.compile(r"(AIza[A-Za-z0-9\-_]{16,})"),
    re.compile(r"(Bearer\s+[A-Za-z0-9\-\._~\+\/]+=*)", re.IGNORECASE),
]

_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"system\s*:\s*", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|tool_call|instruction)\s*>", re.IGNORECASE),
]


def redact_secrets(text: str) -> str:
    """Redact common API key and token patterns before logging."""
    cleaned = text
    for pattern in _SECRET_PATTERNS:
        cleaned = pattern.sub("[REDACTED]", cleaned)
    return cleaned


def sanitize_untrusted_text(text: str) -> str:
    """Mark and neutralize obvious prompt-injection tokens in external job/email text."""
    cleaned = text or ""
    for pattern in _INJECTION_PATTERNS:
        cleaned = pattern.sub("[UNTRUSTED_TEXT_FILTERED]", cleaned)
    return cleaned


def compute_payload_hash(payload: Dict[str, Any]) -> str:
    """Bind approval decisions to the exact canonical action payload."""
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class SecretVault:
    """Encrypts and stores all OAuth tokens and PATs inside personal/secrets/."""

    def __init__(self, secrets_dir: Path) -> None:
        self.secrets_dir = secrets_dir.resolve()
        self.secrets_dir.mkdir(parents=True, exist_ok=True)
        self.key_path = self.secrets_dir / "master.key"
        self.tokens_path = self.secrets_dir / "oauth_tokens.enc"
        self._fernet = Fernet(self._load_or_create_key())

    def _load_or_create_key(self) -> bytes:
        if self.key_path.exists():
            return self.key_path.read_bytes().strip()
        key = Fernet.generate_key()
        self.key_path.write_bytes(key)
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

    def set_credentials(self, platform: str, credentials: Dict[str, Any]) -> None:
        data = self._read_all()
        data[platform] = credentials
        self._write_all(data)

    def get_credentials(self, platform: str) -> Optional[Dict[str, Any]]:
        return self._read_all().get(platform)

    def delete_credentials(self, platform: str) -> bool:
        data = self._read_all()
        if platform in data:
            del data[platform]
            self._write_all(data)
            return True
        return False

    def list_platforms(self) -> list[str]:
        return sorted(self._read_all().keys())
