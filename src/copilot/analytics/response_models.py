"""Structured analytics response models.

Tools should return these (as dicts) so Claude reasons over typed data
rather than free-form blobs. The Slack formatter renders them.
"""

from __future__ import annotations

from datetime import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class Backend(str, Enum):
    METABASE = "metabase"


class QueryResult(BaseModel):
    backend: Backend
    rows: list[dict[str, Any]]
    row_count: int
    columns: list[str] = Field(default_factory=list)
    duration_ms: float
    sql: str | None = None
    truncated: bool = False
    note: str | None = None


class SeriesPoint(BaseModel):
    label: str
    value: float


class TimeSeries(BaseModel):
    name: str
    points: list[SeriesPoint]
    unit: str | None = None


class RCAFinding(BaseModel):
    headline: str
    drivers: list[str] = Field(default_factory=list)
    quantified_impact: dict[str, float] = Field(default_factory=dict)
    confidence: float = 0.0
    evidence: list[str] = Field(default_factory=list)
    next_checks: list[str] = Field(default_factory=list)


class DashboardLink(BaseModel):
    name: str
    url: str
    purpose: str
    metabase_id: int
    expires_at: datetime | None = None
