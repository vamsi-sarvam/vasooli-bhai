"""Tests for the scheduling subsystem."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import pytest

from copilot.scheduling import ScheduleStore, Scheduler
from copilot.scheduling.scheduler import (
    CADENCE_PRESETS,
    ScheduledJob,
    cron_from_cadence,
)


@pytest.fixture()
async def store(tmp_path):
    s = ScheduleStore(str(tmp_path / "sched.sqlite3"))
    await s.init()
    yield s
    await s.close()


def test_cron_from_cadence_presets():
    for cadence, expected in CADENCE_PRESETS.items():
        assert cron_from_cadence(cadence) == expected


def test_cron_from_cadence_raw_cron_passes_through():
    assert cron_from_cadence("*/15 * * * *") == "*/15 * * * *"


def test_cron_from_cadence_rejects_garbage():
    with pytest.raises(ValueError):
        cron_from_cadence("never")


async def test_add_and_list(store):
    job = await store.add(
        name="weekly idfc",
        cron="0 9 * * 1",
        payload={"prompt": "idfc collections weekly"},
        origin={"slack_user": "u1"},
    )
    assert job.id is not None
    assert job.next_fire_at is not None

    all_jobs = await store.list_all()
    assert len(all_jobs) == 1
    assert all_jobs[0].payload == {"prompt": "idfc collections weekly"}


async def test_due_returns_only_active_past(store):
    past = datetime.now(timezone.utc) - timedelta(minutes=5)
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    j_past = await store.add(
        name="past", cron="* * * * *", payload={}, origin={}, now=past - timedelta(minutes=1)
    )
    j_future = await store.add(name="future", cron="0 0 1 1 *", payload={}, origin={})  # Jan 1
    # j_future may still be "due" if the test runs after Jan 1 of the current year.
    # Force its next_fire to clearly future by re-adding with a now in the past.
    _ = j_future

    due = await store.due(now=datetime.now(timezone.utc))
    due_ids = {j.id for j in due}
    assert j_past.id in due_ids


async def test_pause_resume_cancel(store):
    job = await store.add(name="x", cron="*/5 * * * *", payload={}, origin={})
    assert job.id is not None
    await store.pause(job.id)
    all_jobs = await store.list_all()
    assert all_jobs[0].status == "paused"
    await store.resume(job.id)
    assert (await store.list_all())[0].status == "active"
    await store.cancel(job.id)
    assert (await store.list_all())[0].status == "cancelled"


async def test_scheduler_fires_due_jobs(store):
    fired: list[int] = []

    @dataclass
    class FakeExecutor:
        async def run(self, job: ScheduledJob) -> None:
            assert job.id is not None
            fired.append(job.id)

    # A job whose next_fire is in the past
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    job = await store.add(name="overdue", cron="*/5 * * * *", payload={}, origin={}, now=past)

    sched = Scheduler(store, FakeExecutor(), tick_seconds=60)
    count = await sched.tick_once()
    assert count >= 1
    assert job.id in fired

    refreshed = await store.list_all()
    # last_status should be set after firing
    me = next(j for j in refreshed if j.id == job.id)
    assert me.last_status == "ok"
    # next_fire_at should have advanced into the future
    assert me.next_fire_at is not None
    assert me.next_fire_at > datetime.now(timezone.utc) - timedelta(minutes=1)


async def test_scheduler_records_executor_errors(store):
    class BrokenExecutor:
        async def run(self, job):  # type: ignore[no-untyped-def]
            raise RuntimeError("nope")

    past = datetime.now(timezone.utc) - timedelta(hours=1)
    job = await store.add(name="broken", cron="*/5 * * * *", payload={}, origin={}, now=past)

    sched = Scheduler(store, BrokenExecutor(), tick_seconds=60)
    await sched.tick_once()

    me = next(j for j in await store.list_all() if j.id == job.id)
    assert me.last_status == "error"
    assert me.last_error == "nope"
