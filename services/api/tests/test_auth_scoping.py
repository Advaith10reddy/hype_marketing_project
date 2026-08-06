"""Org scoping and role enforcement.

`PHASE-0-foundation.md` calls retrofitting tenant isolation "painful and risky", so these rules get tests
before anything depends on them.
"""

from __future__ import annotations

from uuid import uuid4

import pytest

from app.core.auth import Principal, require_roles, resolve_organization_id
from app.core.errors import ForbiddenError
from app.modules.users.models import UserRole


def make_principal(
    organization_id: object = None, role: UserRole = UserRole.DEV_ADMIN
) -> Principal:
    return Principal(
        user_id=uuid4(),
        organization_id=organization_id,  # type: ignore[arg-type]
        role=role,
        email="someone@example.com",
        auth_provider_id="subject",
    )


def test_org_bound_user_is_pinned_to_their_own_org() -> None:
    org_id = uuid4()
    principal = make_principal(org_id)

    assert resolve_organization_id(principal) == org_id
    assert resolve_organization_id(principal, org_id) == org_id


def test_org_bound_user_cannot_reach_another_org() -> None:
    principal = make_principal(uuid4())

    with pytest.raises(ForbiddenError):
        resolve_organization_id(principal, uuid4())


def test_cross_org_admin_must_name_an_org_explicitly() -> None:
    principal = make_principal(None)
    target = uuid4()

    assert resolve_organization_id(principal, target) == target
    with pytest.raises(ForbiddenError):
        resolve_organization_id(principal)


async def test_require_roles_allows_a_permitted_role() -> None:
    dependency = require_roles(UserRole.DEV_ADMIN, UserRole.DEV_REVIEWER)
    principal = make_principal(uuid4(), UserRole.DEV_REVIEWER)

    assert await dependency(principal) is principal


async def test_require_roles_refuses_everyone_else() -> None:
    dependency = require_roles(UserRole.DEV_ADMIN)
    principal = make_principal(uuid4(), UserRole.CLIENT_VIEWER)

    with pytest.raises(ForbiddenError):
        await dependency(principal)
