"""Response schemas for the authenticated principal."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.modules.organizations.models import OrganizationStatus
from app.modules.users.models import UserRole


class OrganizationSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    timezone: str
    status: OrganizationStatus


class MeResponse(BaseModel):
    """What the dashboards render to prove the auth loop works end to end."""

    user_id: UUID
    email: str
    display_name: str | None
    role: UserRole
    organization_id: UUID | None
    organization: OrganizationSummary | None
