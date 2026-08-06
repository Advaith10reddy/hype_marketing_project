"""Worker endpoints must never be publicly callable (`01-ARCHITECTURE.md` § Security notes)."""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from httpx import AsyncClient

from app.core.config import Settings, get_settings


@pytest.fixture
def deployed_settings() -> Settings:
    """A staging-like configuration: a real worker service account is required."""
    return Settings(
        env="staging",
        database_url="postgresql+asyncpg://u:p@localhost/db",
        auth_jwks_url="https://example.test/.well-known/jwks.json",
        auth_issuer="https://example.test",
        auth_audience="pourcast-api",
        encryption_key="Zm9ydHktdHdvLWJ5dGVzLW9mLWtleS1tYXRlcmlhbCE=",
        worker_service_account="pourcast-worker@example.iam.gserviceaccount.com",
        worker_oidc_audience="https://api.example.test",
        auth_dev_bypass=False,
    )


async def test_demo_worker_runs_unauthenticated_only_in_unconfigured_local_dev(
    client: AsyncClient,
) -> None:
    response = await client.post("/workers/demo")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


async def test_demo_worker_echoes_the_idempotency_key(client: AsyncClient) -> None:
    response = await client.post("/workers/demo", headers={"X-Idempotency-Key": "run-2026-08-05"})

    assert response.json()["idempotency_key"] == "run-2026-08-05"


async def test_demo_worker_refuses_an_unauthenticated_call_when_deployed(
    client: AsyncClient, deployed_settings: Settings
) -> None:
    app: FastAPI = client.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_settings] = lambda: deployed_settings

    response = await client.post("/workers/demo")

    assert response.status_code == 401
    assert response.json()["error"]["code"] == "unauthorized"


async def test_demo_worker_refuses_a_non_google_token_when_deployed(
    client: AsyncClient, deployed_settings: Settings
) -> None:
    app: FastAPI = client.app  # type: ignore[attr-defined]
    app.dependency_overrides[get_settings] = lambda: deployed_settings

    response = await client.post(
        "/workers/demo", headers={"Authorization": "Bearer definitely-not-an-oidc-token"}
    )

    assert response.status_code == 401
