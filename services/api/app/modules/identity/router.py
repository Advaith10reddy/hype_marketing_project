from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import CurrentPrincipal
from app.core.config import Settings, get_settings
from app.core.db import get_session
from app.modules.identity.schemas import (
    LoginRequest,
    LoginResponse,
    LogoutResponse,
    MeResponse,
)
from app.modules.identity.service import authenticate, build_me_response

router = APIRouter(tags=["identity"])
auth_router = APIRouter(prefix="/auth", tags=["auth"])

Session = Annotated[AsyncSession, Depends(get_session)]
SettingsDep = Annotated[Settings, Depends(get_settings)]


@auth_router.post(
    "/login",
    response_model=LoginResponse,
    summary="Exchange an email and password for an access token",
    description=(
        "Credentials are checked against the `users` table. A wrong password, an unknown address, "
        "and an account with no password set are indistinguishable in both the response and the "
        "time taken."
    ),
    responses={401: {"description": "Invalid credentials, or the account is deactivated"}},
)
async def login(payload: LoginRequest, session: Session, settings: SettingsDep) -> LoginResponse:
    return await authenticate(
        session, email=payload.email, password=payload.password, settings=settings
    )


@auth_router.post(
    "/logout",
    response_model=LogoutResponse,
    summary="End the session",
    description=(
        "Access tokens are stateless, so this endpoint does not revoke anything — the client discards "
        "its token. It exists so the frontend has a single place to call, and so introducing "
        "server-side revocation later needs no frontend change. It deliberately does not require a "
        "valid token: signing out with an already-expired one must still succeed."
    ),
)
async def logout() -> LogoutResponse:
    return LogoutResponse()


@router.get("/me", response_model=MeResponse, summary="The authenticated principal")
async def read_me(principal: CurrentPrincipal, session: Session) -> MeResponse:
    return await build_me_response(session, principal)
