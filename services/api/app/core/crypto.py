"""Envelope encryption for platform tokens.

Unused until Phase 4, built now because the data model and later phases assume it exists
(`PHASE-0-foundation.md`, gotchas).

Scheme: a fresh 256-bit data key (DEK) per record encrypts the value with AES-GCM; the DEK is itself
wrapped with the key-encryption key (KEK) from `ENCRYPTION_KEY`, which lives in the client's Secret
Manager. The KEK never encrypts user data directly, so rotating it only means re-wrapping DEKs.

Ciphertext format (all parts urlsafe-base64, no padding):

    v1.<wrapped_dek>.<dek_nonce>.<data_nonce>.<ciphertext>

The `v1.` prefix is what makes rotation to a new scheme or KEK possible without a flag day.
"""

from __future__ import annotations

import base64
import os
from functools import lru_cache
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import String, TypeDecorator
from sqlalchemy.engine import Dialect

from app.core.config import Settings, get_settings

VERSION = "v1"
_NONCE_BYTES = 12
_DEK_BYTES = 32


class DecryptionError(Exception):
    """Raised when a ciphertext is malformed or was not produced by this KEK."""


def _b64e(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def _b64d(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


class EnvelopeEncryptor:
    def __init__(self, kek: bytes) -> None:
        if len(kek) != _DEK_BYTES:
            raise ValueError("KEK must be 32 bytes (AES-256)")
        self._kek = AESGCM(kek)

    @classmethod
    def from_settings(cls, settings: Settings) -> EnvelopeEncryptor:
        return cls(base64.b64decode(settings.encryption_key))

    def encrypt(self, plaintext: str, *, aad: bytes | None = None) -> str:
        dek = os.urandom(_DEK_BYTES)
        dek_nonce = os.urandom(_NONCE_BYTES)
        data_nonce = os.urandom(_NONCE_BYTES)

        wrapped_dek = self._kek.encrypt(dek_nonce, dek, aad)
        ciphertext = AESGCM(dek).encrypt(data_nonce, plaintext.encode("utf-8"), aad)

        return ".".join(
            [VERSION, _b64e(wrapped_dek), _b64e(dek_nonce), _b64e(data_nonce), _b64e(ciphertext)]
        )

    def decrypt(self, token: str, *, aad: bytes | None = None) -> str:
        parts = token.split(".")
        if len(parts) != 5 or parts[0] != VERSION:
            raise DecryptionError("Unrecognised ciphertext format")

        _, wrapped_dek, dek_nonce, data_nonce, ciphertext = parts
        try:
            dek = self._kek.decrypt(_b64d(dek_nonce), _b64d(wrapped_dek), aad)
            plaintext = AESGCM(dek).decrypt(_b64d(data_nonce), _b64d(ciphertext), aad)
        except (InvalidTag, ValueError) as exc:
            raise DecryptionError("Could not decrypt value with the configured KEK") from exc
        return plaintext.decode("utf-8")


@lru_cache(maxsize=1)
def get_encryptor() -> EnvelopeEncryptor:
    return EnvelopeEncryptor.from_settings(get_settings())


class EncryptedText(TypeDecorator[str]):
    """A text column that is ciphertext at rest and plaintext in Python.

    Callers assign the real token; the database only ever sees the envelope.
    """

    impl = String
    cache_ok = True

    def process_bind_param(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return get_encryptor().encrypt(str(value))

    def process_result_value(self, value: Any, dialect: Dialect) -> str | None:
        if value is None:
            return None
        return get_encryptor().decrypt(str(value))
