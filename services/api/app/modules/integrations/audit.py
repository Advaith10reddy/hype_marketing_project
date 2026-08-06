"""Recording every outbound call to `platform_api_calls`.

`01-ARCHITECTURE.md` § Observability makes this non-optional: when Meta or TikTok misbehaves at 2am,
this table is the difference between "we can see exactly what we sent and what came back" and guessing.
It is also the basis of rate-limit accounting from Phase 4.

`request_summary` must always be redacted — never put a token, key, or full auth header in it.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.integrations.models import ExternalService, PlatformApiCall

logger = logging.getLogger(__name__)

_REDACTED_KEYS = frozenset(
    {"apikey", "api_key", "key", "token", "access_token", "authorization", "secret", "password"}
)


def redact(params: dict[str, Any]) -> dict[str, Any]:
    return {
        key: ("[redacted]" if key.lower() in _REDACTED_KEYS else value)
        for key, value in params.items()
    }


@dataclass(slots=True)
class CallRecorder:
    """Mutable handle the caller fills in as the request completes."""

    response_status: int | None = None
    error_code: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@asynccontextmanager
async def record_call(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    service: ExternalService,
    endpoint: str,
    request_summary: dict[str, Any] | None = None,
) -> AsyncIterator[CallRecorder]:
    """Time an outbound call and persist the outcome, success or failure.

        async with record_call(session, ...) as call:
            response = await client.get(url)
            call.response_status = response.status_code

    The row is written even when the body raises, which is precisely the case worth having a record of.
    """
    recorder = CallRecorder()
    started = time.perf_counter()
    try:
        yield recorder
    except Exception as exc:
        recorder.error_code = recorder.error_code or type(exc).__name__
        raise
    finally:
        latency_ms = int((time.perf_counter() - started) * 1000)
        summary = redact(request_summary or {}) | recorder.extra
        session.add(
            PlatformApiCall(
                organization_id=organization_id,
                platform=service,
                endpoint=endpoint,
                request_summary=summary,
                response_status=recorder.response_status,
                latency_ms=latency_ms,
                error_code=recorder.error_code,
            )
        )
        logger.info(
            "external_call",
            extra={
                "service": service.value,
                "endpoint": endpoint,
                "status": recorder.response_status,
                "latency_ms": latency_ms,
                "error_code": recorder.error_code,
            },
        )
