"""Cached JWKS fetcher.

Its only remaining caller is `core/worker_auth.py`, which verifies the Google-signed OIDC tokens Cloud
Tasks and Cloud Scheduler present to `/workers/*`. User authentication no longer goes through an
external issuer — see `core/tokens.py`.

Google rotates its signing keys, so we cache by TTL *and* refresh on an unknown `kid` (rate-limited, so
a bogus token can't turn into a fetch storm).
"""

from __future__ import annotations

import asyncio
import logging
import time

import httpx
from jwt import PyJWK, PyJWKSet

from app.core.errors import ServiceUnavailableError, UnauthorizedError

logger = logging.getLogger(__name__)

_MIN_REFRESH_INTERVAL_SECONDS = 30
_FETCH_TIMEOUT_SECONDS = 5.0


class JwksClient:
    def __init__(self, url: str, cache_seconds: int = 600) -> None:
        self._url = url
        self._cache_seconds = cache_seconds
        self._keys: dict[str, PyJWK] = {}
        self._fetched_at = 0.0
        self._lock = asyncio.Lock()

    async def get_signing_key(self, kid: str) -> PyJWK:
        now = time.monotonic()
        if kid in self._keys and now - self._fetched_at < self._cache_seconds:
            return self._keys[kid]

        async with self._lock:
            # Another coroutine may have refreshed while we waited.
            if kid in self._keys and time.monotonic() - self._fetched_at < self._cache_seconds:
                return self._keys[kid]
            if (
                time.monotonic() - self._fetched_at >= _MIN_REFRESH_INTERVAL_SECONDS
                or not self._keys
            ):
                await self._refresh()

        key = self._keys.get(kid)
        if key is None:
            raise UnauthorizedError("Token signing key is not known to the configured issuer")
        return key

    async def _refresh(self) -> None:
        try:
            async with httpx.AsyncClient(timeout=_FETCH_TIMEOUT_SECONDS) as client:
                response = await client.get(self._url)
                response.raise_for_status()
                jwk_set = PyJWKSet.from_dict(response.json())
        except (httpx.HTTPError, ValueError) as exc:
            logger.error("jwks_fetch_failed", extra={"jwks_url": self._url})
            raise ServiceUnavailableError("Could not reach the authentication provider") from exc

        self._keys = {key.key_id: key for key in jwk_set.keys if key.key_id}
        self._fetched_at = time.monotonic()
        logger.info("jwks_refreshed", extra={"key_count": len(self._keys)})
