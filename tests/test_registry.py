"""Tests for the artifact registry."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from copilot.metabase.registry import ArtifactKind, ArtifactPurpose, ArtifactRegistry


@pytest.fixture()
async def registry(tmp_path):
    db = tmp_path / "reg.sqlite3"
    r = ArtifactRegistry(str(db))
    await r.init()
    yield r
    await r.close()


async def test_record_and_list(registry):
    await registry.record(
        kind=ArtifactKind.CARD,
        metabase_id=42,
        purpose=ArtifactPurpose.TEMPORARY,
        origin={"slack_user": "u1", "thread_ts": "1.2"},
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    items = await registry.list_all()
    assert len(items) == 1
    assert items[0]["metabase_id"] == 42
    assert items[0]["origin"]["slack_user"] == "u1"


async def test_upsert_on_conflict(registry):
    now = datetime.now(timezone.utc)
    await registry.record(
        kind=ArtifactKind.CARD,
        metabase_id=42,
        purpose=ArtifactPurpose.TEMPORARY,
        origin={"v": 1},
        expires_at=now,
    )
    await registry.record(
        kind=ArtifactKind.CARD,
        metabase_id=42,
        purpose=ArtifactPurpose.PERSISTENT,
        origin={"v": 2},
        expires_at=None,
    )
    items = await registry.list_all()
    assert len(items) == 1
    assert items[0]["purpose"] == "persistent"
    assert items[0]["origin"]["v"] == 2


async def test_expired_temporary(registry):
    past = datetime.now(timezone.utc) - timedelta(hours=1)
    future = datetime.now(timezone.utc) + timedelta(hours=1)
    await registry.record(
        kind=ArtifactKind.CARD,
        metabase_id=1,
        purpose=ArtifactPurpose.TEMPORARY,
        origin={},
        expires_at=past,
    )
    await registry.record(
        kind=ArtifactKind.CARD,
        metabase_id=2,
        purpose=ArtifactPurpose.TEMPORARY,
        origin={},
        expires_at=future,
    )
    expired = await registry.expired_temporary()
    assert {x["metabase_id"] for x in expired} == {1}


async def test_mark_archived(registry):
    await registry.record(
        kind=ArtifactKind.CARD,
        metabase_id=7,
        purpose=ArtifactPurpose.TEMPORARY,
        origin={},
        expires_at=None,
    )
    await registry.mark_archived(ArtifactKind.CARD, 7)
    items = await registry.list_all()
    assert items[0]["status"] == "archived"
    assert items[0]["archived_at"] is not None
