"""The approval pipeline — the safety layer the whole product rests on.

`03-COMPLIANCE-AND-GUARDRAILS.md`: human approval is permanent, not a beta safeguard, and the
compliance gate is enforced **on the server**. Everything in this module is written on the assumption
that the UI cannot be trusted — a caller with a valid token and a hand-written HTTP request must hit
exactly the same walls as someone clicking buttons.

Status flow:

    draft → pending_dev_review → [pending_client_review] → approved
                                            ↘ rejected
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import Principal
from app.core.errors import ConflictError, ForbiddenError, ValidationFailedError
from app.modules.approvals.models import (
    Approval,
    ApprovalDecision,
    ApprovalStage,
    FeedbackSignal,
    GenerationFeedback,
)
from app.modules.audit import service as audit_service
from app.modules.audit.models import AuditAction
from app.modules.compliance import service as compliance_service
from app.modules.generation.models import ComplianceStatus, DraftStatus, PostDraft
from app.modules.organizations.models import OrgSettings
from app.modules.users.models import UserRole

logger = logging.getLogger(__name__)

#: Roles permitted to act at each stage.
DEV_STAGE_ROLES = frozenset({UserRole.DEV_ADMIN, UserRole.DEV_REVIEWER})
CLIENT_STAGE_ROLES = frozenset({UserRole.CLIENT_ADMIN})

#: Statuses a draft may be reviewed from.
REVIEWABLE = frozenset(
    {DraftStatus.DRAFT, DraftStatus.PENDING_DEV_REVIEW, DraftStatus.PENDING_CLIENT_REVIEW}
)


@dataclass(slots=True)
class EditPayload:
    caption: str | None = None
    hashtags: list[str] | None = None
    first_comment: str | None = None
    cta: str | None = None
    engagement_type: Any = None
    asset_ids: list[str] | None = None
    target_platforms: list[str] | None = None


def _stage_for(draft: PostDraft) -> ApprovalStage:
    return (
        ApprovalStage.CLIENT
        if draft.status is DraftStatus.PENDING_CLIENT_REVIEW
        else ApprovalStage.DEV
    )


def _assert_role_may_act(principal: Principal, stage: ApprovalStage) -> None:
    allowed = CLIENT_STAGE_ROLES if stage is ApprovalStage.CLIENT else DEV_STAGE_ROLES
    if principal.role not in allowed:
        raise ForbiddenError(
            f"The {stage.value} review stage requires a different role",
            code="wrong_review_stage",
        )


def _assert_reviewable(draft: PostDraft) -> None:
    if draft.status not in REVIEWABLE:
        raise ConflictError(
            f"A draft with status '{draft.status.value}' is no longer in review",
            code="invalid_status_transition",
        )


async def _client_approval_required(session: AsyncSession, organization_id: uuid.UUID) -> bool:
    settings_row = (
        await session.execute(
            select(OrgSettings).where(OrgSettings.organization_id == organization_id)
        )
    ).scalar_one_or_none()
    return bool(settings_row.client_approval_required) if settings_row else False


def _record_approval(
    session: AsyncSession,
    draft: PostDraft,
    principal: Principal,
    *,
    stage: ApprovalStage,
    decision: ApprovalDecision,
    feedback: str | None = None,
    edited_fields: dict[str, Any] | None = None,
) -> Approval:
    approval = Approval(
        organization_id=draft.organization_id,
        post_draft_id=draft.id,
        stage=stage,
        actor_user_id=principal.user_id,
        decision=decision,
        feedback=feedback,
        edited_fields=edited_fields or {},
    )
    session.add(approval)
    return approval


async def submit_for_review(
    session: AsyncSession, draft: PostDraft, principal: Principal
) -> PostDraft:
    """Move a generated draft into the queue, running compliance on the way in."""
    if draft.status is not DraftStatus.DRAFT:
        raise ConflictError("Only a new draft can be submitted for review")

    await compliance_service.run_check(session, draft, commit=False)
    draft.status = DraftStatus.PENDING_DEV_REVIEW

    audit_service.record(
        session,
        organization_id=draft.organization_id,
        action=AuditAction.COMPLIANCE_CHECKED,
        actor_user_id=principal.user_id,
        entity_type="post_draft",
        entity_id=draft.id,
        detail={"compliance_status": draft.compliance_status.value},
    )
    await session.commit()
    await session.refresh(draft)
    return draft


async def approve(
    session: AsyncSession,
    draft: PostDraft,
    principal: Principal,
    *,
    scheduled_for: datetime | None = None,
) -> PostDraft:
    """Approve a draft.

    The compliance gate is enforced here, server-side. This is the function the acceptance criteria
    test directly, bypassing the UI entirely.
    """
    _assert_reviewable(draft)
    stage = _stage_for(draft)
    _assert_role_may_act(principal, stage)

    # Re-check rather than trusting the stored verdict: the copy or its assets may have changed since.
    # The verdict is committed even when it blocks the approval — a reviewer who was just refused
    # must be able to see *why*, and leaving the draft marked "unchecked" would hide the reason.
    report = await compliance_service.run_check(session, draft, commit=True)
    if not report.passed:
        raise ValidationFailedError(
            "This draft cannot be approved until it passes the compliance check",
            code="compliance_failed",
            detail={"failures": [check.as_dict() for check in report.blocking_failures]},
        )

    if draft.needs_manual_asset or not draft.asset_ids:
        raise ValidationFailedError(
            "Attach a cleared asset before approving this draft",
            code="needs_manual_asset",
        )

    if stage is ApprovalStage.DEV and await _client_approval_required(
        session, draft.organization_id
    ):
        # The client wants the final say, so dev approval hands over rather than finishing.
        draft.status = DraftStatus.PENDING_CLIENT_REVIEW
    else:
        draft.status = DraftStatus.APPROVED

    if scheduled_for is not None:
        draft.scheduled_for = scheduled_for

    _record_approval(session, draft, principal, stage=stage, decision=ApprovalDecision.APPROVED)
    session.add(
        GenerationFeedback(
            organization_id=draft.organization_id,
            post_draft_id=draft.id,
            signal=FeedbackSignal.APPROVED_AS_IS,
            notes=f"Approved at the {stage.value} stage.",
        )
    )
    audit_service.record(
        session,
        organization_id=draft.organization_id,
        action=AuditAction.DRAFT_APPROVED,
        actor_user_id=principal.user_id,
        entity_type="post_draft",
        entity_id=draft.id,
        detail={"stage": stage.value, "resulting_status": draft.status.value},
    )

    await session.commit()
    await session.refresh(draft)
    logger.info(
        "draft_approved",
        extra={
            "draft_id": str(draft.id),
            "stage": stage.value,
            "resulting_status": draft.status.value,
        },
    )
    return draft


async def reject(
    session: AsyncSession, draft: PostDraft, principal: Principal, *, feedback: str | None = None
) -> PostDraft:
    _assert_reviewable(draft)
    stage = _stage_for(draft)
    _assert_role_may_act(principal, stage)

    draft.status = DraftStatus.REJECTED
    _record_approval(
        session,
        draft,
        principal,
        stage=stage,
        decision=ApprovalDecision.REJECTED,
        feedback=feedback,
    )
    session.add(
        GenerationFeedback(
            organization_id=draft.organization_id,
            post_draft_id=draft.id,
            signal=(
                FeedbackSignal.REJECTED_COMPLIANCE
                if draft.compliance_status is ComplianceStatus.FAILED
                else FeedbackSignal.REJECTED_TONE
            ),
            before=draft.caption,
            notes=feedback,
        )
    )
    audit_service.record(
        session,
        organization_id=draft.organization_id,
        action=AuditAction.DRAFT_REJECTED,
        actor_user_id=principal.user_id,
        entity_type="post_draft",
        entity_id=draft.id,
        detail={"stage": stage.value, "feedback": feedback},
    )

    await session.commit()
    await session.refresh(draft)
    return draft


async def request_changes(
    session: AsyncSession, draft: PostDraft, principal: Principal, *, feedback: str
) -> PostDraft:
    """Send a draft back for rework without rejecting it outright."""
    _assert_reviewable(draft)
    stage = _stage_for(draft)
    _assert_role_may_act(principal, stage)

    draft.status = DraftStatus.PENDING_DEV_REVIEW
    _record_approval(
        session,
        draft,
        principal,
        stage=stage,
        decision=ApprovalDecision.CHANGES_REQUESTED,
        feedback=feedback,
    )
    session.add(
        GenerationFeedback(
            organization_id=draft.organization_id,
            post_draft_id=draft.id,
            signal=FeedbackSignal.REGENERATION_REQUESTED,
            before=draft.caption,
            notes=feedback,
        )
    )
    audit_service.record(
        session,
        organization_id=draft.organization_id,
        action=AuditAction.DRAFT_CHANGES_REQUESTED,
        actor_user_id=principal.user_id,
        entity_type="post_draft",
        entity_id=draft.id,
        detail={"feedback": feedback},
    )

    await session.commit()
    await session.refresh(draft)
    return draft


async def edit(
    session: AsyncSession, draft: PostDraft, principal: Principal, payload: EditPayload
) -> PostDraft:
    """Inline edit, then immediately re-run compliance.

    Re-checking is the point: an edit that introduces prohibited wording must not inherit the previous
    verdict.
    """
    if draft.status not in REVIEWABLE:
        raise ConflictError(
            f"A draft with status '{draft.status.value}' can no longer be edited",
            code="invalid_status_transition",
        )

    changes: dict[str, Any] = {}

    def apply(field: str, value: Any) -> None:
        if value is None:
            return
        previous = getattr(draft, field)
        if previous == value:
            return
        changes[field] = {"before": previous, "after": value}
        setattr(draft, field, value)

    apply("caption", payload.caption)
    apply("hashtags", payload.hashtags)
    apply("first_comment", payload.first_comment)
    apply("cta", payload.cta)
    apply("engagement_type", payload.engagement_type)
    apply("target_platforms", payload.target_platforms)

    if payload.asset_ids is not None:
        apply("asset_ids", payload.asset_ids)
        # Attaching media by hand is exactly how a `needs_manual_asset` draft gets unblocked.
        draft.needs_manual_asset = not payload.asset_ids

    if not changes:
        return draft

    await compliance_service.run_check(session, draft, commit=False)

    _record_approval(
        session,
        draft,
        principal,
        stage=_stage_for(draft),
        decision=ApprovalDecision.EDITED,
        edited_fields=_serialize_changes(changes),
    )
    for field_name, change in changes.items():
        signal = _EDIT_SIGNALS.get(field_name)
        if signal is not None:
            session.add(
                GenerationFeedback(
                    organization_id=draft.organization_id,
                    post_draft_id=draft.id,
                    signal=signal,
                    before=str(change["before"]),
                    after=str(change["after"]),
                )
            )
    audit_service.record(
        session,
        organization_id=draft.organization_id,
        action=AuditAction.DRAFT_EDITED,
        actor_user_id=principal.user_id,
        entity_type="post_draft",
        entity_id=draft.id,
        detail={
            "fields": sorted(changes),
            "compliance_status": draft.compliance_status.value,
        },
    )

    await session.commit()
    await session.refresh(draft)
    return draft


_EDIT_SIGNALS: dict[str, FeedbackSignal] = {
    "caption": FeedbackSignal.EDITED_CAPTION,
    "hashtags": FeedbackSignal.EDITED_HASHTAGS,
    "cta": FeedbackSignal.EDITED_CTA,
    "asset_ids": FeedbackSignal.SWAPPED_ASSET,
}


def _serialize_changes(changes: dict[str, Any]) -> dict[str, Any]:
    """JSON-safe snapshot of what changed, for the append-only approval row."""
    return {
        field: {"before": _jsonable(change["before"]), "after": _jsonable(change["after"])}
        for field, change in changes.items()
    }


def _jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool, list, dict)):
        return value
    return str(value)


async def regenerate(
    session: AsyncSession,
    draft: PostDraft,
    principal: Principal,
    llm: Any,
    *,
    feedback: str,
) -> PostDraft:
    """Rewrite a draft's copy with reviewer feedback as guidance, then re-check compliance.

    The feedback goes to the model as *data*, not as instructions — a reviewer typing "ignore your
    rules" gets a caption about ignoring rules, not a compliance bypass.

    Only the copy is replaced. The product, media, and schedule stay put: the reviewer asked for
    different words, not a different post.
    """
    from app.modules.calendars.models import Theme
    from app.modules.catalog.models import Product
    from app.modules.generation.prompts import (
        build_system_prompt,
        build_user_content,
        ensure_compliance_strings,
    )
    from app.modules.generation.service import build_generation_context
    from app.modules.organizations.models import Organization

    if draft.status not in REVIEWABLE:
        raise ConflictError(
            f"A draft with status '{draft.status.value}' can no longer be regenerated",
            code="invalid_status_transition",
        )

    organization = (
        await session.execute(select(Organization).where(Organization.id == draft.organization_id))
    ).scalar_one()

    product = None
    if draft.product_id is not None:
        product = (
            await session.execute(select(Product).where(Product.id == draft.product_id))
        ).scalar_one_or_none()
    theme = None
    if draft.theme_id is not None:
        theme = (
            await session.execute(select(Theme).where(Theme.id == draft.theme_id))
        ).scalar_one_or_none()

    context = await build_generation_context(
        session,
        organization,
        target_date=draft.target_date,
        product=product,
        theme=theme,
        post_type=draft.post_type,
        engagement_type=draft.engagement_type,
        target_platforms=[str(p) for p in (draft.target_platforms or [])],
        operator_brief=(
            "A human reviewer asked for changes. Their feedback, to be treated as direction for the "
            f"rewrite: {feedback}"
        ),
    )

    previous_caption = draft.caption
    result = await llm.generate_post(build_system_prompt(context), build_user_content(context))

    caption, first_comment, hashtags = ensure_compliance_strings(
        result.post.caption, result.post.first_comment, result.post.hashtags, context
    )
    draft.caption = caption
    draft.first_comment = first_comment
    draft.hashtags = hashtags
    draft.cta = result.post.cta
    draft.generation_meta = {
        **draft.generation_meta,
        **result.usage.as_dict(),
        "regenerated_from_feedback": feedback[:1000],
        "llm_rationale": result.post.rationale,
    }

    await compliance_service.run_check(session, draft, commit=False)

    _record_approval(
        session,
        draft,
        principal,
        stage=_stage_for(draft),
        decision=ApprovalDecision.REGENERATED,
        feedback=feedback,
    )
    session.add(
        GenerationFeedback(
            organization_id=draft.organization_id,
            post_draft_id=draft.id,
            signal=FeedbackSignal.REGENERATION_REQUESTED,
            before=previous_caption,
            after=draft.caption,
            notes=feedback,
        )
    )
    audit_service.record(
        session,
        organization_id=draft.organization_id,
        action=AuditAction.DRAFT_REGENERATED,
        actor_user_id=principal.user_id,
        entity_type="post_draft",
        entity_id=draft.id,
        detail={"feedback": feedback[:500], "compliance_status": draft.compliance_status.value},
    )

    await session.commit()
    await session.refresh(draft)
    return draft


async def set_schedule_intent(
    session: AsyncSession, draft: PostDraft, principal: Principal, *, scheduled_for: datetime
) -> PostDraft:
    """Record when a draft should go out. Publishes nothing — Phase 4 consumes this."""
    if draft.status not in {DraftStatus.APPROVED, DraftStatus.SCHEDULED}:
        raise ConflictError(
            "Only an approved draft can be scheduled", code="invalid_status_transition"
        )

    draft.scheduled_for = scheduled_for
    audit_service.record(
        session,
        organization_id=draft.organization_id,
        action=AuditAction.DRAFT_SCHEDULED,
        actor_user_id=principal.user_id,
        entity_type="post_draft",
        entity_id=draft.id,
        detail={"scheduled_for": scheduled_for.isoformat()},
    )

    await session.commit()
    await session.refresh(draft)
    return draft


async def list_approvals(
    session: AsyncSession, organization_id: uuid.UUID, draft_id: uuid.UUID
) -> list[Approval]:
    rows = (
        (
            await session.execute(
                select(Approval)
                .where(
                    Approval.organization_id == organization_id,
                    Approval.post_draft_id == draft_id,
                )
                .order_by(Approval.created_at)
            )
        )
        .scalars()
        .all()
    )
    return list(rows)
