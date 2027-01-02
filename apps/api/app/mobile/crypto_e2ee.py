from __future__ import annotations

"""
Optional End-to-End Encryption (AES-256-GCM) for NEXUS Mobile <-> Desktop Relay.

Uses the existing `payload_enc` + `nonce` columns in `apps/relay/schema.sql` so
the Cloudflare Worker + D1 only ever stores opaque ciphertext when enabled.
"""

import base64
import os
from typing import Tuple

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

KEY_BYTES = 32
NONCE_BYTES = 12


def generate_e2ee_key() -> str:
    """Generate a URL-safe base64 256-bit symmetric key."""
    return base64.urlsafe_b64encode(os.urandom(KEY_BYTES)).decode("ascii")


def _decode_key(key_b64: str) -> bytes:
    raw = (key_b64 or "").strip()
    pad = "=" * (-len(raw) % 4)
    key = base64.urlsafe_b64decode((raw + pad).encode("ascii"))
    if len(key) != KEY_BYTES:
        raise ValueError(f"E2EE key must decode to {KEY_BYTES} bytes, got {len(key)}.")
    return key


def encrypt_command(plaintext: str, key_b64: str) -> Tuple[str, str]:
    """Return `(ciphertext_b64, nonce_b64)` encrypted with AES-256-GCM."""
    aes = AESGCM(_decode_key(key_b64))
    nonce = os.urandom(NONCE_BYTES)
    ct = aes.encrypt(nonce, (plaintext or "").encode("utf-8"), None)
    return (
        base64.urlsafe_b64encode(ct).decode("ascii"),
        base64.urlsafe_b64encode(nonce).decode("ascii"),
    )


def decrypt_command(ciphertext_b64: str, nonce_b64: str, key_b64: str) -> str:
    """Decrypt `(ciphertext_b64, nonce_b64)` using AES-256-GCM (raises on tamper)."""
    aes = AESGCM(_decode_key(key_b64))
    cpad = "=" * (-len(ciphertext_b64) % 4)
    npad = "=" * (-len(nonce_b64) % 4)
    ct = base64.urlsafe_b64decode((ciphertext_b64 + cpad).encode("ascii"))
    nonce = base64.urlsafe_b64decode((nonce_b64 + npad).encode("ascii"))
    if len(nonce) != NONCE_BYTES:
        raise ValueError(f"Invalid GCM nonce length: {len(nonce)}.")
    return aes.decrypt(nonce, ct, None).decode("utf-8")


def encrypt_bytes(data: bytes, key_b64: str) -> Tuple[bytes, str]:
    """Return `(ciphertext_bytes, nonce_b64)` encrypted with AES-256-GCM."""
    aes = AESGCM(_decode_key(key_b64))
    nonce = os.urandom(NONCE_BYTES)
    ct = aes.encrypt(nonce, data, None)
    return ct, base64.urlsafe_b64encode(nonce).decode("ascii")


def decrypt_bytes(ciphertext: bytes, nonce_b64: str, key_b64: str) -> bytes:
    """Decrypt `(ciphertext_bytes, nonce_b64)` using AES-256-GCM (raises on tamper)."""
    aes = AESGCM(_decode_key(key_b64))
    npad = "=" * (-len(nonce_b64) % 4)
    nonce = base64.urlsafe_b64decode((nonce_b64 + npad).encode("ascii"))
    if len(nonce) != NONCE_BYTES:
        raise ValueError(f"Invalid GCM nonce length: {len(nonce)}.")
    return aes.decrypt(nonce, ciphertext, None)
