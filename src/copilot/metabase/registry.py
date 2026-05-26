"""Artifact registry — SQLite-backed.

Every Metabase asset the copilot creates is recorded here. The registry
drives the hygiene/cleanup job. Hard deletes never happen autonomously;
temporary artifacts past their TTL are *archived* (Metabase-side) and the
registry row is marked `archived`.
"""

from __future__ import annotations

import enum
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from copilot.logging_config import get_logger

log = get_logger(__name__)


class ArtifactKind(str, enum.Enum):
    DASHBOARD = "dashboard"
    CARD = "card"
    ALERT = "alert"
    SUBSCRIPTION = "subscription"
    SCHEDULE = "schedule"


class ArtifactPurpose(str, enum.Enum):
    TEMPORARY = "temporary"
    PERSISTENT = "persistent"


class ArtifactStatus(str, enum.Enum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    ORPHANED = "orphaned"


_SCHEMA = """
CREATE TABLE IF NOT EXISTS artifacts (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    kind            TEXT NOT NULL,
    metabase_id     INTEGER NOT NULL,
    purpose         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active',
    origin_json     TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    expires_at      TEXT,
    archived_at     TEXT,
    UNIQUE (kind, metabase_id)
);

CREATE INDEX IF NOT EXISTS idx_artifacts_purpose_status ON artifacts (purpose, status);
CREATE INDEX IF NOT EXISTS idx_artifacts_expires_at ON artifacts (expires_at);
"""


class ArtifactRegistry:
    def __init__(self, db_path: str) -> None:
        self._path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def init(self) -> None:
        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(_SCHEMA)
        await self._conn.commit()
        log.info("registry.initialised", path=self._path)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    # ── writes ────────────────────────────────────────────────────────

    async def record(
        self,
        *,
        kind: ArtifactKind,
        metabase_id: int,
        purpose: ArtifactPurpose,
        origin: dict[str, Any],
        expires_at: datetime | None,
    ) -> None:
        assert self._conn is not None, "registry not initialised"
        await self._conn.execute(
            """
            INSERT INTO artifacts (kind, metabase_id, purpose, status, origin_json, created_at, expires_at)
            VALUES (?, ?, ?, 'active', ?, ?, ?)
            ON CONFLICT (kind, metabase_id) DO UPDATE SET
                purpose = excluded.purpose,
                origin_json = excluded.origin_json,
                expires_at = excluded.expires_at
            """,
            (
                kind.value,
                metabase_id,
                purpose.value,
                json.dumps(origin, default=str),
                datetime.now(timezone.utc).isoformat(),
                expires_at.isoformat() if expires_at else None,
            ),
        )
        await self._conn.commit()

    async def mark_archived(self, kind: ArtifactKind, metabase_id: int) -> None:
        assert self._conn is not None
        await self._conn.execute(
            """
            UPDATE artifacts
               SET status = 'archived',
                   archived_at = ?
             WHERE kind = ? AND metabase_id = ?
            """,
            (datetime.now(timezone.utc).isoformat(), kind.value, metabase_id),
        )
        await self._conn.commit()

    async def mark_orphaned(self, kind: ArtifactKind, metabase_id: int) -> None:
        assert self._conn is not None
        await self._conn.execute(
            "UPDATE artifacts SET status = 'orphaned' WHERE kind = ? AND metabase_id = ?",
            (kind.value, metabase_id),
        )
        await self._conn.commit()

    # ── reads ─────────────────────────────────────────────────────────

    async def list_all(self, *, limit: int = 100) -> list[dict[str, Any]]:
        assert self._conn is not None
        async with self._conn.execute(
            "SELECT * FROM artifacts ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ) as cur:
            rows = await cur.fetchall()
        return [_row(r) for r in rows]

    async def list_orphans(self) -> list[dict[str, Any]]:
        assert self._conn is not None
        async with self._conn.execute(
            "SELECT * FROM artifacts WHERE status = 'orphaned' ORDER BY created_at DESC"
        ) as cur:
            rows = await cur.fetchall()
        return [_row(r) for r in rows]

    async def expired_temporary(self, *, now: datetime | None = None) -> list[dict[str, Any]]:
        assert self._conn is not None
        cutoff = (now or datetime.now(timezone.utc)).isoformat()
        async with self._conn.execute(
            """
            SELECT * FROM artifacts
             WHERE purpose = 'temporary'
               AND status = 'active'
               AND expires_at IS NOT NULL
               AND expires_at < ?
            """,
            (cutoff,),
        ) as cur:
            rows = await cur.fetchall()
        return [_row(r) for r in rows]


def _row(r: aiosqlite.Row) -> dict[str, Any]:
    out = dict(r)
    try:
        out["origin"] = json.loads(out.pop("origin_json"))
    except (KeyError, json.JSONDecodeError):
        out["origin"] = None
    return out
