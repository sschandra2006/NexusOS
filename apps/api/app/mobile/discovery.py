from __future__ import annotations

"""
Phone-Link-style Local mDNS Auto-Discovery (`_nexus._tcp.local.`) & 1-Time Pairing Code Manager.

Security guarantees:
- TXT records NEVER contain auth tokens, E2EE keys, usernames, or private paths.
- 6-digit pairing codes expire in 5 minutes, lock out after 5 wrong guesses, and are
  single-use (consumed atomically on exchange).
- Graceful fallback if optional `zeroconf` package is not installed.
"""

import hashlib
import secrets
import socket
import threading
import time
from typing import Any, Dict, Optional

SERVICE_TYPE = "_nexus._tcp.local."
PAIR_CODE_TTL_SEC = 300.0
MAX_PAIR_ATTEMPTS = 5


def compute_device_fingerprint(vault_dir_str: str, port: int) -> str:
    """Deterministic short non-sensitive ID for identifying this desktop on LAN."""
    seed = f"{socket.gethostname()}:{port}:{vault_dir_str}".encode("utf-8", errors="ignore")
    return hashlib.sha256(seed).hexdigest()[:12]


def detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


class PairingCodeManager:
    """Single-use, expiring 6-digit pairing code manager (in-memory only)."""

    def __init__(self, ttl_sec: float = PAIR_CODE_TTL_SEC, max_attempts: int = MAX_PAIR_ATTEMPTS) -> None:
        self._lock = threading.Lock()
        self._ttl_sec = ttl_sec
        self._max_attempts = max_attempts
        self._code: str = ""
        self._expires_at: float = 0.0
        self._attempts: int = 0

    def issue(self) -> Dict[str, Any]:
        with self._lock:
            code = f"{secrets.randbelow(1_000_000):06d}"
            self._code = code
            self._expires_at = time.monotonic() + self._ttl_sec
            self._attempts = 0
            return {
                "code": code,
                "expires_in_sec": int(self._ttl_sec),
            }

    def exchange(self, candidate: str) -> bool:
        provided = "".join(ch for ch in (candidate or "") if ch.isdigit())
        with self._lock:
            if not self._code or time.monotonic() > self._expires_at:
                self._code = ""
                return False
            if self._attempts >= self._max_attempts:
                self._code = ""
                return False
            if len(provided) == 6 and secrets.compare_digest(provided, self._code):
                self._code = ""
                self._attempts = 0
                return True
            self._attempts += 1
            if self._attempts >= self._max_attempts:
                self._code = ""
            return False

    def has_active_code(self) -> bool:
        with self._lock:
            return bool(self._code and time.monotonic() <= self._expires_at)


class NexusMdnsAdvertiser:
    """Optional mDNS advertiser broadcasting secret-free `_nexus._tcp.local.` metadata."""

    def __init__(self, *, port: int, fingerprint: str, has_relay: bool = False, enabled: bool = True) -> None:
        self.port = int(port)
        self.fingerprint = fingerprint
        self.has_relay = bool(has_relay)
        self.enabled = bool(enabled)
        self._zc = None
        self._info = None
        self._running = False
        self._error = ""

    def start(self) -> Dict[str, Any]:
        if not self.enabled:
            return self.status()
        if self._running:
            return self.status()
        try:
            from zeroconf import ServiceInfo, Zeroconf  # type: ignore
        except ImportError:
            self._error = "zeroconf_not_installed"
            return self.status()
        try:
            lan_ip = detect_lan_ip()
            service_name = f"nexus-{self.fingerprint}.{SERVICE_TYPE}"
            # Strictly secret-free TXT properties only!
            props = {
                b"v": b"1",
                b"fp": self.fingerprint.encode("ascii"),
                b"relay": b"1" if self.has_relay else b"0",
                b"fts5": b"1",
            }
            self._info = ServiceInfo(
                SERVICE_TYPE,
                service_name,
                addresses=[socket.inet_aton(lan_ip)],
                port=self.port,
                properties=props,
                server=f"nexus-{self.fingerprint}.local.",
            )
            self._zc = Zeroconf()
            self._zc.register_service(self._info)
            self._running = True
            self._error = ""
        except Exception as exc:
            self._error = str(exc)[:120]
            self.stop()
        return self.status()

    def stop(self) -> None:
        zc, info = self._zc, self._info
        self._zc = None
        self._info = None
        self._running = False
        if zc is not None:
            try:
                if info is not None:
                    zc.unregister_service(info)
            except Exception:
                pass
            try:
                zc.close()
            except Exception:
                pass

    def status(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "running": self._running,
            "service_type": SERVICE_TYPE,
            "fingerprint": self.fingerprint,
            "error": self._error,
        }
