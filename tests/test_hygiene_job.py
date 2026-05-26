"""Tests for the periodic HygieneJob worker."""

from __future__ import annotations

import httpx
import pytest
import respx

from copilot.config import MetabaseSettings
from copilot.metabase.client import MetabaseClient
from copilot.metabase.dashboards import DashboardManager
from copilot.metabase.hygiene import HygieneJob
from copilot.metabase.registry import ArtifactKind, ArtifactPurpose, ArtifactRegistry
from copilot.metabase.scope import ScopeGuard


@pytest.fixture()
async def env(tmp_path):
    settings = MetabaseSettings(
        METABASE_BASE_URL="https://example.com",
        METABASE_API_KEY="k",
        METABASE_RATE_LIMIT_PER_SEC=100,
        METABASE_DEFAULT_COLLECTION_ID=418,
        METABASE_SCOPE_WRITE_COLLECTIONS="418,205",
    )
    reg = ArtifactRegistry(str(tmp_path / "reg.sqlite3"))
    await reg.init()
    client = MetabaseClient(settings)
    await client.start()
    mgr = DashboardManager(client, reg, default_collection_id=418, scope=ScopeGuard(settings))
    yield mgr, reg, client
    await client.close()
    await reg.close()


@respx.mock
async def test_scan_once_reports_drift_and_in_place(env):
    mgr, reg, _ = env
    await reg.record(
        kind=ArtifactKind.CARD,
        metabase_id=100,
        purpose=ArtifactPurpose.PERSISTENT,
        origin={},
        expires_at=None,
    )
    await reg.record(
        kind=ArtifactKind.DASHBOARD,
        metabase_id=200,
        purpose=ArtifactPurpose.PERSISTENT,
        origin={},
        expires_at=None,
    )
    respx.get("https://example.com/api/card/100").mock(
        return_value=httpx.Response(200, json={"id": 100, "name": "x", "collection_id": 418})
    )
    respx.get("https://example.com/api/dashboard/200").mock(
        return_value=httpx.Response(200, json={"id": 200, "name": "y", "collection_id": 999})
    )

    job = HygieneJob(mgr, home_collection_id=418, interval_seconds=3600, auto_reclaim=False)
    result = await job.scan_once()
    assert {x["metabase_id"] for x in result["in_place"]} == {100}
    assert {x["metabase_id"] for x in result["drift"]} == {200}


@respx.mock
async def test_auto_reclaim_moves_drift_back(env):
    mgr, reg, _ = env
    await reg.record(
        kind=ArtifactKind.CARD,
        metabase_id=101,
        purpose=ArtifactPurpose.PERSISTENT,
        origin={},
        expires_at=None,
    )
    # First the audit observes drift to 205…
    respx.get("https://example.com/api/card/101").mock(
        return_value=httpx.Response(200, json={"id": 101, "name": "drifted", "collection_id": 205})
    )
    # …then auto-reclaim calls PUT to move it back to 418
    move_route = respx.put("https://example.com/api/card/101").mock(
        return_value=httpx.Response(200, json={"id": 101, "name": "drifted", "collection_id": 418})
    )

    job = HygieneJob(mgr, home_collection_id=418, interval_seconds=3600, auto_reclaim=True)
    await job.scan_once()
    assert move_route.called
    body = move_route.calls.last.request.content.decode()
    assert '"collection_id":418' in body.replace(" ", "")


async def test_scan_with_empty_registry(env):
    mgr, _, _ = env
    job = HygieneJob(mgr, home_collection_id=418, interval_seconds=3600)
    result = await job.scan_once()
    assert result == {"drift": [], "missing": [], "in_place": []}


@respx.mock
async def test_drift_without_auto_reclaim_does_not_move(env):
    mgr, reg, _ = env
    await reg.record(
        kind=ArtifactKind.DASHBOARD,
        metabase_id=300,
        purpose=ArtifactPurpose.PERSISTENT,
        origin={},
        expires_at=None,
    )
    respx.get("https://example.com/api/dashboard/300").mock(
        return_value=httpx.Response(200, json={"id": 300, "name": "drifted", "collection_id": 999})
    )
    # If auto_reclaim is off, PUT must NOT be called
    move_route = respx.put("https://example.com/api/dashboard/300").mock(
        return_value=httpx.Response(500, text="should not be called")
    )

    job = HygieneJob(mgr, home_collection_id=418, interval_seconds=3600, auto_reclaim=False)
    await job.scan_once()
    assert not move_route.called
