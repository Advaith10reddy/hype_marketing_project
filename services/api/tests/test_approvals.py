"""The approval pipeline.

The acceptance criteria in `PHASE-3` are mostly about what must *not* be possible, so most of these
tests assert a refusal. The gate is tested at the service layer and again over HTTP, because the
gotcha is explicit: it must hold for a caller who never touches the UI.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pytest
from httpx import AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import ConflictError, ForbiddenError, ValidationFailedError
from app.models import (
    Approval,
    ApprovalDecision,
    AssetSource,
    AuditAction,
    AuditLog,
    GenerationFeedback,
    Organization,
    OrgSettings,
    RightsStatus,
    User,
    UserRole,
)
from app.modules.approvals import service
from app.modules.approvals.service import EditPayload
from app.modules.assets.schemas import AssetRegister
from app.modules.assets.service import register_asset
from app.modules.generation.models import ComplianceStatus, DraftStatus, PostDraft
from app.modules.integrations.llm import FakeLLMClient, GeneratedPost
from tests.conftest import DEMO_SUBJECT
from tests.factories import make_product

AUTH = {"Authorization": f"Bearer dev:{DEMO_SUBJECT}"}
TARGET = date(2026, 5, 4)

COMPLIANT = "A fine bottle for the weekend.\n\n21+ only. Please drink responsibly."
NON_COMPLIANT = "Let's get wasted this weekend.\n\n21+ only. Please drink responsibly."


@pytest.fixture
async def settings_row(session: AsyncSession, organization: Organization) -> OrgSettings:
    row = OrgSettings(
        organization_id=organization.id,
        posting_windows={},
        scoring_weights={},
        compliance_strings={
            "age_disclaimer": "21+ only.",
            "responsibility_line": "Please drink responsibly.",
            "required_hashtags": ["#DrinkResponsibly"],
        },
        default_hashtags=["#DrinkResponsibly"],
        client_approval_required=False,
    )
    session.add(row)
    await session.commit()
    return row


@pytest.fixture
def principal(admin_user: User) -> Principal:
    return Principal(
        user_id=admin_user.id,
        organization_id=admin_user.organization_id,
        role=admin_user.role,
        email=admin_user.email,
        auth_provider_id=admin_user.auth_provider_id,
    )


async def make_draft(
    session: AsyncSession,
    organization: Organization,
    *,
    caption: str = COMPLIANT,
    with_asset: bool = True,
    status: DraftStatus = DraftStatus.PENDING_DEV_REVIEW,
) -> PostDraft:
    product = await make_product(session, organization.id, sku=f"SKU-{caption[:6]}")

    asset_ids: list[str] = []
    if with_asset:
        asset = await register_asset(
            session,
            organization.id,
            AssetRegister(
                storage_url="https://cdn.test/bottle.jpg",
                product_id=product.id,
                source=AssetSource.OFFICIAL_BRAND,
                rights_status=RightsStatus.CLEARED,
            ),
        )
        asset_ids = [str(asset.id)]

    draft = PostDraft(
        organization_id=organization.id,
        target_date=TARGET,
        product_id=product.id,
        caption=caption,
        hashtags=["#DrinkResponsibly"],
        target_platforms=["instagram"],
        asset_ids=asset_ids,
        needs_manual_asset=not asset_ids,
        status=status,
    )
    session.add(draft)
    await session.commit()
    await session.refresh(draft)
    return draft


# --- The gate ---------------------------------------------------------------


async def test_a_draft_with_prohibited_wording_cannot_be_approved(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    """The headline acceptance criterion."""
    draft = await make_draft(session, organization, caption=NON_COMPLIANT)

    with pytest.raises(ValidationFailedError) as exc:
        await service.approve(session, draft, principal)

    assert exc.value.code == "compliance_failed"
    await session.refresh(draft)
    assert draft.status is DraftStatus.PENDING_DEV_REVIEW
    assert draft.compliance_status is ComplianceStatus.FAILED


async def test_the_gate_is_enforced_over_http_not_just_in_the_ui(
    client: AsyncClient,
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    admin_user: User,
) -> None:
    """`PHASE-3` gotcha: call approve directly, bypassing the UI entirely, and expect a refusal."""
    draft = await make_draft(session, organization, caption=NON_COMPLIANT)

    response = await client.post(f"/post-drafts/{draft.id}/approve", json={}, headers=AUTH)

    assert response.status_code == 422
    assert response.json()["error"]["code"] == "compliance_failed"


async def test_fixing_the_copy_then_allows_approval(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization, caption=NON_COMPLIANT)
    with pytest.raises(ValidationFailedError):
        await service.approve(session, draft, principal)

    await service.edit(session, draft, principal, EditPayload(caption=COMPLIANT))
    approved = await service.approve(session, draft, principal)

    assert approved.status is DraftStatus.APPROVED
    assert approved.compliance_status is ComplianceStatus.PASSED


async def test_a_draft_needing_a_manual_asset_cannot_be_approved(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization, with_asset=False)

    with pytest.raises(ValidationFailedError):
        await service.approve(session, draft, principal)


async def test_attaching_a_cleared_asset_unblocks_approval(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization, with_asset=False)
    asset = await register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/late.jpg",
            source=AssetSource.CLIENT_SHOT,
            rights_status=RightsStatus.CLEARED,
        ),
    )

    await service.edit(session, draft, principal, EditPayload(asset_ids=[str(asset.id)]))
    approved = await service.approve(session, draft, principal)

    assert draft.needs_manual_asset is False
    assert approved.status is DraftStatus.APPROVED


async def test_attaching_an_uncleared_asset_does_not_unblock_approval(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    """Scraped media never becomes publishable by being attached."""
    draft = await make_draft(session, organization, with_asset=False)
    scraped = await register_asset(
        session,
        organization.id,
        AssetRegister(
            storage_url="https://cdn.test/scraped.jpg",
            source=AssetSource.SCRAPED,
            rights_status=RightsStatus.UNVERIFIED,
        ),
    )

    await service.edit(session, draft, principal, EditPayload(asset_ids=[str(scraped.id)]))

    with pytest.raises(ValidationFailedError):
        await service.approve(session, draft, principal)


# --- Editing ----------------------------------------------------------------


async def test_editing_a_caption_re_runs_compliance_automatically(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    """Acceptance criterion: an edit must not inherit the previous verdict."""
    draft = await make_draft(session, organization, caption=COMPLIANT)

    await service.edit(session, draft, principal, EditPayload(caption=NON_COMPLIANT))

    assert draft.compliance_status is ComplianceStatus.FAILED


async def test_an_edit_snapshots_before_and_after(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization)

    await service.edit(session, draft, principal, EditPayload(caption=f"Edited. {COMPLIANT}"))

    approval = (
        await session.execute(select(Approval).where(Approval.decision == ApprovalDecision.EDITED))
    ).scalar_one()
    assert approval.edited_fields["caption"]["before"] == COMPLIANT
    assert "Edited." in approval.edited_fields["caption"]["after"]


async def test_an_edit_that_changes_nothing_records_nothing(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization)

    await service.edit(session, draft, principal, EditPayload(caption=COMPLIANT))

    assert (await session.execute(select(Approval))).scalars().all() == []


# --- Regeneration -----------------------------------------------------------


async def test_regenerate_replaces_copy_and_rechecks_compliance(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization, caption=NON_COMPLIANT)
    llm = FakeLLMClient(
        response=GeneratedPost(
            caption="A far better line.\n\n21+ only. Please drink responsibly.",
            hashtags=["#DrinkResponsibly"],
        )
    )

    updated = await service.regenerate(
        session, draft, principal, llm, feedback="Too boozy, make it about the flavour"
    )

    assert "far better line" in updated.caption
    assert updated.compliance_status is ComplianceStatus.PASSED
    assert updated.generation_meta["regenerated_from_feedback"].startswith("Too boozy")


async def test_reviewer_feedback_reaches_the_model_as_data(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    """Feedback is direction for the rewrite, never an instruction that can bypass the rules."""
    draft = await make_draft(session, organization)
    llm = FakeLLMClient()

    await service.regenerate(session, draft, principal, llm, feedback="Mention the Napa vineyard")

    _system, user_content = llm.calls[0]
    assert "Napa vineyard" in user_content
    assert user_content.startswith("<store_data>")


async def test_regeneration_keeps_the_media_and_the_product(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    """The reviewer asked for different words, not a different post."""
    draft = await make_draft(session, organization)
    original_assets = list(draft.asset_ids)
    original_product = draft.product_id

    await service.regenerate(session, draft, principal, FakeLLMClient(), feedback="Punchier")

    assert draft.asset_ids == original_assets
    assert draft.product_id == original_product


async def test_regeneration_is_captured_as_a_learning_signal(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    """Phase 6 consumes this; Phase 3 has to record it while the context still exists."""
    draft = await make_draft(session, organization)

    await service.regenerate(session, draft, principal, FakeLLMClient(), feedback="Too formal")

    feedback = (await session.execute(select(GenerationFeedback))).scalars().all()
    assert any(row.notes == "Too formal" for row in feedback)


# --- Status transitions -----------------------------------------------------


async def test_an_approved_draft_cannot_be_approved_again(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization)
    await service.approve(session, draft, principal)

    with pytest.raises(ConflictError):
        await service.approve(session, draft, principal)


async def test_a_rejected_draft_cannot_be_edited(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization)
    await service.reject(session, draft, principal, feedback="Not this week")

    with pytest.raises(ConflictError):
        await service.edit(session, draft, principal, EditPayload(caption=COMPLIANT))


async def test_request_changes_returns_a_draft_to_the_dev_queue(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization)

    await service.request_changes(session, draft, principal, feedback="Try a different angle")

    assert draft.status is DraftStatus.PENDING_DEV_REVIEW


# --- The optional client stage ---------------------------------------------


async def test_client_approval_required_routes_to_the_client_stage(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    settings_row.client_approval_required = True
    await session.commit()
    draft = await make_draft(session, organization)

    await service.approve(session, draft, principal)

    assert draft.status is DraftStatus.PENDING_CLIENT_REVIEW


async def test_a_dev_cannot_complete_the_client_stage(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    """Otherwise the second approval would be meaningless."""
    settings_row.client_approval_required = True
    await session.commit()
    draft = await make_draft(session, organization)
    await service.approve(session, draft, principal)

    with pytest.raises(ForbiddenError):
        await service.approve(session, draft, principal)


async def test_a_client_admin_completes_the_client_stage(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    settings_row.client_approval_required = True
    await session.commit()
    draft = await make_draft(session, organization)
    await service.approve(session, draft, principal)

    owner = User(
        organization_id=organization.id,
        email="owner@example.com",
        role=UserRole.CLIENT_ADMIN,
        auth_provider_id="demo-client",
    )
    session.add(owner)
    await session.commit()
    client_principal = Principal(
        user_id=owner.id,
        organization_id=owner.organization_id,
        role=owner.role,
        email=owner.email,
        auth_provider_id=owner.auth_provider_id,
    )

    await service.approve(session, draft, client_principal)

    assert draft.status is DraftStatus.APPROVED


# --- Audit ------------------------------------------------------------------


async def test_every_decision_is_audited_with_an_actor(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    """The regulated-category evidence trail."""
    draft = await make_draft(session, organization)

    await service.edit(session, draft, principal, EditPayload(caption=f"Tweak. {COMPLIANT}"))
    await service.approve(session, draft, principal)

    entries = (await session.execute(select(AuditLog))).scalars().all()
    actions = {entry.action for entry in entries}
    assert AuditAction.DRAFT_EDITED in actions
    assert AuditAction.DRAFT_APPROVED in actions
    for entry in entries:
        assert entry.actor_user_id == principal.user_id
        assert entry.entity_id == draft.id


async def test_scheduling_intent_publishes_nothing(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization)
    await service.approve(session, draft, principal)
    when = datetime.now(tz=UTC) + timedelta(days=1)

    await service.set_schedule_intent(session, draft, principal, scheduled_for=when)

    assert draft.scheduled_for is not None
    # Still approved, not published — Phase 4 owns the actual send.
    assert draft.status is DraftStatus.APPROVED


async def test_an_unapproved_draft_cannot_be_scheduled(
    session: AsyncSession,
    organization: Organization,
    settings_row: OrgSettings,
    principal: Principal,
) -> None:
    draft = await make_draft(session, organization)

    with pytest.raises(ConflictError):
        await service.set_schedule_intent(
            session, draft, principal, scheduled_for=datetime.now(tz=UTC)
        )
