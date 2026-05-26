"""Safe Metabase card / dashboard / alert / subscription management.

Every artifact created or modified here is:
1. Tagged in `description` (or wherever Metabase exposes one) with the
   originating Slack thread + user.
2. Recorded in the ArtifactRegistry with the appropriate kind + purpose.

We never hard-delete. Cleanup goes through `archive_*` + registry status
update. The hygiene job reaps expired temporary artifacts via archive.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from copilot.logging_config import get_logger
from copilot.metabase.client import MetabaseClient
from copilot.metabase.models import Card, Dashboard
from copilot.metabase.parameters import ParamSpec, build_template_tags_and_parameters
from copilot.metabase.registry import ArtifactKind, ArtifactPurpose, ArtifactRegistry
from copilot.metabase.scope import ScopeGuard

log = get_logger(__name__)


class DashboardManager:
    def __init__(
        self,
        client: MetabaseClient,
        registry: ArtifactRegistry,
        *,
        default_collection_id: int | None = None,
        scope: ScopeGuard | None = None,
    ) -> None:
        self._client = client
        self._registry = registry
        self._default_collection_id = default_collection_id
        self._scope = scope

    # ── Cards ─────────────────────────────────────────────────────────

    async def create_card(
        self,
        *,
        name: str,
        database_id: int,
        sql: str,
        origin: dict[str, Any],
        purpose: ArtifactPurpose = ArtifactPurpose.PERSISTENT,
        ttl_hours: int | None = None,
        display: str = "table",
        visualization_settings: dict[str, Any] | None = None,
        collection_id: int | None = None,
        parameters: list[ParamSpec] | None = None,
    ) -> Card:
        coll = (
            self._scope.resolve_write_collection(collection_id)
            if self._scope is not None
            else (collection_id or self._default_collection_id)
        )
        template_tags: dict[str, Any] = {}
        card_parameters: list[dict[str, Any]] = []
        if parameters:
            template_tags, card_parameters = build_template_tags_and_parameters(parameters)
        payload = {
            "name": _stamped_name(name, origin),
            "description": _stamped_description("copilot card", origin),
            "collection_id": coll,
            "dataset_query": {
                "type": "native",
                "database": database_id,
                "native": {"query": sql, "template-tags": template_tags},
            },
            "display": display,
            "visualization_settings": visualization_settings or {},
            "parameters": card_parameters,
        }
        card = await self._client.create_card(payload)
        expires = (
            datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
            if (purpose is ArtifactPurpose.TEMPORARY and ttl_hours)
            else None
        )
        await self._registry.record(
            kind=ArtifactKind.CARD,
            metabase_id=card.id,
            purpose=purpose,
            origin=origin,
            expires_at=expires,
        )
        log.info("dashboard.card.created", card_id=card.id, purpose=purpose.value)
        return card

    async def create_temporary_card(
        self,
        *,
        name: str,
        database_id: int,
        sql: str,
        origin: dict[str, Any],
        ttl_hours: int = 24,
        display: str = "table",
        collection_id: int | None = None,
    ) -> Card:
        """Convenience: create_card with TEMPORARY purpose and a TTL."""
        return await self.create_card(
            name=name,
            database_id=database_id,
            sql=sql,
            origin=origin,
            purpose=ArtifactPurpose.TEMPORARY,
            ttl_hours=ttl_hours,
            display=display,
            collection_id=collection_id,
        )

    async def update_card(
        self,
        card_id: int,
        *,
        patch: dict[str, Any],
        origin: dict[str, Any] | None = None,
    ) -> Card:
        """Patch a Metabase card.

        Accepts a partial payload — any subset of:
          name, description, dataset_query, display,
          visualization_settings, collection_id.
        """
        if origin and "description" in patch:
            patch = dict(patch)
            patch["description"] = _stamped_description(patch["description"], origin)
        card = await self._client.update_card(card_id, patch)
        log.info("dashboard.card.updated", card_id=card_id, fields=list(patch.keys()))
        return card

    # ── Dashboards ────────────────────────────────────────────────────

    async def create_dashboard(
        self,
        *,
        name: str,
        description: str | None,
        origin: dict[str, Any],
        purpose: ArtifactPurpose = ArtifactPurpose.PERSISTENT,
        ttl_hours: int | None = None,
        collection_id: int | None = None,
    ) -> Dashboard:
        coll = (
            self._scope.resolve_write_collection(collection_id)
            if self._scope is not None
            else (collection_id or self._default_collection_id)
        )
        payload = {
            "name": name,
            "description": _stamped_description(description or "", origin),
            "collection_id": coll,
            "parameters": [],
        }
        dash = await self._client.create_dashboard(payload)
        expires = (
            datetime.now(timezone.utc) + timedelta(hours=ttl_hours)
            if (purpose is ArtifactPurpose.TEMPORARY and ttl_hours)
            else None
        )
        await self._registry.record(
            kind=ArtifactKind.DASHBOARD,
            metabase_id=dash.id,
            purpose=purpose,
            origin=origin,
            expires_at=expires,
        )
        log.info("dashboard.created", dashboard_id=dash.id, name=name)
        return dash

    async def update_dashboard(
        self,
        dashboard_id: int,
        *,
        patch: dict[str, Any],
    ) -> Dashboard:
        dash = await self._client.update_dashboard(dashboard_id, patch)
        log.info("dashboard.updated", dashboard_id=dashboard_id, fields=list(patch.keys()))
        return dash

    async def move_card(self, *, card_id: int, target_collection_id: int) -> Card:
        """Move an existing card to a different collection. Scope-checked."""
        if self._scope is not None:
            self._scope.assert_writeable_collection(target_collection_id)
        card = await self._client.update_card(card_id, {"collection_id": target_collection_id})
        log.info("dashboard.card.moved", card_id=card_id, target_collection=target_collection_id)
        return card

    async def move_dashboard(
        self, *, dashboard_id: int, target_collection_id: int
    ) -> Dashboard:
        """Move an existing dashboard to a different collection. Scope-checked."""
        if self._scope is not None:
            self._scope.assert_writeable_collection(target_collection_id)
        dash = await self._client.update_dashboard(
            dashboard_id, {"collection_id": target_collection_id}
        )
        log.info("dashboard.moved", dashboard_id=dashboard_id, target_collection=target_collection_id)
        return dash

    async def audit_orphans(
        self, *, expected_collection_id: int
    ) -> dict[str, list[dict[str, Any]]]:
        """Scan the registry; flag artifacts whose Metabase collection_id
        drifted away from `expected_collection_id` without an explicit
        promotion record.

        Returns a dict `{drift: [...], missing: [...], in_place: [...]}`.
        """
        from copilot.metabase.client import MetabaseError

        items = await self._registry.list_all(limit=1000)
        drift: list[dict[str, Any]] = []
        missing: list[dict[str, Any]] = []
        in_place: list[dict[str, Any]] = []

        for it in items:
            kind = it.get("kind")
            mb_id = it.get("metabase_id")
            origin = it.get("origin") or {}
            # If this artifact was a promotion duplicate (duplicated_from set), skip — it's
            # intentionally somewhere else.
            if origin.get("duplicated_from"):
                continue
            try:
                if kind == ArtifactKind.CARD.value:
                    obj = await self._client.get_card(int(mb_id))
                    actual = obj.collection_id
                elif kind == ArtifactKind.DASHBOARD.value:
                    obj = await self._client.get_dashboard(int(mb_id))
                    actual = obj.collection_id
                else:
                    continue
            except MetabaseError as e:
                if e.status_code in (404, 410):
                    missing.append({"kind": kind, "metabase_id": mb_id, "error": str(e)})
                    continue
                raise

            entry = {
                "kind": kind,
                "metabase_id": mb_id,
                "expected_collection_id": expected_collection_id,
                "actual_collection_id": actual,
            }
            if actual == expected_collection_id:
                in_place.append(entry)
            else:
                drift.append(entry)

        return {"drift": drift, "missing": missing, "in_place": in_place}

    async def duplicate_dashboard(
        self,
        *,
        source_dashboard_id: int,
        target_collection_id: int,
        origin: dict[str, Any],
        name: str | None = None,
        description: str | None = None,
        is_deep_copy: bool = True,
    ) -> Dashboard:
        """Duplicate an existing dashboard into a target collection.

        Used for the stage-and-promote workflow: build in the default
        collection-test sandbox, then promote a copy to the team collection.
        Subject to ScopeGuard on `target_collection_id`.
        """
        if self._scope is not None:
            self._scope.assert_writeable_collection(target_collection_id)
        dup = await self._client.duplicate_dashboard(
            source_dashboard_id,
            name=name,
            description=description,
            collection_id=target_collection_id,
            is_deep_copy=is_deep_copy,
        )
        await self._registry.record(
            kind=ArtifactKind.DASHBOARD,
            metabase_id=dup.id,
            purpose=ArtifactPurpose.PERSISTENT,
            origin={**origin, "duplicated_from": source_dashboard_id},
            expires_at=None,
        )
        log.info(
            "dashboard.duplicated",
            source=source_dashboard_id,
            new=dup.id,
            target_collection=target_collection_id,
        )
        return dup

    async def add_card_to_dashboard(
        self,
        *,
        dashboard_id: int,
        card_id: int,
        size_x: int = 6,
        size_y: int = 4,
        row: int = 0,
        col: int = 0,
        dashboard_tab_id: int | None = None,
        parameter_mappings: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "cardId": card_id,
            "size_x": size_x,
            "size_y": size_y,
            "row": row,
            "col": col,
        }
        if dashboard_tab_id is not None:
            payload["dashboard_tab_id"] = dashboard_tab_id
        if parameter_mappings:
            payload["parameter_mappings"] = parameter_mappings
        result = await self._client.add_card_to_dashboard(dashboard_id, payload)
        log.info("dashboard.card.attached", dashboard_id=dashboard_id, card_id=card_id)
        return result

    async def build_standard_dashboard(
        self,
        *,
        name: str,
        org_id: str,
        app_id: str = "",
        database_id: int = 13,
        origin: dict[str, Any],
        description: str | None = None,
        custom_cards: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Build a standard 3-tab collections dashboard via StandardDashboardBuilder."""
        from copilot.metabase.template import StandardDashboardBuilder

        base_url = str(self._client._settings.base_url).rstrip("/")
        builder = StandardDashboardBuilder(self._client, self, base_url=base_url)
        return await builder.build(
            name=name,
            org_id=org_id,
            app_id=app_id,
            database_id=database_id,
            origin=origin,
            description=description,
            custom_cards=custom_cards,
        )

    # ── Alerts ────────────────────────────────────────────────────────

    async def create_alert(
        self,
        *,
        card_id: int,
        origin: dict[str, Any],
        alert_condition: str = "goal",
        alert_above_goal: bool = False,
        alert_first_only: bool = False,
        channels: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Create a Metabase alert on a card.

        `channels` follows Metabase's pulse-channel schema. If None, the alert
        will be created without channels and must be edited later in Metabase
        to add a delivery target.
        """
        payload: dict[str, Any] = {
            "card": {"id": card_id, "include_csv": False, "include_xls": False},
            "alert_condition": alert_condition,
            "alert_above_goal": alert_above_goal,
            "alert_first_only": alert_first_only,
            "channels": channels or [],
        }
        result = await self._client.create_alert(payload)
        alert_id = int(result.get("id", 0))
        if alert_id:
            await self._registry.record(
                kind=ArtifactKind.ALERT,
                metabase_id=alert_id,
                purpose=ArtifactPurpose.PERSISTENT,
                origin=origin,
                expires_at=None,
            )
        log.info("alert.created", alert_id=alert_id, card_id=card_id)
        return result

    # ── Subscriptions (Pulses) ────────────────────────────────────────

    async def create_subscription(
        self,
        *,
        name: str,
        card_ids: list[int],
        origin: dict[str, Any],
        schedule: dict[str, Any],
        channels: list[dict[str, Any]] | None = None,
        collection_id: int | None = None,
    ) -> dict[str, Any]:
        """Create a Metabase Pulse / Subscription.

        `schedule` example:
            {"schedule_type": "weekly", "schedule_day": "mon", "schedule_hour": 9}
        `channels` example (Slack):
            [{"channel_type": "slack", "details": {"channel": "#analytics"}}]
        """
        cards = [
            {"id": cid, "include_csv": False, "include_xls": False}
            for cid in card_ids
        ]
        ch = channels or []
        # Apply the schedule to each channel (Metabase pulse model)
        for c in ch:
            c.setdefault("schedule_type", schedule.get("schedule_type", "daily"))
            c.setdefault("schedule_hour", schedule.get("schedule_hour", 9))
            if "schedule_day" in schedule:
                c.setdefault("schedule_day", schedule["schedule_day"])

        coll = (
            self._scope.resolve_write_collection(collection_id)
            if self._scope is not None
            else (collection_id or self._default_collection_id)
        )
        payload = {
            "name": _stamped_name(name, origin),
            "cards": cards,
            "channels": ch,
            "skip_if_empty": False,
            "collection_id": coll,
        }
        result = await self._client.create_pulse(payload)
        pulse_id = int(result.get("id", 0))
        if pulse_id:
            await self._registry.record(
                kind=ArtifactKind.SUBSCRIPTION,
                metabase_id=pulse_id,
                purpose=ArtifactPurpose.PERSISTENT,
                origin=origin,
                expires_at=None,
            )
        log.info("subscription.created", subscription_id=pulse_id, name=name)
        return result


def _stamped_name(name: str, origin: dict[str, Any]) -> str:
    # Attribution at the end: "IDFC Harsher LANs Today - copilot:U09PW7QULNT"
    user = origin.get("slack_user") or "copilot"
    return f"{name} - copilot:{user}"


def _stamped_description(prefix: str, origin: dict[str, Any]) -> str:
    user = origin.get("slack_user", "?")
    bits = [
        f"Created by Vasooli Bhai (samvaad-analytics-copilot) at {datetime.now(timezone.utc).isoformat()}.",
        f"Requested by: {user}",
        f"Slack channel: {origin.get('slack_channel', '?')}",
        f"Slack thread: {origin.get('slack_thread_ts', '?')}",
    ]
    if prefix:
        bits.insert(0, prefix)
    return "\n".join(bits)
