"""Worker endpoints must never be publicly callable (`01-ARCHITECTURE.md` § Security notes)."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models import Organization
from app.modules.calendars.models import EventSafetyStatus, EventSource, LocalEvent
from app.modules.integrations.renderer import NullCreativeRenderer
from app.workers import router as worker_router


@pytest.fixture
def deployed_settings() -> Settings:
    """A staging-like configuration: a real worker service account is required."""
    return Settings(
        env="staging",
        database_url="postgresql+asyncpg://u:p@localhost/db",
        encryption_key="Zm9ydHktdHdvLWJ5dGVzLW9mLWtleS1tYXRlcmlhbCE=",
        auth_token_secret="a-real-token-secret-with-enough-entropy-to-pass",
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


async def test_plan_day_reserves_event_slots_closest_first(
    session: AsyncSession,
    organization: Organization,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    target = date(2026, 8, 11)
    event = LocalEvent(
        organization_id=organization.id,
        title="Bruins Watch Party",
        starts_at=datetime(2026, 8, 14, 18, tzinfo=UTC),
        venue="Westford Brewery",
        source=EventSource.SERPAPI,
        external_id="serp-event",
        fingerprint="a" * 64,
        raw={"address": "Westford, MA"},
        marketing_eligible=True,
        safety_status=EventSafetyStatus.APPROVED,
        relevance={"affinities": {"beer": 1.0}},
        active=True,
    )
    session.add(event)
    await session.commit()

    settings = Settings(
        env="local",
        daily_draft_count=2,
        weekly_video_count=0,
    )
    event_dates: list[date] = []
    normal_dates: list[date] = []

    async def fake_effective_settings(*args: object, **kwargs: object) -> Settings:
        return settings

    async def fake_event_draft(*args: object, **kwargs: object) -> SimpleNamespace:
        event_dates.append(args[3])
        return SimpleNamespace(id=uuid.uuid4())

    async def fake_auto_draft(*args: object, **kwargs: object) -> SimpleNamespace:
        normal_dates.append(args[3])
        return SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(worker_router, "effective_ai_settings", fake_effective_settings)
    monkeypatch.setattr(worker_router, "get_llm_client", lambda *args, **kwargs: object())
    monkeypatch.setattr(
        worker_router, "get_creative_renderer", lambda *args, **kwargs: NullCreativeRenderer()
    )
    monkeypatch.setattr(
        worker_router.generation_service, "create_event_auto_draft", fake_event_draft
    )
    monkeypatch.setattr(worker_router.generation_service, "create_auto_draft", fake_auto_draft)

    response = await worker_router.plan_day_worker(
        claims={}, session=session, settings=settings, target_date=target
    )

    assert event_dates == [
        date(2026, 8, 14),
        date(2026, 8, 13),
        date(2026, 8, 12),
        date(2026, 8, 11),
    ]
    assert normal_dates == [target]
    assert response.outcomes[0].drafts_created == 5
