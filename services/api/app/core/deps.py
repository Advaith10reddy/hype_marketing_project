"""Common dependencies: who is calling, and which organization they may touch."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import Depends

from app.core.auth import CurrentPrincipal, Principal, require_roles, resolve_organization_id
from app.modules.users.models import UserRole

#: Roles allowed to change catalog, ingestion, calendar, and asset data. `client_admin` is included
#: because after handover the client operates all of this themselves.
EDITOR_ROLES = (UserRole.DEV_ADMIN, UserRole.DEV_REVIEWER, UserRole.CLIENT_ADMIN)
ADMIN_ROLES = (UserRole.DEV_ADMIN, UserRole.CLIENT_ADMIN)


async def current_org_id(principal: CurrentPrincipal) -> UUID:
    """The organization every query in a request is scoped to. Derived from the authenticated
    principal, never from a client-supplied value (CONVENTIONS.md § Multi-tenancy)."""
    return resolve_organization_id(principal)


async def editor_org_id(
    principal: Annotated[Principal, Depends(require_roles(*EDITOR_ROLES))],
) -> UUID:
    """Same, but only for roles permitted to write."""
    return resolve_organization_id(principal)


async def admin_org_id(
    principal: Annotated[Principal, Depends(require_roles(*ADMIN_ROLES))],
) -> UUID:
    """Organization scope for credential and provider configuration changes."""
    return resolve_organization_id(principal)


OrgId = Annotated[UUID, Depends(current_org_id)]
EditorOrgId = Annotated[UUID, Depends(editor_org_id)]
AdminOrgId = Annotated[UUID, Depends(admin_org_id)]
