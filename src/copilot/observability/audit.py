"""Audit log — every outbound query / mutation persisted to SQLite.

Schema is intentionally simple. Once a production datastore is available,
swap the backend without changing callers.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import aiosqlite

from copilot.logging_config import get_logger

log = get_logger(__name__)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS audit (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    ts           TEXT NOT NULL,
    source       TEXT NOT NULL,
    action       TEXT NOT NULL,
    target       TEXT,
    duration_ms  REAL,
    status       TEXT NOT NULL,
    meta_json    TEXT
);

CREATE INDEX IF NOT EXISTS idx_audit_ts ON audit (ts);
CREATE INDEX IF NOT EXISTS idx_audit_source_action ON audit (source, action);
"""


class AuditLog:
    def __init__(self, db_path: str) -> None:
        self._path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def init(self) -> None:
        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(_SCHEMA)
        await self._conn.commit()
        log.info("audit.initialised", path=self._path)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def record(
        self,
        *,
        source: str,
        action: str,
        target: str | None,
        duration_ms: float | None,
        status: str,
        meta: dict[str, Any] | None = None,
    ) -> None:
        assert self._conn is not None, "audit not initialised"
        await self._conn.execute(
            """
            INSERT INTO audit (ts, source, action, target, duration_ms, status, meta_json)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                datetime.now(timezone.utc).isoformat(),
                source,
                action,
                target,
                duration_ms,
                status,
                json.dumps(meta or {}, default=str),
            ),
        )
        await self._conn.commit()

    async def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        assert self._conn is not None
        async with self._conn.execute(
            "SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,)
        ) as cur:
            rows = await cur.fetchall()
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            try:
                d["meta"] = json.loads(d.pop("meta_json") or "{}")
            except json.JSONDecodeError:
                d["meta"] = {}
            out.append(d)
        return out
