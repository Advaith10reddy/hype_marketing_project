"""OIDC verification for worker endpoints.

Cloud Tasks and Cloud Scheduler call `/workers/*` with a Google-signed OIDC token. We verify the
signature, the audience, and — critically — that the token belongs to *our* worker service account.
These endpoints must never be publicly callable (`01-ARCHITECTURE.md` § Security notes).
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Annotated, Any

import jwt
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.config import Settings, get_settings
from app.core.errors import ForbiddenError, UnauthorizedError
from app.core.jwks import JwksClient

logger = logging.getLogger(__name__)

GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})

worker_bearer_scheme = HTTPBearer(auto_error=False)


@lru_cache(maxsize=1)
def get_google_jwks_client() -> JwksClient:
    return JwksClient(GOOGLE_JWKS_URL, cache_seconds=3600)


async def verify_worker_oidc(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(worker_bearer_scheme)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> dict[str, Any]:
    """Dependency for every worker route. Returns the verified claims."""
    if settings.is_local and not settings.worker_service_account:
        # Unconfigured local dev only: lets `docker compose` exercise the worker path. Any deployed
        # environment has WORKER_SERVICE_ACCOUNT set, so this branch is unreachable there.
        logger.warning("worker_oidc_skipped_local")
        return {"email": "local-dev", "sub": "local-dev"}

    if credentials is None or not credentials.credentials:
        raise UnauthorizedError("Missing OIDC token")

    try:
        kid = jwt.get_unverified_header(credentials.credentials).get("kid")
    except jwt.PyJWTError as exc:
        raise UnauthorizedError("Malformed OIDC token") from exc
    if not kid:
        raise UnauthorizedError("OIDC token has no key id")

    signing_key = await get_google_jwks_client().get_signing_key(kid)
    try:
        claims: dict[str, Any] = jwt.decode(
            credentials.credentials,
            key=signing_key.key,
            algorithms=["RS256"],
            audience=settings.worker_oidc_audience,
            options={"require": ["exp", "iss", "aud", "sub"], "verify_iss": False},
        )
    except jwt.PyJWTError as exc:
        logger.info("worker_token_rejected", extra={"reason": type(exc).__name__})
        raise UnauthorizedError("OIDC token is invalid") from exc

    if claims.get("iss") not in GOOGLE_ISSUERS:
        raise UnauthorizedError("OIDC token was not issued by Google")

    expected_sa = settings.worker_service_account
    if expected_sa and claims.get("email") != expected_sa:
        logger.warning("worker_token_wrong_identity", extra={"caller": claims.get("email")})
        raise ForbiddenError("This identity may not invoke worker endpoints")

    return claims


VerifiedWorkerCall = Annotated[dict[str, Any], Depends(verify_worker_oidc)]
