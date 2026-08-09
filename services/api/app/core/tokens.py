"""Access tokens minted and verified by this service.

Replaces the external-issuer (JWKS) flow: there is no third-party identity provider in the request
path any more, so the signing key is a symmetric secret from `AUTH_TOKEN_SECRET` rather than a public
key fetched over the network.

The claims carry the caller's role and organization for readability and debugging, **but nothing in
the request path trusts them**. `core/auth.py` re-reads the user row on every request, exactly as the
JWKS flow did, so a role change or a deactivation takes effect on the next call rather than at the
next token expiry. `sub` is the only claim that is load-bearing.

Stateless by design: logout is a client-side token discard. If revocation ever needs to be immediate,
the hook is a `token_version` column on `users` mixed into the claims and compared on verify.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import jwt

from app.core.config import Settings
from app.core.errors import UnauthorizedError

ALGORITHM = "HS256"

#: Distinguishes an access token from anything else we might sign with the same secret later
#: (a refresh token, a password-reset link). Verification requires it, so the two can never be
#: confused for one another.
TOKEN_TYPE = "access"  # noqa: S105 — a type discriminator, not a credential


@dataclass(frozen=True, slots=True)
class AccessToken:
    token: str
    expires_in: int
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class TokenClaims:
    """The verified contents of an access token."""

    user_id: uuid.UUID
    email: str
    role: str
    organization_id: uuid.UUID | None
    issued_at: datetime
    expires_at: datetime


def issue_access_token(
    settings: Settings,
    *,
    user_id: uuid.UUID,
    email: str,
    role: str,
    organization_id: uuid.UUID | None,
    now: datetime | None = None,
) -> AccessToken:
    issued_at = now or datetime.now(tz=UTC)
    ttl = settings.auth_access_token_ttl_seconds
    expires_at = issued_at + timedelta(seconds=ttl)

    payload = {
        "sub": str(user_id),
        "email": email,
        "role": role,
        "organization_id": str(organization_id) if organization_id else None,
        "typ": TOKEN_TYPE,
        "iss": settings.auth_token_issuer,
        "aud": settings.auth_token_audience,
        "iat": int(issued_at.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    token = jwt.encode(payload, settings.auth_token_secret.get_secret_value(), algorithm=ALGORITHM)
    return AccessToken(token=token, expires_in=ttl, expires_at=expires_at)


def decode_access_token(token: str, settings: Settings) -> TokenClaims:
    """Verify signature, issuer, audience, type, and expiry. Raises `UnauthorizedError` otherwise."""
    try:
        payload = jwt.decode(
            token,
            settings.auth_token_secret.get_secret_value(),
            # Pinned to one algorithm: accepting a list is how "alg: none" and HMAC-vs-RSA confusion
            # attacks get in.
            algorithms=[ALGORITHM],
            audience=settings.auth_token_audience,
            issuer=settings.auth_token_issuer,
            leeway=settings.auth_leeway_seconds,
            options={"require": ["exp", "iat", "iss", "sub"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise UnauthorizedError("Authentication token has expired", code="token_expired") from exc
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Authentication token is invalid") from exc

    if payload.get("typ") != TOKEN_TYPE:
        raise UnauthorizedError("Authentication token is invalid")

    try:
        user_id = uuid.UUID(str(payload["sub"]))
    except (KeyError, ValueError) as exc:
        raise UnauthorizedError("Authentication token is invalid") from exc

    raw_org = payload.get("organization_id")
    try:
        organization_id = uuid.UUID(str(raw_org)) if raw_org else None
    except ValueError as exc:
        raise UnauthorizedError("Authentication token is invalid") from exc

    return TokenClaims(
        user_id=user_id,
        email=str(payload.get("email") or ""),
        role=str(payload.get("role") or ""),
        organization_id=organization_id,
        issued_at=datetime.fromtimestamp(int(payload["iat"]), tz=UTC),
        expires_at=datetime.fromtimestamp(int(payload["exp"]), tz=UTC),
    )
