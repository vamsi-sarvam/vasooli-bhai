"""Tests for the async Metabase client using `respx`."""

from __future__ import annotations

import httpx
import pytest
import respx

from copilot.config import MetabaseSettings
from copilot.metabase.client import MetabaseClient, MetabaseError


@pytest.fixture()
def settings() -> MetabaseSettings:
    return MetabaseSettings(
        METABASE_BASE_URL="https://example.com",
        METABASE_API_KEY="key",
        METABASE_TIMEOUT_SECONDS=5,
        METABASE_RATE_LIMIT_PER_SEC=100,
    )


@respx.mock
async def test_get_card_parses_response(settings):
    respx.get("https://example.com/api/card/1").mock(
        return_value=httpx.Response(
            200,
            json={
                "id": 1,
                "name": "Daily Connectivity",
                "dataset_query": {
                    "type": "native",
                    "database": 7,
                    "native": {"query": "SELECT 1"},
                },
            },
        )
    )

    client = MetabaseClient(settings)
    await client.start()
    try:
        card = await client.get_card(1)
    finally:
        await client.close()

    assert card.id == 1
    assert card.native_sql == "SELECT 1"
    assert card.database_id is None  # field not on response; harmless
    assert card.dataset_query is not None


@respx.mock
async def test_error_raises(settings):
    respx.get("https://example.com/api/card/99").mock(
        return_value=httpx.Response(404, text="not found")
    )

    client = MetabaseClient(settings)
    await client.start()
    try:
        with pytest.raises(MetabaseError) as ei:
            await client.get_card(99)
        assert ei.value.status_code == 404
    finally:
        await client.close()


@respx.mock
async def test_run_native_payload(settings):
    route = respx.post("https://example.com/api/dataset").mock(
        return_value=httpx.Response(200, json={"data": {"rows": [[1]], "cols": [{"name": "x"}]}})
    )

    client = MetabaseClient(settings)
    await client.start()
    try:
        out = await client.run_native(7, "SELECT 1")
    finally:
        await client.close()

    assert route.called
    req = route.calls.last.request
    body = req.content.decode()
    assert '"database":7' in body.replace(" ", "")
    assert '"SELECT 1"' in body
    assert out["data"]["rows"] == [[1]]
