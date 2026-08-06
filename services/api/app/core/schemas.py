"""Shared response shapes."""

from __future__ import annotations

from pydantic import BaseModel, Field


class Page[T](BaseModel):
    """Offset pagination, used consistently by every list endpoint (CONVENTIONS.md § API design)."""

    items: list[T]
    total: int
    limit: int
    offset: int


class PageParams(BaseModel):
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0)
