"""Writing the audit trail.

`03-COMPLIANCE-AND-GUARDRAILS.md`: every approve, reject, edit, and publish action is recorded with
actor and timestamp. This is the evidence trail for a regulated category, so entries are never updated
or deleted — only appended.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.audit.models import AuditAction, AuditLog

logger = logging.getLogger(__name__)


def record(
    session: AsyncSession,
    *,
    organization_id: uuid.UUID,
    action: AuditAction,
    actor_user_id: uuid.UUID | None = None,
    entity_type: str | None = None,
    entity_id: uuid.UUID | None = None,
    detail: dict[str, Any] | None = None,
) -> AuditLog:
    """Add an audit entry to the session.

    Deliberately not committing: the entry belongs in the same transaction as the change it records,
    so an action and its audit row can never disagree.
    """
    entry = AuditLog(
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        detail=detail or {},
    )
    session.add(entry)
    logger.info(
        "audit",
        extra={
            "action": action.value,
            "entity_type": entity_type,
            "entity_id": str(entity_id) if entity_id else None,
            "actor_user_id": str(actor_user_id) if actor_user_id else None,
        },
    )
    return entry


async def list_entries(
    session: AsyncSession,
    organization_id: uuid.UUID,
    *,
    action: AuditAction | None = None,
    entity_id: uuid.UUID | None = None,
    limit: int = 100,
    offset: int = 0,
) -> tuple[list[AuditLog], int]:
    conditions = [AuditLog.organization_id == organization_id]
    if action is not None:
        conditions.append(AuditLog.action == action)
    if entity_id is not None:
        conditions.append(AuditLog.entity_id == entity_id)

    total = int(
        (
            await session.execute(select(func.count()).select_from(AuditLog).where(*conditions))
        ).scalar_one()
    )
    rows = (
        (
            await session.execute(
                select(AuditLog)
                .where(*conditions)
                .order_by(AuditLog.created_at.desc())
                .limit(limit)
                .offset(offset)
            )
        )
        .scalars()
        .all()
    )
    return list(rows), total
