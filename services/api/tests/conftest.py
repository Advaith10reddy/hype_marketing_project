"""Test fixtures.

The suite runs against in-memory SQLite so it needs no Docker daemon (see DECISIONS.md); Postgres is
still the only migrated dialect. Column types were chosen to be portable across both.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator

# Must be set before app.core.config is imported — Settings is built once and cached.
os.environ.setdefault("ENV", "local")
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("AUTH_DEV_BYPASS", "true")
os.environ.setdefault("CORS_ORIGINS", "http://localhost:3000")
# Tests must not call a paid provider or inherit generation cadence from a developer's local .env.
os.environ["AI_PROVIDER"] = "auto"
os.environ["DAILY_DRAFT_COUNT"] = "2"
os.environ["WEEKLY_VIDEO_COUNT"] = "1"

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import StaticPool

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.passwords import hash_password
from app.main import create_app
from app.models import Base, Organization, OrganizationStatus, User, UserRole

DEMO_SUBJECT = "demo-admin"
DEMO_EMAIL = "admin@example.com"
DEMO_PASSWORD = "correct-horse-battery-staple"


@pytest.fixture
async def session() -> AsyncIterator[AsyncSession]:
    # StaticPool keeps every connection pointed at the same in-memory database.
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)

    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as db_session:
        yield db_session

    await engine.dispose()


@pytest.fixture
async def organization(session: AsyncSession) -> Organization:
    org = Organization(
        name="Demo Liquor & Wine",
        legal_name="Demo Liquor & Wine LLC",
        timezone="America/Chicago",
        city="Austin",
        state="TX",
        country="US",
        status=OrganizationStatus.ACTIVE,
    )
    session.add(org)
    await session.commit()
    return org


@pytest.fixture
async def admin_user(session: AsyncSession, organization: Organization) -> User:
    user = User(
        organization_id=organization.id,
        email=DEMO_EMAIL,
        display_name="Demo Admin",
        role=UserRole.DEV_ADMIN,
        auth_provider_id=DEMO_SUBJECT,
        password_hash=hash_password(DEMO_PASSWORD),
    )
    session.add(user)
    await session.commit()
    return user


@pytest.fixture
def settings() -> Settings:
    return get_settings()


@pytest.fixture
async def client(session: AsyncSession) -> AsyncIterator[AsyncClient]:
    app = create_app()

    async def _override_session() -> AsyncIterator[AsyncSession]:
        yield session

    app.dependency_overrides[get_session] = _override_session

    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://testserver"
    ) as async_client:
        async_client.app = app  # type: ignore[attr-defined]  # so tests can override dependencies
        yield async_client

    app.dependency_overrides.clear()
