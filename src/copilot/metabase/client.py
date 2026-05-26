"""Async Metabase REST client.

Auth: API key in `X-API-KEY`. Session-token auth can be added later if needed.

Wrapped with:
- httpx async client
- retry (tenacity) on transient failures
- async token-bucket rate limiting
- audit logging for every state-changing call
"""

from __future__ import annotations

import time
from typing import Any

import httpx
from tenacity import (
    AsyncRetrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from copilot.config import MetabaseSettings
from copilot.logging_config import get_logger
from copilot.metabase.models import Card, Collection, Dashboard, Database
from copilot.observability.audit import AuditLog
from copilot.utils.rate_limit import AsyncTokenBucket

log = get_logger(__name__)

_RETRYABLE = (httpx.TransportError, httpx.RemoteProtocolError)


class MetabaseError(RuntimeError):
    """Raised on non-2xx responses from Metabase."""

    def __init__(self, status_code: int, message: str, *, body: Any = None) -> None:
        super().__init__(f"[{status_code}] {message}")
        self.status_code = status_code
        self.body = body


class MetabaseClient:
    """Thin async wrapper over the Metabase REST API."""

    def __init__(self, settings: MetabaseSettings, *, audit: AuditLog | None = None) -> None:
        self._settings = settings
        self._audit = audit
        self._client: httpx.AsyncClient | None = None
        self._bucket = AsyncTokenBucket(rate=settings.rate_limit_per_sec, capacity=max(int(settings.rate_limit_per_sec), 1))

    # ── lifecycle ─────────────────────────────────────────────────────

    async def start(self) -> None:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "X-API-KEY": self._settings.api_key.get_secret_value(),
        }
        self._client = httpx.AsyncClient(
            base_url=self._settings.base_url.rstrip("/"),
            headers=headers,
            timeout=httpx.Timeout(self._settings.timeout_seconds),
        )
        log.info("metabase.client.started", base_url=self._settings.base_url)

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # ── core request ──────────────────────────────────────────────────

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        audit_kind: str | None = None,
    ) -> Any:
        if self._client is None:
            raise RuntimeError("MetabaseClient not started")

        await self._bucket.acquire()
        started = time.perf_counter()

        async for attempt in AsyncRetrying(
            stop=stop_after_attempt(3),
            wait=wait_exponential(multiplier=0.5, min=0.5, max=4.0),
            retry=retry_if_exception_type(_RETRYABLE),
            reraise=True,
        ):
            with attempt:
                resp = await self._client.request(method, path, params=params, json=json)

        duration_ms = (time.perf_counter() - started) * 1000.0

        if resp.status_code >= 400:
            text = resp.text[:500]
            log.warning(
                "metabase.request.error",
                method=method,
                path=path,
                status=resp.status_code,
                duration_ms=duration_ms,
                body=text,
            )
            raise MetabaseError(resp.status_code, text, body=text)

        if audit_kind and self._audit is not None:
            await self._audit.record(
                source="metabase",
                action=audit_kind,
                target=path,
                duration_ms=duration_ms,
                status="ok",
                meta={"method": method, "params": params},
            )

        if not resp.content:
            return None
        return resp.json()

    # ── read endpoints ────────────────────────────────────────────────

    async def list_databases(self) -> list[Database]:
        data = await self._request("GET", "/api/database")
        items = data.get("data", data) if isinstance(data, dict) else data
        return [Database.model_validate(x) for x in items]

    async def list_collections(self) -> list[Collection]:
        data = await self._request("GET", "/api/collection")
        return [Collection.model_validate(x) for x in data]

    async def get_collection(self, collection_id: int) -> Collection:
        data = await self._request("GET", f"/api/collection/{collection_id}")
        return Collection.model_validate(data)

    async def collection_items(self, collection_id: int) -> list[dict[str, Any]]:
        data = await self._request("GET", f"/api/collection/{collection_id}/items")
        if isinstance(data, dict) and "data" in data:
            return data["data"]
        return data or []

    async def get_dashboard(self, dashboard_id: int) -> Dashboard:
        data = await self._request("GET", f"/api/dashboard/{dashboard_id}")
        return Dashboard.model_validate(data)

    async def get_card(self, card_id: int) -> Card:
        data = await self._request("GET", f"/api/card/{card_id}")
        return Card.model_validate(data)

    async def search(
        self,
        query: str | None = None,
        *,
        models: list[str] | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        params: dict[str, Any] = {"limit": limit}
        if query:
            params["q"] = query
        if models:
            params["models"] = models
        data = await self._request("GET", "/api/search", params=params)
        if isinstance(data, dict):
            return data.get("data", [])
        return data or []

    # ── execution ─────────────────────────────────────────────────────

    async def run_card(self, card_id: int, *, parameters: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if parameters:
            payload["parameters"] = parameters
        return await self._request(
            "POST",
            f"/api/card/{card_id}/query",
            json=payload,
            audit_kind="run_card",
        )

    async def run_native(
        self,
        database_id: int,
        sql: str,
        *,
        parameters: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        payload = {
            "database": database_id,
            "type": "native",
            "native": {"query": sql, "template-tags": {}},
            "parameters": parameters or [],
        }
        return await self._request("POST", "/api/dataset", json=payload, audit_kind="run_native")

    # ── visualisation export ──────────────────────────────────────────

    async def get_card_png(self, card_id: int) -> bytes:
        """Render a card as a PNG (the same image Metabase uses for pulses).

        Returns the raw PNG bytes. Raises `MetabaseError` on non-2xx.
        """
        if self._client is None:
            raise RuntimeError("MetabaseClient not started")
        await self._bucket.acquire()
        # Metabase exposes the pulse-style renderer here.
        resp = await self._client.get(f"/api/pulse/preview_card_png/{card_id}")
        if resp.status_code >= 400:
            raise MetabaseError(resp.status_code, resp.text[:500])
        if self._audit is not None:
            await self._audit.record(
                source="metabase",
                action="get_card_png",
                target=f"/api/pulse/preview_card_png/{card_id}",
                duration_ms=None,
                status="ok",
                meta={"size_bytes": len(resp.content)},
            )
        return resp.content

    # ── hard-delete (gated by 2-step confirmation in tools layer) ─────

    async def delete_card(self, card_id: int) -> None:
        """Hard-delete a card. The ONLY caller is the confirmation tool;
        nothing else in the codebase reaches DELETE /api/card/:id."""
        await self._request(
            "DELETE", f"/api/card/{card_id}", audit_kind="delete_card"
        )

    # ── creation (gated) ──────────────────────────────────────────────

    async def create_card(self, payload: dict[str, Any]) -> Card:
        data = await self._request("POST", "/api/card", json=payload, audit_kind="create_card")
        return Card.model_validate(data)

    async def update_card(self, card_id: int, payload: dict[str, Any]) -> Card:
        data = await self._request("PUT", f"/api/card/{card_id}", json=payload, audit_kind="update_card")
        return Card.model_validate(data)

    async def create_dashboard(self, payload: dict[str, Any]) -> Dashboard:
        data = await self._request("POST", "/api/dashboard", json=payload, audit_kind="create_dashboard")
        return Dashboard.model_validate(data)

    async def update_dashboard(self, dashboard_id: int, payload: dict[str, Any]) -> Dashboard:
        data = await self._request(
            "PUT", f"/api/dashboard/{dashboard_id}", json=payload, audit_kind="update_dashboard"
        )
        return Dashboard.model_validate(data)

    async def add_card_to_dashboard(
        self, dashboard_id: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """Add a single card via POST (pre-v49 Metabase).

        Raises MetabaseError(404) on v49+ — callers should use
        `set_dashboard_cards_bulk` instead.
        """
        return await self._request(
            "POST",
            f"/api/dashboard/{dashboard_id}/cards",
            json=payload,
            audit_kind="add_dashcard",
        )

    async def set_dashboard_cards_bulk(
        self,
        dashboard_id: int,
        dashcards: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Set ALL cards on a dashboard in one call (Metabase v49+ PUT endpoint).

        Each item in `dashcards` must include:
          id              : negative int (-1, -2, …) for new cards
          card_id         : existing Metabase card/question ID
          row, col        : grid position
          size_x, size_y  : grid dimensions
          parameter_mappings: list of param→template-tag bindings (may be [])

        Returns the updated dashboard object.

        Note: Metabase's handler destructures `{:keys [cards]}` from the
        request body, so the array MUST be wrapped as ``{"cards": [...]}``.
        Sending the bare array returns 2xx but attaches nothing.
        """
        return await self._request(
            "PUT",
            f"/api/dashboard/{dashboard_id}/cards",
            json={"cards": dashcards},
            audit_kind="set_dashcards_bulk",
        )

    async def duplicate_dashboard(
        self,
        dashboard_id: int,
        *,
        name: str | None = None,
        description: str | None = None,
        collection_id: int | None = None,
        is_deep_copy: bool = True,
    ) -> Dashboard:
        """Copy a Metabase dashboard (and its cards if `is_deep_copy`).

        Uses Metabase's `POST /api/dashboard/:id/copy`. Returns the new dashboard.
        """
        payload: dict[str, Any] = {"is_deep_copy": is_deep_copy}
        if name is not None:
            payload["name"] = name
        if description is not None:
            payload["description"] = description
        if collection_id is not None:
            payload["collection_id"] = collection_id
        data = await self._request(
            "POST",
            f"/api/dashboard/{dashboard_id}/copy",
            json=payload,
            audit_kind="duplicate_dashboard",
        )
        return Dashboard.model_validate(data)

    # ── archive (the only deletion-shaped op we expose) ───────────────

    async def archive_card(self, card_id: int) -> Card:
        """Soft-archive a card. NEVER hard-delete from this client."""
        data = await self._request(
            "PUT",
            f"/api/card/{card_id}",
            json={"archived": True},
            audit_kind="archive_card",
        )
        return Card.model_validate(data)

    async def archive_dashboard(self, dashboard_id: int) -> Dashboard:
        """Soft-archive a dashboard. NEVER hard-delete from this client."""
        data = await self._request(
            "PUT",
            f"/api/dashboard/{dashboard_id}",
            json={"archived": True},
            audit_kind="archive_dashboard",
        )
        return Dashboard.model_validate(data)

    # ── alerts ────────────────────────────────────────────────────────
    # Metabase alerts fire when a card's result crosses a threshold.
    # Endpoint: /api/alert  (POST = create, PUT /api/alert/:id = update)

    async def create_alert(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/alert", json=payload, audit_kind="create_alert")

    async def update_alert(self, alert_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "PUT", f"/api/alert/{alert_id}", json=payload, audit_kind="update_alert"
        )

    async def list_alerts(self) -> list[dict[str, Any]]:
        data = await self._request("GET", "/api/alert")
        return data if isinstance(data, list) else data.get("data", [])

    async def archive_alert(self, alert_id: int) -> dict[str, Any]:
        """Soft-archive a Metabase alert."""
        return await self._request(
            "PUT",
            f"/api/alert/{alert_id}",
            json={"archived": True},
            audit_kind="archive_alert",
        )

    # ── pulses / subscriptions ────────────────────────────────────────
    # Metabase Pulses (a.k.a. subscriptions) schedule delivery of a card
    # or dashboard to a channel (Slack, email).
    # Endpoint: /api/pulse  (POST = create, PUT /api/pulse/:id = update)

    async def create_pulse(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/api/pulse", json=payload, audit_kind="create_pulse")

    async def update_pulse(self, pulse_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            "PUT", f"/api/pulse/{pulse_id}", json=payload, audit_kind="update_pulse"
        )

    async def archive_pulse(self, pulse_id: int) -> dict[str, Any]:
        return await self._request(
            "PUT",
            f"/api/pulse/{pulse_id}",
            json={"archived": True},
            audit_kind="archive_pulse",
        )

    # ── tabs ──────────────────────────────────────────────────────────

    async def create_tab(self, dashboard_id: int, name: str) -> dict[str, Any]:
        """Create a single dashboard tab via POST (Metabase v46+ POST endpoint).

        Raises MetabaseError with status_code=404 if not supported — callers
        should fall back to `create_tabs_batch`.
        """
        return await self._request(
            "POST",
            f"/api/dashboard/{dashboard_id}/tabs",
            json={"name": name},
            audit_kind="create_tab",
        )

    async def create_tabs_batch(
        self, dashboard_id: int, tab_names: list[str]
    ) -> list[dict[str, Any]]:
        """Create multiple tabs at once via PUT /api/dashboard/:id.

        This works on all Metabase versions that support tabs (v46+), including
        those where the POST /api/dashboard/:id/tabs endpoint is absent.

        Returns a list of tab dicts, each with at least {"id": <int>, "name": <str>}.
        """
        payload = {"tabs": [{"name": n} for n in tab_names]}
        result = await self._request(
            "PUT",
            f"/api/dashboard/{dashboard_id}",
            json=payload,
            audit_kind="update_dashboard_tabs",
        )
        # PUT returns the full dashboard — extract the tabs array
        tabs: list[dict[str, Any]] = result.get("tabs") or []
        return tabs

    # ── data export ───────────────────────────────────────────────────

    async def export_card_data(self, card_id: int, fmt: str = "csv") -> bytes:
        """Export card query results as raw bytes (CSV by default)."""
        if self._client is None:
            raise RuntimeError("MetabaseClient not started")
        await self._bucket.acquire()
        resp = await self._client.get(
            f"/api/card/{card_id}/query/export", params={"format": fmt},
        )
        if resp.status_code >= 400:
            raise MetabaseError(resp.status_code, resp.text[:500])
        return resp.content

    # ── pulse send-now ────────────────────────────────────────────────

    async def send_pulse_now(self, pulse_id: int) -> dict[str, Any]:
        """Trigger an immediate delivery of a Metabase pulse / subscription."""
        return await self._request(
            "POST", f"/api/pulse/{pulse_id}/send", audit_kind="send_pulse"
        )
