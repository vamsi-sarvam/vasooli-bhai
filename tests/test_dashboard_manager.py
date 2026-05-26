"""Tests for the DashboardManager (card / dashboard / alert / subscription).

We mock the underlying MetabaseClient with respx so no network is hit.
"""

from __future__ import annotations

import httpx
import pytest
import respx

from copilot.config import MetabaseSettings
from copilot.metabase.client import MetabaseClient
from copilot.metabase.dashboards import DashboardManager
from copilot.metabase.registry import ArtifactKind, ArtifactRegistry


@pytest.fixture()
def settings() -> MetabaseSettings:
    return MetabaseSettings(
        METABASE_BASE_URL="https://example.com",
        METABASE_API_KEY="key",
        METABASE_TIMEOUT_SECONDS=5,
        METABASE_RATE_LIMIT_PER_SEC=100,
    )


@pytest.fixture()
async def registry(tmp_path):
    r = ArtifactRegistry(str(tmp_path / "reg.sqlite3"))
    await r.init()
    yield r
    await r.close()


@pytest.fixture()
async def client_and_manager(settings, registry):
    client = MetabaseClient(settings)
    await client.start()
    mgr = DashboardManager(client, registry, default_collection_id=42)
    yield client, mgr
    await client.close()


@respx.mock
async def test_create_card_registers_artifact(client_and_manager):
    client, mgr = client_and_manager
    respx.post("https://example.com/api/card").mock(
        return_value=httpx.Response(
            200, json={"id": 101, "name": "x", "dataset_query": {"type": "native"}}
        )
    )
    origin = {"slack_user": "u1", "slack_channel": "C1", "slack_thread_ts": "1.2"}
    card = await mgr.create_card(
        name="My Card", database_id=7, sql="SELECT 1", origin=origin
    )
    assert card.id == 101

    # Registry should have a CARD entry
    items = [
        i
        for i in (await client_and_manager[1]._registry.list_all())  # noqa: SLF001
    ]
    assert any(i["kind"] == "card" and i["metabase_id"] == 101 for i in items)


@respx.mock
async def test_update_card_calls_put(client_and_manager):
    client, mgr = client_and_manager
    route = respx.put("https://example.com/api/card/101").mock(
        return_value=httpx.Response(200, json={"id": 101, "name": "renamed"})
    )
    card = await mgr.update_card(101, patch={"name": "renamed"})
    assert route.called
    assert card.id == 101
    assert card.name == "renamed"


@respx.mock
async def test_create_alert_records_in_registry(client_and_manager):
    client, mgr = client_and_manager
    respx.post("https://example.com/api/alert").mock(
        return_value=httpx.Response(200, json={"id": 555})
    )
    origin = {"slack_user": "u1", "slack_channel": "C1", "slack_thread_ts": "1.2"}
    out = await mgr.create_alert(card_id=101, origin=origin)
    assert out["id"] == 555

    items = await mgr._registry.list_all()  # noqa: SLF001
    assert any(i["kind"] == ArtifactKind.ALERT.value and i["metabase_id"] == 555 for i in items)


@respx.mock
async def test_duplicate_dashboard_with_scope_records_promotion(tmp_path, settings):
    """Duplicate from sandbox (418) → target collection (777) registers as new artifact."""
    from copilot.metabase.scope import ScopeGuard

    # Allow writes into both source (418) and target (777)
    scoped_settings = MetabaseSettings(
        METABASE_BASE_URL="https://example.com",
        METABASE_API_KEY="key",
        METABASE_TIMEOUT_SECONDS=5,
        METABASE_RATE_LIMIT_PER_SEC=100,
        METABASE_DEFAULT_COLLECTION_ID=418,
        METABASE_SCOPE_WRITE_COLLECTIONS="418,777",
    )
    scope = ScopeGuard(scoped_settings)
    reg = ArtifactRegistry(str(tmp_path / "reg.sqlite3"))
    await reg.init()
    client = MetabaseClient(scoped_settings)
    await client.start()
    mgr = DashboardManager(client, reg, default_collection_id=418, scope=scope)

    route = respx.post("https://example.com/api/dashboard/101/copy").mock(
        return_value=httpx.Response(200, json={"id": 909, "name": "promoted", "collection_id": 777})
    )
    origin = {"slack_user": "u1", "slack_channel": "C1", "slack_thread_ts": "1.2"}
    new_dash = await mgr.duplicate_dashboard(
        source_dashboard_id=101,
        target_collection_id=777,
        origin=origin,
        name="promoted",
    )
    assert route.called
    body = route.calls.last.request.content.decode()
    assert '"collection_id":777' in body or '"collection_id": 777' in body
    assert '"is_deep_copy":true' in body or '"is_deep_copy": true' in body
    assert new_dash.id == 909

    items = await reg.list_all()
    assert any(
        i["kind"] == ArtifactKind.DASHBOARD.value
        and i["metabase_id"] == 909
        and i["origin"].get("duplicated_from") == 101
        for i in items
    )
    await client.close()
    await reg.close()


@respx.mock
async def test_duplicate_dashboard_rejects_out_of_scope_target(tmp_path):
    """Target not in scope allowlist → OutOfScopeError, no HTTP call made."""
    from copilot.metabase.scope import OutOfScopeError, ScopeGuard

    scoped_settings = MetabaseSettings(
        METABASE_BASE_URL="https://example.com",
        METABASE_API_KEY="key",
        METABASE_DEFAULT_COLLECTION_ID=418,
        METABASE_SCOPE_WRITE_COLLECTIONS="418",  # 999 NOT in list
    )
    scope = ScopeGuard(scoped_settings)
    reg = ArtifactRegistry(str(tmp_path / "reg.sqlite3"))
    await reg.init()
    client = MetabaseClient(scoped_settings)
    await client.start()
    mgr = DashboardManager(client, reg, default_collection_id=418, scope=scope)

    with pytest.raises(OutOfScopeError):
        await mgr.duplicate_dashboard(
            source_dashboard_id=101, target_collection_id=999, origin={}
        )
    await client.close()
    await reg.close()


@respx.mock
async def test_create_subscription_records_in_registry(client_and_manager):
    client, mgr = client_and_manager
    respx.post("https://example.com/api/pulse").mock(
        return_value=httpx.Response(200, json={"id": 777})
    )
    origin = {"slack_user": "u1", "slack_channel": "C1", "slack_thread_ts": "1.2"}
    out = await mgr.create_subscription(
        name="Weekly IDFC",
        card_ids=[101],
        origin=origin,
        schedule={"schedule_type": "weekly", "schedule_day": "mon", "schedule_hour": 9},
        channels=[{"channel_type": "slack", "details": {"channel": "#analytics"}}],
    )
    assert out["id"] == 777
    items = await mgr._registry.list_all()  # noqa: SLF001
    assert any(
        i["kind"] == ArtifactKind.SUBSCRIPTION.value and i["metabase_id"] == 777 for i in items
    )
