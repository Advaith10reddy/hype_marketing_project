from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentPrincipal
from app.core.db import get_session
from app.modules.identity.schemas import MeResponse
from app.modules.identity.service import build_me_response

router = APIRouter(tags=["identity"])


@router.get("/me", response_model=MeResponse, summary="The authenticated principal")
async def read_me(
    principal: CurrentPrincipal,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> MeResponse:
    return await build_me_response(session, principal)
