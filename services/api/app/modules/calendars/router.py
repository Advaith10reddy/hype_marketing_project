from __future__ import annotations

from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.deps import EditorOrgId, OrgId
from app.modules.calendars import service
from app.modules.calendars.schemas import (
    EventRefreshResult,
    HolidayRead,
    HolidaySeedResult,
    LocalEventRead,
    ThemeRead,
    ThemeUpdate,
)

router = APIRouter(tags=["calendars"])

Session = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.get("/themes", response_model=list[ThemeRead], summary="The day-of-week theme map")
async def list_themes(organization_id: OrgId, session: Session) -> list[ThemeRead]:
    themes = await service.list_themes(session, organization_id)
    return [ThemeRead.model_validate(theme) for theme in themes]


@router.patch("/themes/{theme_id}", response_model=ThemeRead)
async def update_theme(
    theme_id: UUID, payload: ThemeUpdate, organization_id: EditorOrgId, session: Session
) -> ThemeRead:
    theme = await service.update_theme(session, organization_id, theme_id, payload)
    return ThemeRead.model_validate(theme)


@router.get(
    "/holidays",
    response_model=list[HolidayRead],
    summary="Holidays in a window",
    description="Shared defaults plus this organization's own entries; an org entry overrides a default.",
)
async def list_holidays(
    organization_id: OrgId,
    session: Session,
    start: date | None = None,
    end: date | None = None,
) -> list[HolidayRead]:
    holidays = await service.list_holidays(session, organization_id, start=start, end=end)
    return [HolidayRead.model_validate(holiday) for holiday in holidays]


@router.post(
    "/holidays/seed",
    response_model=HolidaySeedResult,
    summary="Seed the holiday calendar for one or more years",
)
async def seed_holidays(
    organization_id: EditorOrgId,
    session: Session,
    years: Annotated[list[int] | None, Query(description="Defaults to this year and next")] = None,
) -> HolidaySeedResult:
    # Seeds the shared defaults, which every organization reads.
    return await service.seed_holidays(session, years=years, organization_id=None)


@router.get("/events", response_model=list[LocalEventRead], summary="Local events near the store")
async def list_events(
    organization_id: OrgId,
    session: Session,
    start: datetime | None = None,
    end: datetime | None = None,
) -> list[LocalEventRead]:
    events = await service.list_events(session, organization_id, start=start, end=end)
    return [LocalEventRead.model_validate(event) for event in events]


@router.post(
    "/events/refresh",
    response_model=EventRefreshResult,
    summary="Pull the latest local events now",
    description="SerpApi refreshes at most every 48 hours; results are safety-filtered and deduplicated.",
)
async def refresh_events(
    organization_id: EditorOrgId, session: Session, settings: SettingsDep
) -> EventRefreshResult:
    return await service.refresh_events(session, organization_id, settings)
