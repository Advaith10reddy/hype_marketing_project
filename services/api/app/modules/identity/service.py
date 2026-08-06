from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.modules.identity.schemas import MeResponse, OrganizationSummary
from app.modules.organizations.models import Organization
from app.modules.users.models import User


async def build_me_response(session: AsyncSession, principal: Principal) -> MeResponse:
    user = (await session.execute(select(User).where(User.id == principal.user_id))).scalar_one()

    organization: OrganizationSummary | None = None
    if user.organization_id is not None:
        org = (
            await session.execute(
                select(Organization).where(Organization.id == user.organization_id)
            )
        ).scalar_one_or_none()
        if org is not None:
            organization = OrganizationSummary.model_validate(org)

    return MeResponse(
        user_id=user.id,
        email=user.email,
        display_name=user.display_name,
        role=user.role,
        organization_id=user.organization_id,
        organization=organization,
    )
