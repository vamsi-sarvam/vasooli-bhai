"""Async scheduler: cron-driven recurring analysed-report jobs.

Design
------
- `ScheduleStore`: SQLite persistence of `ScheduledJob` rows.
- `Scheduler`: an async loop. On each tick (default 30s) it pulls due jobs,
  invokes `ScheduleExecutor.run(job)`, and advances `next_fire_at`.
- `ScheduleExecutor` is a protocol — production wires it to the orchestrator
  + Slack poster. Tests can pass a fake.

Cadence is expressed as a standard 5-field cron expression. Convenience
helpers translate "hourly"/"daily"/"weekly"/"monthly" into cron strings.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol

import aiosqlite
from croniter import croniter

from copilot.logging_config import get_logger

log = get_logger(__name__)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT NOT NULL,
    cron            TEXT NOT NULL,
    payload_json    TEXT NOT NULL,
    origin_json     TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'active',
    created_at      TEXT NOT NULL,
    next_fire_at    TEXT NOT NULL,
    last_fired_at   TEXT,
    last_status     TEXT,
    last_error      TEXT
);
CREATE INDEX IF NOT EXISTS idx_sched_status_next ON scheduled_jobs (status, next_fire_at);
"""


CADENCE_PRESETS: dict[str, str] = {
    "hourly":    "0 * * * *",
    "daily":     "0 9 * * *",       # 9am
    "weekly":    "0 9 * * 1",       # Monday 9am
    "biweekly":  "0 9 * * 1/2",     # every other Monday 9am
    "monthly":   "0 9 1 * *",       # 1st of month, 9am
}


def cron_from_cadence(cadence: str) -> str:
    """Translate a human cadence keyword into a cron expression.

    `cadence` may already be a valid cron expression — in that case it's
    returned as-is (after validation).
    """
    lo = cadence.strip().lower()
    if lo in CADENCE_PRESETS:
        return CADENCE_PRESETS[lo]
    # Treat as raw cron — validate.
    if not croniter.is_valid(cadence):
        raise ValueError(f"unrecognised cadence and not a valid cron expression: {cadence!r}")
    return cadence


@dataclass(slots=True)
class ScheduledJob:
    id: int | None
    name: str
    cron: str
    payload: dict[str, Any] = field(default_factory=dict)
    origin: dict[str, Any] = field(default_factory=dict)
    status: str = "active"
    created_at: datetime | None = None
    next_fire_at: datetime | None = None
    last_fired_at: datetime | None = None
    last_status: str | None = None
    last_error: str | None = None


class ScheduleExecutor(Protocol):
    async def run(self, job: ScheduledJob) -> None:
        """Execute a single fire of `job`. Must not raise on user errors —
        surface them via the returned-from-store last_status/last_error."""


class ScheduleStore:
    """SQLite persistence layer for scheduled jobs."""

    def __init__(self, db_path: str) -> None:
        self._path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def init(self) -> None:
        Path(self._path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = await aiosqlite.connect(self._path)
        self._conn.row_factory = aiosqlite.Row
        await self._conn.executescript(_SCHEMA)
        await self._conn.commit()
        log.info("scheduler.store.initialised", path=self._path)

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    async def add(
        self,
        *,
        name: str,
        cron: str,
        payload: dict[str, Any],
        origin: dict[str, Any],
        now: datetime | None = None,
    ) -> ScheduledJob:
        assert self._conn is not None
        if not croniter.is_valid(cron):
            raise ValueError(f"invalid cron expression: {cron!r}")
        now = now or datetime.now(timezone.utc)
        next_fire = croniter(cron, now).get_next(datetime)
        cur = await self._conn.execute(
            """
            INSERT INTO scheduled_jobs
                (name, cron, payload_json, origin_json, status, created_at, next_fire_at)
            VALUES (?, ?, ?, ?, 'active', ?, ?)
            """,
            (
                name,
                cron,
                json.dumps(payload, default=str),
                json.dumps(origin, default=str),
                now.isoformat(),
                next_fire.isoformat(),
            ),
        )
        await self._conn.commit()
        job_id = cur.lastrowid
        log.info("scheduler.job.added", job_id=job_id, name=name, cron=cron)
        return ScheduledJob(
            id=job_id,
            name=name,
            cron=cron,
            payload=payload,
            origin=origin,
            status="active",
            created_at=now,
            next_fire_at=next_fire,
        )

    async def cancel(self, job_id: int) -> None:
        assert self._conn is not None
        await self._conn.execute(
            "UPDATE scheduled_jobs SET status = 'cancelled' WHERE id = ?", (job_id,)
        )
        await self._conn.commit()

    async def pause(self, job_id: int) -> None:
        assert self._conn is not None
        await self._conn.execute(
            "UPDATE scheduled_jobs SET status = 'paused' WHERE id = ?", (job_id,)
        )
        await self._conn.commit()

    async def resume(self, job_id: int, *, now: datetime | None = None) -> None:
        assert self._conn is not None
        now = now or datetime.now(timezone.utc)
        async with self._conn.execute(
            "SELECT cron FROM scheduled_jobs WHERE id = ?", (job_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            raise ValueError(f"no such job: {job_id}")
        next_fire = croniter(row["cron"], now).get_next(datetime)
        await self._conn.execute(
            "UPDATE scheduled_jobs SET status = 'active', next_fire_at = ? WHERE id = ?",
            (next_fire.isoformat(), job_id),
        )
        await self._conn.commit()

    async def list_all(self) -> list[ScheduledJob]:
        assert self._conn is not None
        async with self._conn.execute(
            "SELECT * FROM scheduled_jobs ORDER BY created_at DESC"
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_job(r) for r in rows]

    async def due(self, *, now: datetime | None = None) -> list[ScheduledJob]:
        assert self._conn is not None
        now = now or datetime.now(timezone.utc)
        async with self._conn.execute(
            """
            SELECT * FROM scheduled_jobs
             WHERE status = 'active' AND next_fire_at <= ?
             ORDER BY next_fire_at ASC
            """,
            (now.isoformat(),),
        ) as cur:
            rows = await cur.fetchall()
        return [_row_to_job(r) for r in rows]

    async def mark_fired(
        self,
        job_id: int,
        *,
        status: str,
        error: str | None,
        now: datetime | None = None,
    ) -> None:
        assert self._conn is not None
        now = now or datetime.now(timezone.utc)
        async with self._conn.execute(
            "SELECT cron FROM scheduled_jobs WHERE id = ?", (job_id,)
        ) as cur:
            row = await cur.fetchone()
        if row is None:
            return
        next_fire = croniter(row["cron"], now).get_next(datetime)
        await self._conn.execute(
            """
            UPDATE scheduled_jobs
               SET last_fired_at = ?,
                   last_status   = ?,
                   last_error    = ?,
                   next_fire_at  = ?
             WHERE id = ?
            """,
            (now.isoformat(), status, error, next_fire.isoformat(), job_id),
        )
        await self._conn.commit()


class Scheduler:
    """Async cron loop. Call `start()` to spawn the background task."""

    def __init__(
        self,
        store: ScheduleStore,
        executor: ScheduleExecutor,
        *,
        tick_seconds: float = 30.0,
    ) -> None:
        self._store = store
        self._executor = executor
        self._tick = tick_seconds
        self._task: asyncio.Task[None] | None = None
        self._stop = asyncio.Event()

    async def start(self) -> None:
        if self._task is not None:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop(), name="copilot-scheduler")
        log.info("scheduler.started", tick_seconds=self._tick)

    async def stop(self) -> None:
        self._stop.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=5.0)
            except asyncio.TimeoutError:
                self._task.cancel()
            self._task = None

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick_once()
            except Exception as e:  # pragma: no cover — defensive
                log.exception("scheduler.tick.error", error=str(e))
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self._tick)
            except asyncio.TimeoutError:
                pass

    async def tick_once(self) -> int:
        """One iteration of the scheduler loop. Returns # of jobs fired."""
        due = await self._store.due()
        for job in due:
            await self._fire(job)
        return len(due)

    async def _fire(self, job: ScheduledJob) -> None:
        if job.id is None:
            return
        try:
            await self._executor.run(job)
            await self._store.mark_fired(job.id, status="ok", error=None)
            log.info("scheduler.job.fired", job_id=job.id, name=job.name)
        except Exception as e:
            await self._store.mark_fired(job.id, status="error", error=str(e))
            log.warning("scheduler.job.error", job_id=job.id, name=job.name, error=str(e))


def _row_to_job(r: aiosqlite.Row) -> ScheduledJob:
    return ScheduledJob(
        id=r["id"],
        name=r["name"],
        cron=r["cron"],
        payload=_loads(r["payload_json"]),
        origin=_loads(r["origin_json"]),
        status=r["status"],
        created_at=_parse(r["created_at"]),
        next_fire_at=_parse(r["next_fire_at"]),
        last_fired_at=_parse(r["last_fired_at"]),
        last_status=r["last_status"],
        last_error=r["last_error"],
    )


def _loads(s: str | None) -> dict[str, Any]:
    if not s:
        return {}
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return {}


def _parse(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.fromisoformat(s)
    except ValueError:
        return None
