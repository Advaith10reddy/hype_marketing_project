from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.core.deps import AdminOrgId
from app.modules.integrations import configuration as service
from app.modules.integrations.configuration_schemas import (
    AIConfigurationRead,
    AIConfigurationUpdate,
)

router = APIRouter(prefix="/ai-configuration", tags=["ai-configuration"])
Session = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@router.get("", response_model=AIConfigurationRead)
async def read_configuration(
    organization_id: AdminOrgId, session: Session, settings: SettingsDep
) -> AIConfigurationRead:
    row = await service.get_configuration(session, organization_id)
    return service.configuration_read(row, settings)


@router.put("", response_model=AIConfigurationRead)
async def update_configuration(
    payload: AIConfigurationUpdate,
    organization_id: AdminOrgId,
    session: Session,
    settings: SettingsDep,
) -> AIConfigurationRead:
    return await service.save_configuration(session, organization_id, payload, settings)

