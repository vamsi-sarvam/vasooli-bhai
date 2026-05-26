"""Unified query engine.

Single backend: Metabase. Metabase fans out to ClickHouse / Postgres / etc.
internally based on `database_id`. We never bypass it.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from copilot.analytics.response_models import Backend, QueryResult
from copilot.logging_config import get_logger

if TYPE_CHECKING:
    from copilot.metabase.client import MetabaseClient

log = get_logger(__name__)


@dataclass(slots=True)
class QueryEngine:
    metabase: "MetabaseClient | None" = None

    async def run(
        self,
        *,
        database_id: int,
        sql: str,
    ) -> QueryResult:
        if self.metabase is None:
            raise RuntimeError("metabase client not configured")
        started = time.perf_counter()
        data = await self.metabase.run_native(database_id, sql)
        rows, columns = _metabase_rows_to_dicts(data)
        duration_ms = (time.perf_counter() - started) * 1000.0
        return QueryResult(
            backend=Backend.METABASE,
            rows=rows,
            row_count=len(rows),
            columns=columns,
            duration_ms=duration_ms,
            sql=sql,
        )


def _metabase_rows_to_dicts(payload: dict) -> tuple[list[dict], list[str]]:
    data = (payload or {}).get("data", {})
    cols = data.get("cols") or []
    rows = data.get("rows") or []
    names = [c.get("name") or c.get("display_name") or f"col_{i}" for i, c in enumerate(cols)]
    return [dict(zip(names, r, strict=False)) for r in rows], names
