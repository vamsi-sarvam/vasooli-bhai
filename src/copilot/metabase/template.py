"""StandardDashboardBuilder — builds a standard collections dashboard with
date-range filter parameters pre-wired to every card.

Layout
------
Tries to create three named tabs (Metabase v46+):
  Tab 1 — Summary    : 13 scalar/table/combo cards
  Tab 2 — Day Wise   : daily breakdown table
  Tab 3 — Hour Wise  : hourly breakdown table

Falls back automatically to a SINGLE-PAGE layout if the Metabase instance
is pre-v46 and returns 404 on the tabs endpoint. In that case all cards are
stacked vertically with section-header text cards as dividers.
"""

from __future__ import annotations

import uuid
from datetime import date, timedelta
from typing import Any

from copilot.logging_config import get_logger
from copilot.metabase.parameters import ParamSpec, build_template_tags_and_parameters

log = get_logger(__name__)

# ── LAN field candidates (checked against live data, in priority order) ──

_LAN_CANDIDATES = [
    "loan_number",
    "loan_account_number",
    "account_number",
    "contract_number",
    "loan_account_numbers",
    "customer_id",
    "lan",
    "contract_id",
    "application_number",
    "account_id",
]

# Fallback COALESCE — used when auto-detection finds nothing or fails
_UNIQUE_LAN = (
    "coalesce(\n"
    "    nullIf(JSONExtractString(initial_agent_variables,'loan_number'),''),\n"
    "    nullIf(JSONExtractString(initial_agent_variables,'loan_account_number'),''),\n"
    "    nullIf(JSONExtractString(initial_agent_variables,'account_number'),''),\n"
    "    nullIf(JSONExtractString(initial_agent_variables,'contract_number'),'')\n"
    ")"
)


# ── Card definitions (SQL uses {base_where} and {unique_lan} as
#    format placeholders; {lender} is replaced with org_id) ───────────

SUMMARY_CARDS: list[dict[str, Any]] = [
    {
        "name": "{lender} Total Attempts",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 0, "col": 0,
        "sql": (
            "SELECT count() AS total_attempts\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}"
        ),
    },
    {
        "name": "{lender} Total Connects",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 0, "col": 6,
        "sql": (
            "SELECT count() AS total_connects\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}\n"
            "  AND interaction_id != 'NO_INTERACTION_ID'"
        ),
    },
    {
        "name": "{lender} Connectivity %",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 0, "col": 12,
        "sql": (
            "SELECT ROUND(countIf(interaction_id != 'NO_INTERACTION_ID') * 100.0 / count(), 2)"
            " AS connectivity_pct\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}"
        ),
    },
    {
        "name": "{lender} Avg Call Duration (sec)",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 0, "col": 18,
        "sql": (
            "SELECT ROUND(AVG(COALESCE(final_duration, audio_duration)), 1) AS avg_duration_sec\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}\n"
            "  AND interaction_id != 'NO_INTERACTION_ID'"
        ),
    },
    {
        "name": "{lender} Unique Attempts",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 3, "col": 0,
        "sql": (
            "SELECT COUNT(DISTINCT {unique_lan}) AS unique_lans_attempted\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}"
        ),
    },
    {
        "name": "{lender} Unique Connectivity",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 3, "col": 6,
        "sql": (
            "SELECT COUNT(DISTINCT {unique_lan}) AS unique_lans_connected\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}\n"
            "  AND interaction_id != 'NO_INTERACTION_ID'"
        ),
    },
    {
        "name": "{lender} Total Duration (min)",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 3, "col": 12,
        "sql": (
            "SELECT ROUND(SUM(COALESCE(final_duration, audio_duration)) / 60.0, 1)"
            " AS total_duration_min\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}\n"
            "  AND interaction_id != 'NO_INTERACTION_ID'"
        ),
    },
    {
        "name": "{lender} Total Billable Minutes",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 3, "col": 18,
        "sql": (
            "SELECT ROUND(SUM(CEIL(COALESCE(final_duration, audio_duration) / 60.0)), 0)"
            " AS billable_minutes\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}\n"
            "  AND interaction_id != 'NO_INTERACTION_ID'\n"
            "  AND channel_type IN ('v2v')\n"
            "  AND channel_direction != 'default'"
        ),
    },
    {
        "name": "{lender} Key Message Delivered %",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 6, "col": 0,
        "sql": (
            "SELECT ROUND(\n"
            "  COUNTIf(JSONExtractString(final_agent_variables,'agent_variables',"
            "'key_info_delivered') = 'True')\n"
            "  * 100.0 / nullIf(COUNTIf(interaction_id != 'NO_INTERACTION_ID'), 0), 2\n"
            ") AS key_delivered_pct\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}"
        ),
    },
    {
        "name": "{lender} Engagement % (>15s)",
        "display": "scalar",
        "size_x": 6, "size_y": 3, "row": 6, "col": 6,
        "sql": (
            "SELECT ROUND(\n"
            "  COUNTIf(COALESCE(final_duration, audio_duration) > 15"
            " AND interaction_id != 'NO_INTERACTION_ID')\n"
            "  * 100.0 / nullIf(COUNTIf(interaction_id != 'NO_INTERACTION_ID'), 0), 2\n"
            ") AS engagement_pct\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}"
        ),
    },
    {
        "name": "{lender} Disposition Distribution",
        "display": "table",
        "size_x": 12, "size_y": 8, "row": 9, "col": 0,
        "sql": (
            "SELECT\n"
            "  JSONExtractString(final_agent_variables,'agent_variables','final_disposition')"
            " AS disposition,\n"
            "  count() AS call_count,\n"
            "  ROUND(count() * 100.0 / sum(count()) OVER (), 2) AS pct\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}\n"
            "  AND interaction_id != 'NO_INTERACTION_ID'\n"
            "GROUP BY disposition\n"
            "ORDER BY call_count DESC"
        ),
    },
    {
        "name": "{lender} Messages Distribution",
        "display": "table",
        "size_x": 12, "size_y": 8, "row": 9, "col": 12,
        "sql": (
            "SELECT\n"
            "  num_messages,\n"
            "  count() AS call_count,\n"
            "  ROUND(count() * 100.0 / sum(count()) OVER (), 2) AS pct\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}\n"
            "  AND interaction_id != 'NO_INTERACTION_ID'\n"
            "GROUP BY num_messages\n"
            "ORDER BY num_messages"
        ),
    },
    {
        "name": "{lender} Hourly Connectivity",
        "display": "combo",
        "size_x": 24, "size_y": 6, "row": 17, "col": 0,
        "sql": (
            "SELECT\n"
            "  toHour(toTimeZone(effective_datetime, 'Asia/Kolkata')) AS hour_of_day,\n"
            "  count() AS total_calls,\n"
            "  countIf(interaction_id != 'NO_INTERACTION_ID') AS connects,\n"
            "  ROUND(countIf(interaction_id != 'NO_INTERACTION_ID') * 100.0 / count(), 2)"
            " AS connect_pct\n"
            "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            "{base_where}\n"
            "GROUP BY hour_of_day\n"
            "ORDER BY hour_of_day"
        ),
    },
]

_DAY_WISE_SQL = (
    "SELECT\n"
    "  toDate(toTimeZone(effective_datetime, 'Asia/Kolkata')) AS call_date,\n"
    "  count() AS attempts,\n"
    "  COUNT(DISTINCT {unique_lan}) AS unique_attempts,\n"
    "  countIf(interaction_id != 'NO_INTERACTION_ID') AS connects,\n"
    "  ROUND(countIf(interaction_id != 'NO_INTERACTION_ID') * 100.0 / count(), 2)"
    " AS connectivity_pct\n"
    "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
    "{base_where}\n"
    "GROUP BY call_date ORDER BY call_date"
)

_HOUR_WISE_SQL = (
    "SELECT\n"
    "  toDate(toTimeZone(effective_datetime, 'Asia/Kolkata')) AS call_date,\n"
    "  toHour(toTimeZone(effective_datetime, 'Asia/Kolkata')) AS call_hour,\n"
    "  count() AS attempts,\n"
    "  COUNT(DISTINCT {unique_lan}) AS unique_attempts,\n"
    "  countIf(interaction_id != 'NO_INTERACTION_ID') AS connects,\n"
    "  ROUND(countIf(interaction_id != 'NO_INTERACTION_ID') * 100.0 / count(), 2)"
    " AS connectivity_pct\n"
    "FROM `sarvam-app-analytics-db`.EngagementFacts\n"
    "{base_where}\n"
    "GROUP BY call_date, call_hour ORDER BY call_date, call_hour"
)


# ── Builder ───────────────────────────────────────────────────────────


class StandardDashboardBuilder:
    """Builds a fully-wired standard collections dashboard with three tabs."""

    def __init__(
        self,
        client: Any,
        manager: Any,
        *,
        base_url: str,
    ) -> None:
        self._client = client
        self._manager = manager
        self._base_url = base_url.rstrip("/")

    # ── helpers ───────────────────────────────────────────────────────

    async def _detect_unique_field(
        self,
        org_id: str,
        app_id: str,
        database_id: int,
    ) -> str:
        """Sample EngagementFacts to find the LAN/account field with the most
        distinct non-empty values over the last 7 days.

        Returns a ClickHouse expression like:
            JSONExtractString(initial_agent_variables, 'loan_number')

        Falls back to the multi-field COALESCE (_UNIQUE_LAN) if detection
        fails or every candidate has zero distinct values.
        """
        # Build one countDistinctIf() per candidate, in _LAN_CANDIDATES order.
        selects = ", ".join(
            f"countDistinctIf("
            f"JSONExtractString(initial_agent_variables,'{f}'), "
            f"JSONExtractString(initial_agent_variables,'{f}') != '') AS c{i}"
            for i, f in enumerate(_LAN_CANDIDATES)
        )
        app_filter = f"AND app_id ILIKE '%{app_id}%'" if app_id else ""
        sql = (
            f"SELECT {selects}\n"
            f"FROM `sarvam-app-analytics-db`.EngagementFacts\n"
            f"WHERE org_id = '{org_id}' {app_filter}\n"
            f"  AND is_debug_call = 0 AND is_deleted = 0\n"
            f"  AND effective_datetime >= toDateTime(today() - 7, 'Asia/Kolkata')\n"
            f"LIMIT 10000"
        )
        try:
            result = await self._client.run_native(database_id, sql)
            rows = result.get("data", {}).get("rows", [])
            if rows:
                best_idx, best_count = 0, 0
                for i, val in enumerate(rows[0]):
                    count = int(val or 0)
                    if count > best_count:
                        best_count = count
                        best_idx = i
                if best_count > 0:
                    best_field = _LAN_CANDIDATES[best_idx]
                    log.info(
                        "template.unique_field_detected",
                        field=best_field,
                        distinct_count=best_count,
                        org_id=org_id,
                    )
                    return (
                        f"JSONExtractString(initial_agent_variables, '{best_field}')"
                    )
        except Exception as exc:
            log.warning("template.unique_field_detection_failed", error=str(exc))

        log.info("template.unique_field_fallback_coalesce", org_id=org_id)
        return _UNIQUE_LAN

    # ── public API ────────────────────────────────────────────────────

    async def build(
        self,
        *,
        name: str,
        org_id: str,
        app_id: str,
        database_id: int,
        origin: dict[str, Any],
        description: str | None = None,
        custom_cards: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Build and return the standard dashboard.

        Card placement uses a two-attempt strategy:
          A) PUT /api/dashboard/:id/cards  — Metabase v49+  (bulk, one call)
          B) POST /api/dashboard/:id/cards — Metabase <v49  (one card at a time)

        Tabs are NOT created — all cards live on a single flat dashboard so the
        layout works on every Metabase version.
        """
        from copilot.metabase.client import MetabaseError

        # 1. Dashboard-level date filter param IDs
        start_param_id = uuid.uuid4().hex[:8]
        end_param_id   = uuid.uuid4().hex[:8]

        dashboard_parameters = [
            {
                "id": start_param_id,
                "type": "date/single",
                "name": "Start Date",
                "slug": "start_date",
                "sectionId": "date",
            },
            {
                "id": end_param_id,
                "type": "date/single",
                "name": "End Date",
                "slug": "end_date",
                "sectionId": "date",
            },
        ]

        # 2. Base WHERE clause
        app_clause = f"\n  AND app_id ILIKE '%{app_id}%'" if app_id else ""
        base_where = (
            f"WHERE instance_id = 'default'\n"
            f"  AND org_id = '{org_id}'{app_clause}\n"
            f"  AND effective_datetime >= toDateTime({{{{start_date}}}}, 'Asia/Kolkata')\n"
            f"  AND effective_datetime < toDateTime({{{{end_date}}}}, 'Asia/Kolkata')\n"
            f"  AND is_debug_call = 0 AND is_deleted = 0"
        )

        # 3. Auto-detect unique LAN field from live data
        unique_lan = await self._detect_unique_field(org_id, app_id, database_id)
        log.info("standard_dashboard.unique_lan_expr", expr=unique_lan[:80])

        # 4. Create the dashboard shell
        dash = await self._manager.create_dashboard(
            name=name,
            description=description or f"Standard collections dashboard for {org_id}",
            origin=origin,
        )
        log.info("standard_dashboard.created", dashboard_id=dash.id, name=name)

        # 5. Set date-filter parameters
        await self._client.update_dashboard(dash.id, {"parameters": dashboard_parameters})

        # 6. Card template-tags (same for every card)
        date_params = [
            ParamSpec(name="start_date", display_name="Start Date", kind="date/single"),
            ParamSpec(name="end_date",   display_name="End Date",   kind="date/single"),
        ]
        template_tags, _ = build_template_tags_and_parameters(date_params)

        # 7. Create all Metabase cards (questions) and collect their placements.
        #    We queue every placement here, then attach them to the dashboard in
        #    one bulk operation to avoid per-card API calls.
        card_ids: list[int] = []
        # pending_dashcards: list of (card_id, row, col, size_x, size_y, param_mappings)
        pending: list[tuple[int, int, int, int, int, list]] = []

        # ── Summary cards (rows 0-22) ──────────────────────────────
        for spec in SUMMARY_CARDS:
            sql = spec["sql"].format(
                base_where=base_where, unique_lan=unique_lan, lender=org_id
            )
            card = await self._manager.create_card(
                name=spec["name"].format(lender=org_id),
                database_id=database_id,
                sql=sql,
                origin=origin,
                display=spec.get("display", "table"),
                parameters=date_params,
            )
            card_ids.append(card.id)
            pending.append((
                card.id,
                spec["row"], spec["col"], spec["size_x"], spec["size_y"],
                _param_mappings(card.id, template_tags, start_param_id, end_param_id),
            ))

        # ── Custom cards (appended after row 23) ──────────────────
        next_row = 24
        for cspec in (custom_cards or []):
            card = await self._manager.create_card(
                name=cspec["name"],
                database_id=database_id,
                sql=cspec.get("sql", ""),
                origin=origin,
                display=cspec.get("display", "table"),
                parameters=date_params,
            )
            card_ids.append(card.id)
            row = cspec.get("row", next_row)
            pending.append((
                card.id,
                row, cspec.get("col", 0), cspec.get("size_x", 12), cspec.get("size_y", 6),
                _param_mappings(card.id, template_tags, start_param_id, end_param_id),
            ))
            next_row = row + cspec.get("size_y", 6)

        # ── Day Wise (below summary / custom cards) ───────────────
        day_sql = _DAY_WISE_SQL.format(base_where=base_where, unique_lan=unique_lan)
        day_card = await self._manager.create_card(
            name=f"{org_id} Day Wise",
            database_id=database_id, sql=day_sql, origin=origin,
            display="table", parameters=date_params,
        )
        card_ids.append(day_card.id)
        pending.append((
            day_card.id, next_row, 0, 24, 10,
            _param_mappings(day_card.id, template_tags, start_param_id, end_param_id),
        ))

        # ── Hour Wise (below Day Wise) ────────────────────────────
        hour_sql = _HOUR_WISE_SQL.format(base_where=base_where, unique_lan=unique_lan)
        hour_card = await self._manager.create_card(
            name=f"{org_id} Hour Wise",
            database_id=database_id, sql=hour_sql, origin=origin,
            display="table", parameters=date_params,
        )
        card_ids.append(hour_card.id)
        pending.append((
            hour_card.id, next_row + 11, 0, 24, 12,
            _param_mappings(hour_card.id, template_tags, start_param_id, end_param_id),
        ))

        # 8. Attach all cards to the dashboard.
        #    Try A (v49+ bulk PUT) first, fall back to B (per-card POST).
        dashcard_specs = [
            {
                "id": -(idx + 1),          # negative = new dashcard
                "card_id": cid,
                "row": row, "col": col,
                "size_x": sx, "size_y": sy,
                "series": [],
                "parameter_mappings": pm,
            }
            for idx, (cid, row, col, sx, sy, pm) in enumerate(pending)
        ]

        attached_via: str = "bulk_put"
        try:
            # Attempt A — v49+ bulk PUT
            await self._client.set_dashboard_cards_bulk(dash.id, dashcard_specs)
            log.info("standard_dashboard.cards_attached_bulk", count=len(dashcard_specs))
        except (MetabaseError, Exception) as bulk_exc:
            log.warning(
                "standard_dashboard.bulk_put_failed",
                error=str(bulk_exc), fallback="per_card_post"
            )
            # Attempt B — pre-v49 individual POST
            attached_via = "per_card_post"
            for cid, row, col, sx, sy, pm in pending:
                payload: dict[str, Any] = {
                    "cardId": cid,
                    "row": row, "col": col,
                    "size_x": sx, "size_y": sy,
                    "parameter_mappings": pm,
                }
                try:
                    await self._client.add_card_to_dashboard(dash.id, payload)
                except Exception as post_exc:
                    log.error(
                        "standard_dashboard.card_attach_failed",
                        card_id=cid, error=str(post_exc)
                    )

        log.info(
            "standard_dashboard.complete",
            dashboard_id=dash.id,
            card_count=len(card_ids),
            attached_via=attached_via,
        )
        return {
            "dashboard_id": dash.id,
            "url": f"{self._base_url}/dashboard/{dash.id}",
            "card_ids": card_ids,
            "layout": "single_page",
            "attached_via": attached_via,
        }


# ── helpers ───────────────────────────────────────────────────────────


def _param_mappings(
    card_id: int,
    template_tags: dict[str, Any],
    start_param_id: str,
    end_param_id: str,
) -> list[dict[str, Any]]:
    """Return parameter_mappings linking the two dashboard filters to this card."""
    return [
        {
            "parameter_id": start_param_id,
            "card_id": card_id,
            "target": ["variable", ["template-tag", "start_date"]],
        },
        {
            "parameter_id": end_param_id,
            "card_id": card_id,
            "target": ["variable", ["template-tag", "end_date"]],
        },
    ]
