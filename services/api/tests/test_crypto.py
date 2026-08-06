"""Envelope encryption. Unused until Phase 4 — tested now, because a broken primitive discovered later
means migrating live credentials."""

from __future__ import annotations

import base64
import os

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import DecryptionError, EnvelopeEncryptor
from app.models import Organization, Platform, PlatformAccount, PlatformCredential, TokenType


@pytest.fixture
def encryptor() -> EnvelopeEncryptor:
    return EnvelopeEncryptor(os.urandom(32))


def test_roundtrip(encryptor: EnvelopeEncryptor) -> None:
    token = "EAAG...a-very-long-meta-system-user-token"

    assert encryptor.decrypt(encryptor.encrypt(token)) == token


def test_ciphertext_never_contains_the_plaintext(encryptor: EnvelopeEncryptor) -> None:
    ciphertext = encryptor.encrypt("super-secret-token")

    assert "super-secret-token" not in ciphertext
    assert ciphertext.startswith("v1.")


def test_the_same_value_encrypts_differently_every_time(encryptor: EnvelopeEncryptor) -> None:
    """A fresh DEK and nonce per record: identical tokens must not produce identical ciphertext."""
    assert encryptor.encrypt("same") != encryptor.encrypt("same")


def test_a_tampered_ciphertext_is_rejected(encryptor: EnvelopeEncryptor) -> None:
    version, wrapped, dek_nonce, data_nonce, payload = encryptor.encrypt("token").split(".")
    tampered = ".".join([version, wrapped, dek_nonce, data_nonce, payload[:-4] + "AAAA"])

    with pytest.raises(DecryptionError):
        encryptor.decrypt(tampered)


def test_another_kek_cannot_decrypt(encryptor: EnvelopeEncryptor) -> None:
    ciphertext = encryptor.encrypt("token")

    with pytest.raises(DecryptionError):
        EnvelopeEncryptor(os.urandom(32)).decrypt(ciphertext)


def test_a_malformed_value_is_rejected(encryptor: EnvelopeEncryptor) -> None:
    with pytest.raises(DecryptionError):
        encryptor.decrypt("not-a-ciphertext")


def test_kek_must_be_256_bit() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        EnvelopeEncryptor(base64.b64decode("c2hvcnQ="))


async def test_credential_tokens_are_ciphertext_at_rest(
    session: AsyncSession, organization: Organization
) -> None:
    """The column type is what enforces this — Phase 4 assigns plaintext and never thinks about it."""
    account = PlatformAccount(
        organization_id=organization.id,
        platform=Platform.INSTAGRAM,
        external_account_id="17841400000000000",
        handle="demo_liquor",
    )
    session.add(account)
    await session.flush()

    session.add(
        PlatformCredential(
            platform_account_id=account.id,
            token_type=TokenType.SYSTEM_USER,
            access_token_encrypted="plaintext-access-token",
            refresh_token_encrypted=None,
            scopes=["instagram_basic", "instagram_content_publish"],
        )
    )
    await session.commit()

    stored = (
        await session.execute(text("SELECT access_token_encrypted FROM platform_credentials"))
    ).scalar_one()
    assert stored != "plaintext-access-token"
    assert str(stored).startswith("v1.")

    session.expire_all()
    credential = (await session.execute(select(PlatformCredential))).scalar_one()
    assert credential.access_token_encrypted == "plaintext-access-token"
    assert credential.refresh_token_encrypted is None
