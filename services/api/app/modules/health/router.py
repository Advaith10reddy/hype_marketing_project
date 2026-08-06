"""Liveness and readiness.

`/healthz` answers without touching anything (Cloud Run restarts the container if it fails).
`/readyz` proves the database is reachable, which is what "ready for traffic" actually means here.
"""

from __future__ import annotations

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.errors import ServiceUnavailableError

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    status: Literal["ok"]
    service: str
    version: str
    env: str


class ReadyResponse(BaseModel):
    status: Literal["ready"]
    checks: dict[str, str]


@router.get("/healthz", response_model=HealthResponse, summary="Liveness probe")
async def healthz(settings: Annotated[Settings, Depends(get_settings)]) -> HealthResponse:
    return HealthResponse(
        status="ok", service=settings.service_name, version=settings.version, env=settings.env.value
    )


@router.get("/readyz", response_model=ReadyResponse, summary="Readiness probe")
async def readyz(session: Annotated[AsyncSession, Depends(get_session)]) -> ReadyResponse:
    try:
        await session.execute(text("SELECT 1"))
    except Exception as exc:
        logger.error("readiness_check_failed", extra={"error_type": type(exc).__name__})
        raise ServiceUnavailableError(
            "Database is not reachable", detail={"database": "unavailable"}
        ) from exc
    return ReadyResponse(status="ready", checks={"database": "ok"})
