"""`decision_runs` — a record of every "plan the day" run.

Kept so that when someone asks "why on earth did it feature that bottle", the answer is a row, not a
guess: the full scored shortlist, the signals used, and a plain-English rationale.
"""

from __future__ import annotations

import uuid
from datetime import date
from enum import StrEnum
from typing import Any

from sqlalchemy import Date, ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import Uuid

from app.core.db import Base, JSONType, TimestampMixin, UUIDPrimaryKeyMixin, pg_enum


class DecisionRunStatus(StrEnum):
    SUCCESS = "success"
    NO_CANDIDATES = "no_candidates"
    FAILED = "failed"


class DecisionRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "decision_runs"
    __table_args__ = (Index("ix_decision_runs_org_run_date", "organization_id", "run_date"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False
    )
    run_date: Mapped[date] = mapped_column(Date, nullable=False)
    # The scored shortlist with every signal that contributed, so a ranking can be re-explained later.
    candidates: Mapped[dict[str, Any]] = mapped_column(JSONType, nullable=False, default=dict)
    selected_product_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("products.id", ondelete="SET NULL")
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[DecisionRunStatus] = mapped_column(
        pg_enum(DecisionRunStatus, "decision_run_status"),
        nullable=False,
        default=DecisionRunStatus.SUCCESS,
    )
