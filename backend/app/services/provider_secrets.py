"""Encryption helpers for provider credentials at rest.

API keys are encrypted with Fernet using a key derived from ``SECRET_KEY`` via
PBKDF2-HMAC-SHA256. The ciphertext is stored as ``v1:<fernet-token>`` so the
format can be migrated later without ambiguity.

Design notes
------------
* ``SECRET_KEY`` never leaves the process and is not stored with the ciphertext.
* The derivation is cached per secret, so listing providers does not pay the
  PBKDF2 cost more than once.
* Decryption failures are surfaced as :class:`SecretDecryptError` instead of
  leaking a cryptography traceback into an API response.
"""
from __future__ import annotations

import base64
import hashlib
import logging
import threading
from typing import Optional

from cryptography.fernet import Fernet, InvalidToken

from app.config import get_settings

logger = logging.getLogger(__name__)

_PREFIX = "v1:"
_SALT = b"omnitrader.llm.providers.v1"
_ITERATIONS = 120_000

_lock = threading.Lock()
_cache: dict[str, Fernet] = {}


class SecretDecryptError(RuntimeError):
    """Raised when stored ciphertext cannot be decrypted with the current key."""


def _fernet() -> Fernet:
    secret = get_settings().SECRET_KEY
    if not secret:
        raise SecretDecryptError("SECRET_KEY is empty; cannot decrypt provider credentials")

    cache_key = hashlib.sha256(secret.encode("utf-8")).hexdigest()
    with _lock:
        cached = _cache.get(cache_key)
        if cached is not None:
            return cached

    derived = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), _SALT, _ITERATIONS, dklen=32)
    fernet = Fernet(base64.urlsafe_b64encode(derived))
    with _lock:
        _cache[cache_key] = fernet
    return fernet


def encrypt_secret(value: str) -> str:
    """Encrypt a plaintext secret. Empty input is stored as an empty string."""
    if value is None:
        value = ""
    if value == "":
        return ""
    token = _fernet().encrypt(value.encode("utf-8")).decode("ascii")
    return _PREFIX + token


def decrypt_secret(token: str) -> str:
    """Decrypt a stored secret, raising :class:`SecretDecryptError` on failure."""
    if not token:
        return ""
    if not token.startswith(_PREFIX):
        raise SecretDecryptError("Unsupported credential format")
    try:
        return _fernet().decrypt(token[len(_PREFIX):].encode("ascii")).decode("utf-8")
    except (InvalidToken, ValueError) as exc:
        raise SecretDecryptError("Stored credential cannot be decrypted (SECRET_KEY changed?)") from exc


def secret_hint(value: Optional[str]) -> str:
    """Return the last four characters for display, without exposing short keys."""
    if not value or len(value) < 12:
        return ""
    return value[-4:]


def clear_cache() -> None:
    """Drop the derivation cache (used by tests and after a SECRET_KEY change)."""
    with _lock:
        _cache.clear()


__all__ = [
    "SecretDecryptError",
    "encrypt_secret",
    "decrypt_secret",
    "secret_hint",
    "clear_cache",
]
