"""Tests for move + audit_orphans hygiene tools."""

from __future__ import annotations

import httpx
import pytest
import respx

from copilot.config import MetabaseSettings
from copilot.metabase.client import MetabaseClient
from copilot.metabase.dashboards import DashboardManager
from copilot.metabase.registry import ArtifactKind, ArtifactPurpose, ArtifactRegistry
from copilot.metabase.scope import OutOfScopeError, ScopeGuard


@pytest.fixture()
def scoped_settings() -> MetabaseSettings:
    return MetabaseSettings(
        METABASE_BASE_URL="https://example.com",
        METABASE_API_KEY="k",
        METABASE_RATE_LIMIT_PER_SEC=100,
        METABASE_DEFAULT_COLLECTION_ID=418,
        METABASE_SCOPE_WRITE_COLLECTIONS="418,205",
    )


@pytest.fixture()
async def manager(tmp_path, scoped_settings):
    reg = ArtifactRegistry(str(tmp_path / "reg.sqlite3"))
    await reg.init()
    client = MetabaseClient(scoped_settings)
    await client.start()
    yield DashboardManager(client, reg, default_collection_id=418, scope=ScopeGuard(scoped_settings)), reg, client
    await client.close()
    await reg.close()


@respx.mock
async def test_move_card_to_allowed_collection(manager):
    mgr, _, _ = manager
    route = respx.put("https://example.com/api/card/55").mock(
        return_value=httpx.Response(200, json={"id": 55, "name": "n", "collection_id": 205})
    )
    out = await mgr.move_card(card_id=55, target_collection_id=205)
    assert route.called
    assert out.id == 55


async def test_move_card_to_disallowed_collection_rejected(manager):
    mgr, _, _ = manager
    with pytest.raises(OutOfScopeError):
        await mgr.move_card(card_id=55, target_collection_id=999)


@respx.mock
async def test_move_dashboard_to_allowed_collection(manager):
    mgr, _, _ = manager
    route = respx.put("https://example.com/api/dashboard/77").mock(
        return_value=httpx.Response(200, json={"id": 77, "name": "n", "collection_id": 205})
    )
    out = await mgr.move_dashboard(dashboard_id=77, target_collection_id=205)
    assert route.called
    assert out.id == 77


@respx.mock
async def test_audit_orphans_classifies_drift_in_place_and_missing(manager):
    mgr, reg, _ = manager
    # Record three artifacts: one in place, one drifted, one missing.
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
    await reg.record(
        kind=ArtifactKind.CARD,
        metabase_id=300,
        purpose=ArtifactPurpose.PERSISTENT,
        origin={},
        expires_at=None,
    )

    # Card 100 still in 418 (in_place)
    respx.get("https://example.com/api/card/100").mock(
        return_value=httpx.Response(200, json={"id": 100, "name": "ok", "collection_id": 418})
    )
    # Dashboard 200 drifted to 999
    respx.get("https://example.com/api/dashboard/200").mock(
        return_value=httpx.Response(200, json={"id": 200, "name": "drift", "collection_id": 999})
    )
    # Card 300 is missing (404)
    respx.get("https://example.com/api/card/300").mock(return_value=httpx.Response(404, text="not found"))

    out = await mgr.audit_orphans(expected_collection_id=418)
    in_place_ids = {x["metabase_id"] for x in out["in_place"]}
    drift_ids = {x["metabase_id"] for x in out["drift"]}
    missing_ids = {x["metabase_id"] for x in out["missing"]}
    assert in_place_ids == {100}
    assert drift_ids == {200}
    assert missing_ids == {300}


async def test_audit_orphans_skips_promotion_duplicates(manager):
    """A registered artifact with origin.duplicated_from = N is intentionally
    elsewhere and should not appear in the audit at all."""
    mgr, reg, _ = manager
    await reg.record(
        kind=ArtifactKind.DASHBOARD,
        metabase_id=909,
        purpose=ArtifactPurpose.PERSISTENT,
        origin={"duplicated_from": 101},
        expires_at=None,
    )
    out = await mgr.audit_orphans(expected_collection_id=418)
    all_ids = {x["metabase_id"] for x in out["in_place"] + out["drift"] + out["missing"]}
    assert 909 not in all_ids
