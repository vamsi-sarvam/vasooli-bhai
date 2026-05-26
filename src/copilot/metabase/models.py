"""Pydantic models for the subset of Metabase entities we care about.

These are intentionally lenient (`extra="allow"`) — Metabase responses are
large and we only validate the fields we use downstream.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Loose(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


class Collection(_Loose):
    id: int | str
    name: str
    description: str | None = None
    location: str | None = None
    parent_id: int | None = None
    archived: bool = False


class DatasetQuery(_Loose):
    """A Metabase card's `dataset_query` block.

    `type` is optional — newer Metabase MBQL cards may omit it at the top
    level (the type lives inside the pMBQL structure instead).
    """

    type: str | None = None          # "native" | "query" | None (MBQL v2)
    database: int | None = None
    native: dict[str, Any] | None = None
    query: dict[str, Any] | None = None


class Card(_Loose):
    id: int
    name: str
    description: str | None = None
    collection_id: int | None = None
    database_id: int | None = None
    dataset_query: DatasetQuery | None = None
    display: str | None = None
    visualization_settings: dict[str, Any] | None = None
    archived: bool = False
    created_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def native_sql(self) -> str | None:
        if self.dataset_query and self.dataset_query.type == "native":
            return (self.dataset_query.native or {}).get("query")
        return None


class DashboardCard(_Loose):
    id: int
    card_id: int | None = None
    dashboard_tab_id: int | None = None
    parameter_mappings: list[dict[str, Any]] = Field(default_factory=list)


class Dashboard(_Loose):
    id: int
    name: str
    description: str | None = None
    collection_id: int | None = None
    archived: bool = False
    parameters: list[dict[str, Any]] = Field(default_factory=list)
    dashcards: list[DashboardCard] = Field(default_factory=list)
    tabs: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime | None = None
    updated_at: datetime | None = None


class Database(_Loose):
    id: int
    name: str
    engine: str | None = None


# ── Discovery output ───────────────────────────────────────────────────────


class KPICandidate(BaseModel):
    """A KPI-like measure inferred from a Metabase card during discovery."""

    name: str
    source_card_id: int
    source_card_name: str
    database_id: int | None
    sql: str | None
    inferred_dimensions: list[str] = Field(default_factory=list)
    inferred_measures: list[str] = Field(default_factory=list)
    inferred_filters: list[str] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)


class DiscoverySummary(BaseModel):
    collections_seen: int = 0
    dashboards_seen: int = 0
    cards_seen: int = 0
    native_sql_cards: int = 0
    kpi_candidates: int = 0
    errors: list[str] = Field(default_factory=list)
