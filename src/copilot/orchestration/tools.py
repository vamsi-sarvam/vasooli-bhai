"""Built-in tools exposed to the Claude orchestrator.

Each tool is async, side-effect-aware, and routed through the right safety
chokepoint. The orchestrator is the only caller.

Tool families
-------------
- Metabase read       : metabase_search, metabase_get_card, metabase_run_card,
                        metabase_run_sql
- Metabase card write : metabase_create_card, metabase_update_card
- Metabase dashboard  : metabase_create_dashboard, metabase_update_dashboard,
                        metabase_add_card_to_dashboard
- Metabase alerts     : metabase_create_alert
- Subscriptions       : metabase_create_subscription   (Metabase Pulse)
- Copilot schedules   : copilot_schedule_report, copilot_list_schedules,
                        copilot_pause_schedule, copilot_resume_schedule,
                        copilot_cancel_schedule
- Memory              : memory_recall, memory_save_kpi
- Registry            : registry_list
- Diagnostics         : copilot_read_logs
"""

from __future__ import annotations

import asyncio
from typing import Any, TYPE_CHECKING

from copilot.analytics import rca as rca_mod
from copilot.config import SafetySettings
from copilot.databases.safety import SqlGuard
from copilot.logging_config import get_logger
from copilot.metabase.scope import ScopeGuard
from copilot.orchestration.tool_registry import ToolRegistry

log = get_logger(__name__)

if TYPE_CHECKING:
    from copilot.memory.store import InMemoryStore
    from copilot.metabase.client import MetabaseClient
    from copilot.metabase.dashboards import DashboardManager
    from copilot.metabase.registry import ArtifactRegistry
    from copilot.scheduling import ScheduleStore
    from copilot.slack.uploader import SlackUploader


def register_builtin_tools(
    reg: ToolRegistry,
    *,
    metabase: "MetabaseClient | None",
    dashboards: "DashboardManager | None",
    registry: "ArtifactRegistry",
    memory: "InMemoryStore",
    safety: SafetySettings,
    schedule_store: "ScheduleStore | None" = None,
    slack_uploader: "SlackUploader | None" = None,
    slack_web_client: Any = None,
    scope: "ScopeGuard | None" = None,
    agent_slug: str = "vasooli_bhai",
    email_settings: Any = None,
) -> None:
    guard = SqlGuard(safety)

    if metabase is not None:
        _register_metabase_read(reg, metabase, guard, scope)
        if dashboards is not None:
            _register_metabase_write(reg, dashboards, slack_client=slack_web_client)
            _register_alerts_and_subscriptions(reg, dashboards)
        _register_hard_delete(reg, metabase, registry)
        if slack_uploader is not None and slack_uploader.available:
            _register_chart_upload(reg, metabase, slack_uploader, slack_web_client)
        _register_export(reg, metabase, slack_uploader, slack_web_client)

    _register_email(reg, email_settings)

    if schedule_store is not None:
        _register_schedules(reg, schedule_store)

    if slack_web_client is not None:
        _register_slack_read(reg, slack_web_client)

    _register_rca(reg)
    _register_memory(reg, memory)
    _register_registry(reg, registry)
    _register_diagnostics(reg, agent_slug)


# ── Metabase read ─────────────────────────────────────────────────────


def _register_metabase_read(
    reg: ToolRegistry,
    metabase: "MetabaseClient",
    guard: SqlGuard,
    scope: "ScopeGuard | None",
) -> None:
    async def metabase_search(args: dict[str, Any]) -> Any:
        return await metabase.search(
            query=args.get("query"),
            models=args.get("models"),
            limit=int(args.get("limit", 25)),
        )

    reg.register(
        name="metabase_search",
        description=(
            "Search Metabase by name/description across cards, dashboards, collections, tables. "
            "ALWAYS call this first when asked an analytics question — reuse existing cards "
            "before authoring new SQL."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "query": {"type": "string"},
                "models": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": ["card", "dashboard", "collection", "table", "dataset"],
                    },
                },
                "limit": {"type": "integer", "default": 25, "maximum": 50},
            },
            "required": ["query"],
        },
        fn=metabase_search,
    )

    async def metabase_get_dashboard(args: dict[str, Any]) -> Any:
        dashboard_id = int(args["dashboard_id"])
        dash = await metabase.get_dashboard(dashboard_id)
        base_url = str(metabase._settings.base_url).rstrip("/")
        # Fetch card metadata for every dashcard that has a saved card_id.
        cards = []
        for dc in dash.dashcards:
            if dc.card_id is None:
                continue
            try:
                card = await metabase.get_card(dc.card_id)
                cards.append({
                    "card_id": card.id,
                    "name": card.name,
                    "description": card.description,
                    "database_id": card.database_id,
                    "url": f"{base_url}/card/{card.id}",
                    "has_sql": bool(
                        card.dataset_query
                        and card.dataset_query.get("type") == "native"
                    ),
                })
            except Exception:
                cards.append({"card_id": dc.card_id, "error": "could not fetch"})
        return {
            "dashboard_id": dash.id,
            "name": dash.name,
            "description": dash.description,
            "url": f"{base_url}/dashboard/{dash.id}",
            "card_count": len(cards),
            "cards": cards,
        }

    reg.register(
        name="metabase_get_dashboard",
        description=(
            "Fetch a Metabase dashboard by ID and return its full card list "
            "(name, card_id, URL, has_sql for each card). "
            "Use this when asked to 'query info on a dashboard', 'show what's in a dashboard', "
            "or before running dashboard cards. "
            "After getting the card list, use metabase_run_card to execute individual cards "
            "and retrieve their actual data."
        ),
        input_schema={
            "type": "object",
            "properties": {"dashboard_id": {"type": "integer"}},
            "required": ["dashboard_id"],
        },
        fn=metabase_get_dashboard,
    )

    async def metabase_get_card(args: dict[str, Any]) -> Any:
        card = await metabase.get_card(int(args["card_id"]))
        return card.model_dump()

    reg.register(
        name="metabase_get_card",
        description="Fetch a Metabase card by id, including its dataset_query (SQL).",
        input_schema={
            "type": "object",
            "properties": {"card_id": {"type": "integer"}},
            "required": ["card_id"],
        },
        fn=metabase_get_card,
    )

    async def metabase_run_card(args: dict[str, Any]) -> Any:
        return await metabase.run_card(
            int(args["card_id"]),
            parameters=args.get("parameters"),
        )

    reg.register(
        name="metabase_run_card",
        description=(
            "Execute an existing saved Metabase card and return its result rows. "
            "Prefer this over `metabase_run_sql` when an existing card already answers the question."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "card_id": {"type": "integer"},
                "parameters": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["card_id"],
        },
        fn=metabase_run_card,
    )

    async def metabase_run_sql(args: dict[str, Any]) -> Any:
        db_id = int(args["database_id"])
        if scope is not None:
            scope.assert_queryable_database(db_id)
        sql = guard.validate(args["sql"])
        return await metabase.run_native(db_id, sql, parameters=args.get("parameters"))

    reg.register(
        name="metabase_run_sql",
        description=(
            "Run a read-only SQL query against a Metabase database. DDL/DML is rejected by the "
            "safety layer. Use ONLY when no existing card fits the question."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "database_id": {"type": "integer"},
                "sql": {"type": "string"},
                "parameters": {"type": "array", "items": {"type": "object"}},
            },
            "required": ["database_id", "sql"],
        },
        fn=metabase_run_sql,
    )


# ── Metabase write: cards + dashboards ────────────────────────────────


def _register_metabase_write(
    reg: ToolRegistry,
    dashboards: "DashboardManager",
    *,
    slack_client: Any = None,
) -> None:
    from copilot.metabase.parameters import spec_from_dict

    async def metabase_create_card(args: dict[str, Any]) -> Any:
        raw_params = args.get("parameters") or []
        parsed = [spec_from_dict(p) for p in raw_params] if raw_params else None
        card = await dashboards.create_card(
            name=args["name"],
            database_id=int(args["database_id"]),
            sql=args["sql"],
            origin=args.get("origin", {}),
            display=args.get("display", "table"),
            visualization_settings=args.get("visualization_settings"),
            collection_id=args.get("collection_id"),
            parameters=parsed,
        )
        return card.model_dump()

    reg.register(
        name="metabase_create_card",
        description=(
            "Create a new Metabase card (question) in the bot's sandbox collection "
            "(collections-test / 418 by default — DO NOT override unless promoting). "
            "Stamps the Slack origin into the description. "
            "NAME cards clearly: '<Lender> — <Metric> — <Time grain>', e.g. "
            "'Axis Bank — Billable Minutes MoM' or 'IDFC — PTP Rate Last 90 Days'. "
            "NEVER prefix with user IDs, '[copilot:...]', or 'Dynamic'. "
            "\n\nParameters (filters / variables) — if the user mentions a filter, "
            "ADD it via `parameters`. Each parameter has `name` (the SQL variable name "
            "used as `{{name}}`), `display_name` (label shown in UI), and `kind`:\n"
            "  - `date/single`   : single calendar picker\n"
            "  - `date/range`    : start + end calendar\n"
            "  - `date/relative` : 'last 7 days' / 'this month' free-text\n"
            "  - `text/=`        : exact text match\n"
            "  - `text/contains` : substring match\n"
            "  - `dropdown/static` : fixed value list — supply `values: [...]`\n"
            "  - `dropdown/field`  : dropdown sourced from a Metabase field — supply "
            "                       `field_ref: {field_id: N}`\n"
            "Optional per-parameter: `required` (bool), `default` (string)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "database_id": {"type": "integer"},
                "sql": {
                    "type": "string",
                    "description": "Native SQL. Reference parameters as {{var_name}}.",
                },
                "display": {
                    "type": "string",
                    "default": "table",
                    "description": "Metabase visualisation: table | line | bar | pie | scalar | row | area | combo | …",
                },
                "collection_id": {
                    "type": "integer",
                    "description": "Override default. Should be omitted in 99% of cases — defaults to 418 (collections-test).",
                },
                "visualization_settings": {"type": "object"},
                "parameters": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "display_name": {"type": "string"},
                            "kind": {
                                "type": "string",
                                "enum": [
                                    "date/single",
                                    "date/range",
                                    "date/relative",
                                    "text/=",
                                    "text/contains",
                                    "dropdown/static",
                                    "dropdown/field",
                                ],
                            },
                            "required": {"type": "boolean"},
                            "default": {"type": "string"},
                            "values": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Only for dropdown/static.",
                            },
                            "field_ref": {
                                "type": "object",
                                "description": "Only for dropdown/field — pass {field_id: N}.",
                            },
                        },
                        "required": ["name", "kind"],
                    },
                },
                "origin": {"type": "object"},
            },
            "required": ["name", "database_id", "sql"],
        },
        fn=metabase_create_card,
    )

    async def metabase_move_card(args: dict[str, Any]) -> Any:
        card = await dashboards.move_card(
            card_id=int(args["card_id"]),
            target_collection_id=int(args["target_collection_id"]),
        )
        return card.model_dump()

    reg.register(
        name="metabase_move_card",
        description=(
            "Move an existing Metabase card to a different collection. Subject to "
            "the write-scope allowlist. Use sparingly — orphans should normally be "
            "PROMOTED via duplicate_dashboard instead of moved."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "card_id": {"type": "integer"},
                "target_collection_id": {"type": "integer"},
            },
            "required": ["card_id", "target_collection_id"],
        },
        fn=metabase_move_card,
    )

    async def metabase_move_dashboard(args: dict[str, Any]) -> Any:
        dash = await dashboards.move_dashboard(
            dashboard_id=int(args["dashboard_id"]),
            target_collection_id=int(args["target_collection_id"]),
        )
        return dash.model_dump()

    reg.register(
        name="metabase_move_dashboard",
        description=(
            "Move an existing Metabase dashboard to a different collection. "
            "Subject to write-scope. Prefer `metabase_duplicate_dashboard` (which "
            "leaves the sandbox copy in place) over moving."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "dashboard_id": {"type": "integer"},
                "target_collection_id": {"type": "integer"},
            },
            "required": ["dashboard_id", "target_collection_id"],
        },
        fn=metabase_move_dashboard,
    )

    async def metabase_audit_orphans(args: dict[str, Any]) -> Any:
        expected = int(args.get("expected_collection_id", 418))
        return await dashboards.audit_orphans(expected_collection_id=expected)

    reg.register(
        name="metabase_audit_orphans",
        description=(
            "Scan the artifact registry. For every card/dashboard the bot created "
            "(excluding intentional promotion duplicates), fetch its current "
            "collection_id from Metabase and report whether it has drifted away "
            "from `expected_collection_id` (default 418). Returns three lists: "
            "`in_place`, `drift`, `missing`. Call this if the user asks 'are any "
            "of my generated cards in the wrong place?'."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "expected_collection_id": {"type": "integer", "default": 418},
            },
        },
        fn=metabase_audit_orphans,
    )

    async def metabase_update_card(args: dict[str, Any]) -> Any:
        card = await dashboards.update_card(
            int(args["card_id"]),
            patch=args["patch"],
            origin=args.get("origin"),
        )
        return card.model_dump()

    reg.register(
        name="metabase_update_card",
        description=(
            "Patch a Metabase card. `patch` is a partial card payload — any subset of "
            "name, description, dataset_query, display, visualization_settings, collection_id."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "card_id": {"type": "integer"},
                "patch": {"type": "object"},
                "origin": {"type": "object"},
            },
            "required": ["card_id", "patch"],
        },
        fn=metabase_update_card,
    )

    async def metabase_create_dashboard(args: dict[str, Any]) -> Any:
        dash = await dashboards.create_dashboard(
            name=args["name"],
            description=args.get("description"),
            origin=args.get("origin", {}),
            collection_id=args.get("collection_id"),
        )
        return dash.model_dump()

    reg.register(
        name="metabase_create_dashboard",
        description=(
            "Create a new Metabase dashboard. Registered with Slack origin. "
            "NAME dashboards clearly: '<Lender> — <Topic>' or '<Topic> Dashboard', "
            "e.g. 'Axis Bank — Collections Overview' or 'IDFC Billable Minutes'. "
            "NEVER prefix with user IDs or '[copilot:...]'."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "description": {"type": "string"},
                "collection_id": {"type": "integer"},
                "origin": {"type": "object"},
            },
            "required": ["name"],
        },
        fn=metabase_create_dashboard,
    )

    async def metabase_update_dashboard(args: dict[str, Any]) -> Any:
        dash = await dashboards.update_dashboard(
            int(args["dashboard_id"]),
            patch=args["patch"],
        )
        return dash.model_dump()

    reg.register(
        name="metabase_update_dashboard",
        description=(
            "Patch a Metabase dashboard. `patch` is a partial payload — name, description, "
            "parameters, tabs, collection_id, etc."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "dashboard_id": {"type": "integer"},
                "patch": {"type": "object"},
            },
            "required": ["dashboard_id", "patch"],
        },
        fn=metabase_update_dashboard,
    )

    async def metabase_duplicate_dashboard(args: dict[str, Any]) -> Any:
        dup = await dashboards.duplicate_dashboard(
            source_dashboard_id=int(args["source_dashboard_id"]),
            target_collection_id=int(args["target_collection_id"]),
            origin=args.get("origin", {}),
            name=args.get("name"),
            description=args.get("description"),
            is_deep_copy=bool(args.get("is_deep_copy", True)),
        )
        return dup.model_dump()

    reg.register(
        name="metabase_duplicate_dashboard",
        description=(
            "Duplicate an existing Metabase dashboard into a different collection. "
            "Use this for the stage-and-promote workflow: ALWAYS build new dashboards "
            "in the default collection first (collections-test / 418), then call this "
            "tool with the user's requested `target_collection_id` to promote a copy. "
            "The original stays in collections-test as the canonical sandbox version; "
            "the duplicate is what the team uses. `is_deep_copy=True` (default) also "
            "copies the cards on the dashboard."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "source_dashboard_id": {
                    "type": "integer",
                    "description": "Dashboard id in the sandbox (typically 418/collections-test).",
                },
                "target_collection_id": {
                    "type": "integer",
                    "description": "Where the duplicate should live (must be in write allowlist).",
                },
                "name": {"type": "string", "description": "Override name on the duplicate (optional)."},
                "description": {"type": "string"},
                "is_deep_copy": {"type": "boolean", "default": True},
                "origin": {"type": "object"},
            },
            "required": ["source_dashboard_id", "target_collection_id"],
        },
        fn=metabase_duplicate_dashboard,
    )

    async def metabase_add_card_to_dashboard(args: dict[str, Any]) -> Any:
        return await dashboards.add_card_to_dashboard(
            dashboard_id=int(args["dashboard_id"]),
            card_id=int(args["card_id"]),
            size_x=int(args.get("size_x", 6)),
            size_y=int(args.get("size_y", 4)),
            row=int(args.get("row", 0)),
            col=int(args.get("col", 0)),
            dashboard_tab_id=args.get("dashboard_tab_id"),
            parameter_mappings=args.get("parameter_mappings"),
        )

    reg.register(
        name="metabase_add_card_to_dashboard",
        description="Attach an existing card to an existing dashboard.",
        input_schema={
            "type": "object",
            "properties": {
                "dashboard_id": {"type": "integer"},
                "card_id": {"type": "integer"},
                "size_x": {"type": "integer", "default": 6},
                "size_y": {"type": "integer", "default": 4},
                "row": {"type": "integer", "default": 0},
                "col": {"type": "integer", "default": 0},
                "dashboard_tab_id": {
                    "type": "integer",
                    "description": "Optional tab ID to place the card in.",
                },
                "parameter_mappings": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Optional list of parameter→template-tag mappings.",
                },
            },
            "required": ["dashboard_id", "card_id"],
        },
        fn=metabase_add_card_to_dashboard,
    )

    async def metabase_create_standard_dashboard(args: dict[str, Any]) -> Any:
        from copilot.slack.context import current as current_slack_ctx

        result = await dashboards.build_standard_dashboard(
            name=args["name"],
            org_id=args["org_id"],
            app_id=args.get("app_id", ""),
            database_id=int(args.get("database_id", 13)),
            origin=args.get("origin", {}),
            description=args.get("description"),
            custom_cards=args.get("custom_cards"),
        )

        dash_url = result.get("url", "")
        dash_name = args["name"]

        # Post the primary link directly to Slack so it's immediately clickable.
        if slack_client is not None and dash_url:
            ctx = current_slack_ctx()
            if ctx is not None:
                try:
                    await slack_client.chat_postMessage(
                        channel=ctx.channel_id,
                        thread_ts=ctx.thread_ts,
                        text=f"✅ Dashboard built: <{dash_url}|{dash_name}>",
                        mrkdwn=True,
                    )
                except Exception as exc:
                    log.warning("standard_dashboard.slack_post_failed", error=str(exc))

        # Optional: duplicate into a target collection and share the promoted link.
        promote_to = args.get("promote_to_collection_id")
        if promote_to is not None:
            dash_id = result["dashboard_id"]
            try:
                dup = await dashboards.duplicate_dashboard(
                    source_dashboard_id=dash_id,
                    target_collection_id=int(promote_to),
                    origin=args.get("origin", {}),
                    is_deep_copy=True,
                )
                # Derive the promoted URL from the base URL + new dashboard id.
                base = dash_url.rsplit("/", 1)[0]
                promoted_url = f"{base}/{dup.id}"
                result["promoted_dashboard_id"] = dup.id
                result["promoted_url"] = promoted_url

                if slack_client is not None:
                    ctx = current_slack_ctx()
                    if ctx is not None:
                        try:
                            await slack_client.chat_postMessage(
                                channel=ctx.channel_id,
                                thread_ts=ctx.thread_ts,
                                text=(
                                    f"📌 Promoted to collection {promote_to}: "
                                    f"<{promoted_url}|{dash_name} (collection copy)>"
                                ),
                                mrkdwn=True,
                            )
                        except Exception as pexc:
                            log.warning(
                                "standard_dashboard.promote_slack_post_failed",
                                error=str(pexc),
                            )
            except Exception as exc:
                result["promote_error"] = str(exc)
                log.warning("standard_dashboard.promote_failed", error=str(exc))

        return result

    reg.register(
        name="metabase_create_standard_dashboard",
        description=(
            "Build a fully-wired standard collections dashboard with three tabs "
            "(Summary, Day Wise, Hour Wise) for a given lender. "
            "Auto-detects the unique LAN/account identifier field from live data. "
            "Creates 15 pre-built cards with date-range filter parameters wired as "
            "dashboard filters. Posts the clickable dashboard link to Slack immediately "
            "after creation. If `promote_to_collection_id` is given, also duplicates "
            "the dashboard into that collection and posts the promoted link.\n\n"
            "Required: `name` (dashboard title) and `org_id` (lender/org identifier).\n"
            "Optional: `app_id` (partial match filter), `database_id` (default 13), "
            "`description`, `custom_cards` (list of extra card specs for Tab 1), "
            "`promote_to_collection_id` (collection to copy the finished dashboard into)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Dashboard name, e.g. 'IDFC Collections Overview'",
                },
                "org_id": {
                    "type": "string",
                    "description": "Lender / org identifier baked into WHERE clause",
                },
                "app_id": {
                    "type": "string",
                    "description": "App ID substring filter (ILIKE). Defaults to empty (all apps).",
                },
                "database_id": {
                    "type": "integer",
                    "default": 13,
                    "description": "Metabase database ID. Defaults to 13 (sarvam-app-analytics-db).",
                },
                "description": {"type": "string"},
                "custom_cards": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "sql": {"type": "string"},
                            "display": {"type": "string"},
                            "size_x": {"type": "integer"},
                            "size_y": {"type": "integer"},
                            "row": {"type": "integer"},
                            "col": {"type": "integer"},
                        },
                        "required": ["name", "sql"],
                    },
                    "description": "Extra cards appended to Tab 1 (Summary) after the standard 13.",
                },
                "promote_to_collection_id": {
                    "type": "integer",
                    "description": (
                        "If provided, duplicate the finished dashboard into this collection "
                        "and post the promoted link to Slack. Must be in the write allowlist."
                    ),
                },
                "origin": {"type": "object"},
            },
            "required": ["name", "org_id"],
        },
        fn=metabase_create_standard_dashboard,
    )

    async def metabase_email_report(args: dict[str, Any]) -> Any:
        emails: list[str] = args["emails"]
        card_ids: list[int] = [int(x) for x in (args.get("card_ids") or [])]
        dashboard_id: int | None = args.get("dashboard_id")
        subject: str = args.get("subject") or "Metabase Report"
        include_csv: bool = bool(args.get("include_csv", False))

        cards_payload = [
            {"id": cid, "include_csv": include_csv, "include_xls": False}
            for cid in card_ids
        ]
        channels_payload = [
            {
                "channel_type": "email",
                "recipients": [{"email": e} for e in emails],
                "enabled": True,
            }
        ]
        pulse_payload: dict[str, Any] = {
            "name": subject,
            "cards": cards_payload,
            "channels": channels_payload,
            "skip_if_empty": False,
        }
        if dashboard_id is not None:
            pulse_payload["dashboard_id"] = dashboard_id

        result = await dashboards._client.create_pulse(pulse_payload)
        pulse_id = int(result.get("id", 0))
        if not pulse_id:
            return {"error": "pulse creation returned no id", "raw": result}

        send_result = await dashboards._client.send_pulse_now(pulse_id)
        return {
            "pulse_id": pulse_id,
            "emails": emails,
            "sent": True,
            "send_result": send_result,
        }

    reg.register(
        name="metabase_email_report",
        description=(
            "Create a Metabase pulse and immediately send it as an email report. "
            "Pass `card_ids` and/or `dashboard_id` to specify what to include. "
            "Set `include_csv=true` to attach raw data as CSV. "
            "Required: `emails` (list of recipient addresses)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "emails": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "List of recipient email addresses.",
                },
                "card_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": "Card IDs to include in the report.",
                },
                "dashboard_id": {
                    "type": "integer",
                    "description": "Dashboard ID to include (optional).",
                },
                "subject": {
                    "type": "string",
                    "description": "Email subject / pulse name.",
                },
                "include_csv": {
                    "type": "boolean",
                    "default": False,
                    "description": "Attach raw CSV data to the email.",
                },
                "origin": {"type": "object"},
            },
            "required": ["emails"],
        },
        fn=metabase_email_report,
    )


# ── Alerts + subscriptions ────────────────────────────────────────────


def _register_alerts_and_subscriptions(
    reg: ToolRegistry,
    dashboards: "DashboardManager",
) -> None:
    async def metabase_create_alert(args: dict[str, Any]) -> Any:
        return await dashboards.create_alert(
            card_id=int(args["card_id"]),
            origin=args.get("origin", {}),
            alert_condition=args.get("alert_condition", "goal"),
            alert_above_goal=bool(args.get("alert_above_goal", False)),
            alert_first_only=bool(args.get("alert_first_only", False)),
            channels=args.get("channels"),
        )

    reg.register(
        name="metabase_create_alert",
        description=(
            "Create a Metabase alert on an existing card. Fires when the card's result "
            "crosses the configured goal/threshold. Channels follow Metabase's pulse-channel "
            "schema; if omitted, the alert is created without channels and must be configured "
            "in Metabase UI."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "card_id": {"type": "integer"},
                "alert_condition": {"type": "string", "enum": ["goal", "rows"], "default": "goal"},
                "alert_above_goal": {"type": "boolean", "default": False},
                "alert_first_only": {"type": "boolean", "default": False},
                "channels": {"type": "array", "items": {"type": "object"}},
                "origin": {"type": "object"},
            },
            "required": ["card_id"],
        },
        fn=metabase_create_alert,
    )

    async def metabase_create_subscription(args: dict[str, Any]) -> Any:
        return await dashboards.create_subscription(
            name=args["name"],
            card_ids=[int(x) for x in args["card_ids"]],
            origin=args.get("origin", {}),
            schedule=args["schedule"],
            channels=args.get("channels"),
            collection_id=args.get("collection_id"),
        )

    reg.register(
        name="metabase_create_subscription",
        description=(
            "Create a Metabase subscription (Pulse) that delivers one or more cards to a "
            "channel on a schedule. Use this for Metabase-native scheduled delivery. For a "
            "freshly-analysed report on each fire (with commentary, not just the chart), use "
            "`copilot_schedule_report` instead."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "card_ids": {"type": "array", "items": {"type": "integer"}},
                "schedule": {
                    "type": "object",
                    "properties": {
                        "schedule_type": {
                            "type": "string",
                            "enum": ["hourly", "daily", "weekly", "monthly"],
                        },
                        "schedule_day": {"type": "string"},
                        "schedule_hour": {"type": "integer"},
                    },
                },
                "channels": {"type": "array", "items": {"type": "object"}},
                "collection_id": {"type": "integer"},
                "origin": {"type": "object"},
            },
            "required": ["name", "card_ids", "schedule"],
        },
        fn=metabase_create_subscription,
    )


# ── CSV export + Slack file upload ────────────────────────────────────


def _register_export(
    reg: ToolRegistry,
    metabase: "MetabaseClient",
    slack_uploader: Any,
    slack_web_client: Any,
) -> None:
    """Register export_card_csv — download card data as CSV, optionally post to Slack."""

    async def export_card_csv(args: dict[str, Any]) -> Any:
        from copilot.slack.context import current as current_slack_ctx

        card_id: int = int(args["card_id"])
        fmt: str = args.get("format", "csv").lower()  # "csv" or "xlsx"
        filename: str = args.get("filename") or f"card_{card_id}.{fmt}"
        post_to_slack: bool = bool(args.get("post_to_slack", True))

        try:
            raw_bytes: bytes = await metabase.export_card_data(card_id, fmt=fmt)
        except Exception as exc:
            return {"error": f"Export failed: {exc}"}

        result: dict[str, Any] = {
            "card_id": card_id,
            "format": fmt,
            "filename": filename,
            "size_bytes": len(raw_bytes),
        }

        # Upload to Slack thread as a file if available
        if post_to_slack and slack_web_client is not None:
            ctx = current_slack_ctx()
            if ctx is not None:
                try:
                    await slack_web_client.files_upload_v2(
                        channel=ctx.channel_id,
                        thread_ts=ctx.thread_ts,
                        content=raw_bytes,
                        filename=filename,
                        title=filename,
                    )
                    result["slack_posted"] = True
                except Exception as exc:
                    log.warning("export_card_csv.slack_upload_failed", error=str(exc))
                    result["slack_error"] = str(exc)

        # Also return first 50 rows as parsed data for the model to summarise
        if fmt == "csv":
            import io
            import csv as csv_mod
            try:
                reader = csv_mod.DictReader(io.StringIO(raw_bytes.decode("utf-8", errors="replace")))
                rows = [row for _, row in zip(range(50), reader)]
                result["preview_rows"] = rows
                result["total_rows_preview"] = len(rows)
            except Exception:
                pass

        return result

    reg.register(
        name="export_card_csv",
        description=(
            "Export a Metabase card's query result as CSV (or XLSX) and upload it to "
            "the current Slack thread as a downloadable file. "
            "Also returns up to 50 preview rows so you can summarise the data. "
            "Use this when the user asks to 'download', 'export', or 'get the raw data' "
            "from a saved card."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "card_id": {
                    "type": "integer",
                    "description": "Metabase card (question) ID to export.",
                },
                "format": {
                    "type": "string",
                    "enum": ["csv", "xlsx"],
                    "default": "csv",
                    "description": "Export format — csv (default) or xlsx.",
                },
                "filename": {
                    "type": "string",
                    "description": "Optional filename override. Defaults to card_<id>.csv",
                },
                "post_to_slack": {
                    "type": "boolean",
                    "default": True,
                    "description": "Upload the file to the current Slack thread (default true).",
                },
            },
            "required": ["card_id"],
        },
        fn=export_card_csv,
    )


# ── Email delivery ─────────────────────────────────────────────────────


def _register_email(reg: ToolRegistry, email_settings: Any) -> None:
    """Register send_analysis_email — SMTP email with text body + charts + CSV data."""

    async def send_analysis_email(args: dict[str, Any]) -> Any:
        from copilot.email import send_report_email

        if email_settings is None or not email_settings.enabled:
            return {
                "error": (
                    "Email is not configured. "
                    "Set EMAIL_ENABLED=true and SMTP_HOST/SMTP_USER/SMTP_PASSWORD in .env"
                )
            }

        to: list[str] = args["to"]
        subject: str = args["subject"]
        body: str = args["body"]

        # Build chart PNGs from inline specs if provided
        chart_pngs: list[tuple[str, bytes]] = []
        for i, chart_spec in enumerate(args.get("charts") or []):
            try:
                from copilot.charting import render
                png = render(chart_spec)
                fname = chart_spec.get("title", f"chart_{i+1}").replace(" ", "_")[:40] + ".png"
                chart_pngs.append((fname, png))
            except Exception as exc:
                log.warning("send_analysis_email.chart_render_failed", idx=i, error=str(exc))

        # Fetch CSV data from Metabase cards if provided
        csv_attachments: list[tuple[str, bytes]] = []
        metabase_ref = args.get("_metabase")  # injected below via closure
        for card_id in args.get("export_card_ids") or []:
            try:
                if metabase_ref is not None:
                    csv_bytes = await metabase_ref.export_card_data(int(card_id), fmt="csv")
                    csv_attachments.append((f"card_{card_id}.csv", csv_bytes))
            except Exception as exc:
                log.warning("send_analysis_email.csv_export_failed", card_id=card_id, error=str(exc))

        return await send_report_email(
            settings=email_settings,
            to=to,
            subject=subject,
            body_text=body,
            chart_pngs=chart_pngs,
            csv_attachments=csv_attachments,
        )

    # Inject metabase client reference into the closure via a wrapper
    _metabase_ref = None  # will be set if metabase is registered (see _register_export)

    # We resolve metabase from the registry closure at call time instead
    async def send_analysis_email_with_metabase(args: dict[str, Any]) -> Any:
        return await send_analysis_email(args)

    reg.register(
        name="send_analysis_email",
        description=(
            "Send an analysis report by email to one or more recipients. "
            "Supports:\n"
            "  • Rich HTML email body (from the `body` markdown text)\n"
            "  • Inline chart images generated from `charts` specs (same format as generate_chart)\n"
            "  • CSV data attachments exported from Metabase card IDs in `export_card_ids`\n\n"
            "Use this when the user says 'email me', 'send to X@...', or 'share via mail'. "
            "Always compose a proper analysis body — don't just attach raw data without context."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "to": {
                    "type": "array",
                    "items": {"type": "string", "format": "email"},
                    "description": "Recipient email address(es).",
                },
                "subject": {
                    "type": "string",
                    "description": "Email subject line.",
                },
                "body": {
                    "type": "string",
                    "description": (
                        "Email body in markdown. Format it like the ANALYSIS REPORT FORMAT "
                        "in your system prompt — include headline metrics, section breakdowns, "
                        "and key observations. This becomes the HTML email body."
                    ),
                },
                "charts": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": (
                        "Optional list of chart specs (same format as generate_chart). "
                        "Each is rendered as a PNG and attached to the email."
                    ),
                },
                "export_card_ids": {
                    "type": "array",
                    "items": {"type": "integer"},
                    "description": (
                        "Optional Metabase card IDs whose data should be exported as "
                        "CSV and attached to the email."
                    ),
                },
            },
            "required": ["to", "subject", "body"],
        },
        fn=send_analysis_email_with_metabase,
    )


# ── Copilot schedules ─────────────────────────────────────────────────


def _register_schedules(reg: ToolRegistry, store: "ScheduleStore") -> None:
    from copilot.scheduling.scheduler import cron_from_cadence

    async def copilot_schedule_report(args: dict[str, Any]) -> Any:
        cron = cron_from_cadence(args["cadence"])
        job = await store.add(
            name=args["name"],
            cron=cron,
            payload={
                "prompt": args["prompt"],
                "channel": args["channel"],
                "thread_ts": args.get("thread_ts"),
                "user": args.get("user", "copilot-schedule"),
            },
            origin=args.get("origin", {}),
        )
        return {
            "job_id": job.id,
            "cron": job.cron,
            "next_fire_at": job.next_fire_at.isoformat() if job.next_fire_at else None,
        }

    reg.register(
        name="copilot_schedule_report",
        description=(
            "Schedule a freshly-analysed report. On each fire the copilot re-runs the prompt "
            "through its normal analytics pipeline and posts the answer to Slack. "
            "`cadence` may be one of {hourly, daily, weekly, biweekly, monthly} or a raw cron "
            "expression (5 fields)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "prompt": {"type": "string"},
                "cadence": {"type": "string"},
                "channel": {"type": "string"},
                "thread_ts": {"type": "string"},
                "user": {"type": "string"},
                "origin": {"type": "object"},
            },
            "required": ["name", "prompt", "cadence", "channel"],
        },
        fn=copilot_schedule_report,
    )

    async def copilot_list_schedules(args: dict[str, Any]) -> Any:
        jobs = await store.list_all()
        return [
            {
                "id": j.id,
                "name": j.name,
                "cron": j.cron,
                "status": j.status,
                "next_fire_at": j.next_fire_at.isoformat() if j.next_fire_at else None,
                "last_status": j.last_status,
            }
            for j in jobs
        ]

    reg.register(
        name="copilot_list_schedules",
        description="List all copilot scheduled reports.",
        input_schema={"type": "object", "properties": {}},
        fn=copilot_list_schedules,
    )

    async def copilot_pause_schedule(args: dict[str, Any]) -> Any:
        await store.pause(int(args["job_id"]))
        return {"paused": True}

    reg.register(
        name="copilot_pause_schedule",
        description="Pause a scheduled report (resumable later).",
        input_schema={
            "type": "object",
            "properties": {"job_id": {"type": "integer"}},
            "required": ["job_id"],
        },
        fn=copilot_pause_schedule,
    )

    async def copilot_resume_schedule(args: dict[str, Any]) -> Any:
        await store.resume(int(args["job_id"]))
        return {"resumed": True}

    reg.register(
        name="copilot_resume_schedule",
        description="Resume a paused scheduled report.",
        input_schema={
            "type": "object",
            "properties": {"job_id": {"type": "integer"}},
            "required": ["job_id"],
        },
        fn=copilot_resume_schedule,
    )

    async def copilot_cancel_schedule(args: dict[str, Any]) -> Any:
        await store.cancel(int(args["job_id"]))
        return {"cancelled": True}

    reg.register(
        name="copilot_cancel_schedule",
        description="Cancel a scheduled report permanently.",
        input_schema={
            "type": "object",
            "properties": {"job_id": {"type": "integer"}},
            "required": ["job_id"],
        },
        fn=copilot_cancel_schedule,
    )


# ── Memory ────────────────────────────────────────────────────────────


def _register_memory(reg: ToolRegistry, memory: "InMemoryStore") -> None:
    async def memory_recall(args: dict[str, Any]) -> Any:
        return await memory.recall_kpi(args.get("query", ""))

    reg.register(
        name="memory_recall",
        description="Recall previously learned KPI / disposition / product definitions.",
        input_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        fn=memory_recall,
    )

    async def memory_save_kpi(args: dict[str, Any]) -> Any:
        await memory.save_kpi(
            name=args["name"],
            definition=args["definition"],
            aliases=args.get("aliases", []),
            tags=args.get("tags", []),
        )
        return {"saved": True}

    reg.register(
        name="memory_save_kpi",
        description="Persist a KPI definition (with aliases and tags) for future sessions.",
        input_schema={
            "type": "object",
            "properties": {
                "name": {"type": "string"},
                "definition": {"type": "string"},
                "aliases": {"type": "array", "items": {"type": "string"}},
                "tags": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["name", "definition"],
        },
        fn=memory_save_kpi,
    )


# ── Registry inspection ───────────────────────────────────────────────


def _register_registry(reg: ToolRegistry, registry: "ArtifactRegistry") -> None:
    async def registry_list(args: dict[str, Any]) -> Any:
        return await registry.list_all(limit=int(args.get("limit", 25)))

    reg.register(
        name="registry_list",
        description="List recent Metabase artifacts created or touched by the copilot.",
        input_schema={
            "type": "object",
            "properties": {"limit": {"type": "integer", "default": 25, "maximum": 200}},
        },
        fn=registry_list,
    )


# ── RCA tools ─────────────────────────────────────────────────────────


def _register_rca(reg: ToolRegistry) -> None:
    async def rca_compare_baseline(args: dict[str, Any]) -> Any:
        finding = rca_mod.compare_to_baseline(
            current=args["current"],
            baseline=args["baseline"],
            dimension=args["dimension"],
            measure=args["measure"],
            top_n=int(args.get("top_n", 5)),
        )
        return finding.model_dump()

    reg.register(
        name="rca_compare_baseline",
        description=(
            "Given two row-sets (current period and a baseline period), return the dimensions "
            "contributing most to the delta in `measure`. Use this for 'why did X drop?' questions "
            "after running two queries (current period vs prior period)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "current": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Rows from the current period.",
                },
                "baseline": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Rows from the comparison/baseline period.",
                },
                "dimension": {"type": "string"},
                "measure": {"type": "string"},
                "top_n": {"type": "integer", "default": 5},
            },
            "required": ["current", "baseline", "dimension", "measure"],
        },
        fn=rca_compare_baseline,
    )

    async def rca_segment_breakdown(args: dict[str, Any]) -> Any:
        finding = rca_mod.segment_breakdown(
            rows=args["rows"],
            dimension=args["dimension"],
            measure=args["measure"],
            top_n=int(args.get("top_n", 5)),
        )
        return finding.model_dump()

    reg.register(
        name="rca_segment_breakdown",
        description=(
            "Rank segments by a measure to surface outsized contributors. Use this to answer "
            "'who/what is the biggest driver?' over a single result set."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "rows": {"type": "array", "items": {"type": "object"}},
                "dimension": {"type": "string"},
                "measure": {"type": "string"},
                "top_n": {"type": "integer", "default": 5},
            },
            "required": ["rows", "dimension", "measure"],
        },
        fn=rca_segment_breakdown,
    )


# ── Chart generation + upload ─────────────────────────────────────────


def _register_chart_upload(
    reg: ToolRegistry,
    metabase: "MetabaseClient",
    uploader: "SlackUploader",
    slack_client: Any = None,
) -> None:
    from copilot.slack.context import current as current_slack_ctx

    async def slack_attach_card_chart(args: dict[str, Any]) -> Any:
        ctx = current_slack_ctx()
        if ctx is None:
            return {"error": "no active Slack turn — cannot attach chart"}
        png = await metabase.get_card_png(int(args["card_id"]))
        title = args.get("title") or f"Card {args['card_id']}"
        comment = args.get("comment")
        result = await uploader.upload_image(
            channel=ctx.channel_id,
            thread_ts=ctx.thread_ts,
            filename=f"card-{args['card_id']}.png",
            title=title,
            content=png,
            initial_comment=comment,
        )
        # Surface a compact result back to the LLM
        files = result.get("files") or result.get("file") or []
        if isinstance(files, dict):
            files = [files]
        return {
            "uploaded": True,
            "card_id": int(args["card_id"]),
            "permalinks": [f.get("permalink") for f in files if f.get("permalink")],
        }

    reg.register(
        name="slack_attach_card_chart",
        description=(
            "Render an existing Metabase card as a PNG and post it as a file attachment in the "
            "current Slack thread. Use this when the user would benefit from seeing the chart "
            "(trend, distribution, comparison) alongside the verbal report."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "card_id": {"type": "integer"},
                "title": {"type": "string"},
                "comment": {"type": "string"},
            },
            "required": ["card_id"],
        },
        fn=slack_attach_card_chart,
    )

    # ── generate_chart: in-process PNG from raw data rows ─────────────

    async def generate_chart(args: dict[str, Any]) -> Any:
        """Render a chart from raw data and post it to the current Slack thread."""
        ctx = current_slack_ctx()
        if ctx is None:
            return {"error": "no active Slack context — cannot post chart"}
        try:
            from copilot.charting import render
            png = await asyncio.get_event_loop().run_in_executor(None, render, args)
        except Exception as exc:
            return {"error": f"chart render failed: {exc}"}
        title = args.get("title", "Chart")
        comment = args.get("comment")
        result = await uploader.upload_image(
            channel=ctx.channel_id,
            thread_ts=ctx.thread_ts,
            filename=f"{title[:40].replace(' ', '_')}.png",
            title=title,
            content=png,
            initial_comment=comment,
        )
        files = result.get("files") or result.get("file") or []
        if isinstance(files, dict):
            files = [files]
        return {
            "uploaded": True,
            "title": title,
            "permalinks": [f.get("permalink") for f in files if f.get("permalink")],
        }

    reg.register(
        name="generate_chart",
        description=(
            "Generate a chart or full-page report image and post it to the current "
            "Slack thread. No Metabase card needed.\n\n"
            "═══ FULL-PAGE REPORT (Dr Chopper style) ═══\n"
            "  report — WHITE-BACKGROUND, professional PDF-like report image.\n"
            "           ALWAYS use this type when the user asks for a 'report' or 'analysis'.\n"
            "           Layout: title header → coloured KPI boxes → data table(s) →\n"
            "                   alert/observation boxes → branded footer.\n"
            "           Fields: title, subtitle, date_range, logo, kpis, sections,\n"
            "                   observations, footer.\n\n"
            "═══ CHART TYPES (dark theme, for individual visuals) ═══\n"
            "  line          — time-series trend (x_col + y_cols)\n"
            "  area          — filled line, ideal for daily call volumes\n"
            "  bar           — category comparison (x_col + y_cols)\n"
            "  horizontal_bar— ranked list (label_col + value_col)\n"
            "  combo         — DUAL AXIS: bars=volume + line=rate (bar_col + line_col)\n"
            "  pie           — composition / share (label_col + value_col)\n"
            "  stacked_bar   — segmented bars (x_col + series_col + value_col)\n"
            "  table         — formatted data table\n"
            "  scalar        — single large KPI number (value + optional delta)\n"
            "  multi_scalar  — grid of KPI cards (kpis:[{label,value,delta,delta_dir}])\n"
            "  heatmap       — hour × day density matrix\n\n"
            "RULE: for any 'give me a report on X' request → type='report'.\n"
            "For quick one-off charts alongside a report → use the dark-theme types above.\n"
            "Always set title. unit='%' for rates, '₹' for amounts, 'min' for minutes."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "type": {
                    "type": "string",
                    "description": (
                        "report | line | area | bar | horizontal_bar | combo | pie | "
                        "stacked_bar | table | scalar | multi_scalar | heatmap"
                    ),
                },
                "title": {"type": "string"},
                "comment": {"type": "string", "description": "Text posted below the chart image"},
                "rows": {
                    "type": "array",
                    "items": {"type": "object"},
                    "description": "Raw data rows — list of dicts",
                },
                # standard axes
                "x_col":      {"type": "string"},
                "y_cols":     {"type": "array", "items": {"type": "string"}},
                "label_col":  {"type": "string"},
                "value_col":  {"type": "string"},
                "series_col": {"type": "string"},
                "columns":    {"type": "array", "items": {"type": "string"}},
                "unit":       {"type": "string"},
                # scalar / multi_scalar
                "value":     {"type": "string", "description": "For scalar charts"},
                "delta":     {"type": "string", "description": "Delta vs prior period"},
                "delta_dir": {"type": "string", "description": "up | down | neutral"},
                "kpis": {
                    "type": "array",
                    "description": "For multi_scalar: list of KPI card specs",
                    "items": {
                        "type": "object",
                        "properties": {
                            "label":     {"type": "string"},
                            "value":     {"type": "string"},
                            "delta":     {"type": "string"},
                            "delta_dir": {"type": "string"},
                            "unit":      {"type": "string"},
                        },
                        "required": ["label", "value"],
                    },
                },
                # combo
                "bar_col":   {"type": "string", "description": "combo: volume column (bars, left axis)"},
                "line_col":  {"type": "string", "description": "combo: rate column (line, right axis)"},
                "bar_unit":  {"type": "string", "description": "combo: left axis unit"},
                "line_unit": {"type": "string", "description": "combo: right axis unit (default '%')"},
                # heatmap
                "hour_col":  {"type": "string", "description": "heatmap: 0-23 hour column"},
                "day_col":   {"type": "string", "description": "heatmap: date / weekday column"},
                # misc
                "max_slices": {"type": "integer", "default": 8},
                # ── report-specific fields ──────────────────────────
                "subtitle":    {"type": "string", "description": "report: smaller subtitle below title"},
                "date_range":  {"type": "string", "description": "report: shown top-right (e.g. 'May 26, 2026 | Full Day')"},
                "logo":        {"type": "string", "description": "report: branding text top-right (default 'SARVAM AI')"},
                "sections": {
                    "type": "array",
                    "description": "report: list of data table sections",
                    "items": {
                        "type": "object",
                        "properties": {
                            "title":   {"type": "string"},
                            "type":    {"type": "string", "description": "table (default)"},
                            "headers": {"type": "array", "items": {"type": "string"}},
                            "rows": {
                                "type": "array",
                                "items": {"type": "array", "items": {"type": "string"}},
                                "description": "2D array of cell values (strings)",
                            },
                            "caption": {"type": "string"},
                        },
                        "required": ["title"],
                    },
                },
                "observations": {
                    "type": "array",
                    "description": "report: alert / observation boxes at the bottom",
                    "items": {
                        "type": "object",
                        "properties": {
                            "level": {
                                "type": "string",
                                "description": "error (red) | warning (orange) | info (blue) | success (green)",
                            },
                            "title": {"type": "string"},
                            "items": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "Bullet-point lines inside the box",
                            },
                        },
                        "required": ["level", "title"],
                    },
                },
                "footer": {"type": "string", "description": "report: footer left text"},
            },
            "required": ["type", "title"],
        },
        fn=generate_chart,
    )

    # ── metabase_export_card_data: download & optionally upload ──────────

    async def metabase_export_card_data(args: dict[str, Any]) -> Any:
        ctx = current_slack_ctx()
        card_id = int(args["card_id"])
        fmt = args.get("format", "csv")
        raw = await metabase.export_card_data(card_id, fmt)

        if ctx is not None and uploader.available:
            filename = f"card-{card_id}.{fmt}"
            title = args.get("title") or filename
            result = await uploader.upload_image(
                channel=ctx.channel_id,
                thread_ts=ctx.thread_ts,
                filename=filename,
                title=title,
                content=raw,
                initial_comment=args.get("comment"),
            )
            files = result.get("files") or result.get("file") or []
            if isinstance(files, dict):
                files = [files]
            return {
                "exported": True,
                "card_id": card_id,
                "format": fmt,
                "size_bytes": len(raw),
                "uploaded_to_slack": True,
                "permalinks": [f.get("permalink") for f in files if f.get("permalink")],
            }

        return {
            "exported": True,
            "card_id": card_id,
            "format": fmt,
            "size_bytes": len(raw),
            "uploaded_to_slack": False,
            "note": "No active Slack context — data exported but not uploaded.",
        }

    reg.register(
        name="metabase_export_card_data",
        description=(
            "Export a Metabase card's query results as CSV (or other formats) and, "
            "if a Slack context is active, upload the file to the current thread. "
            "Use this when the user wants raw data or a spreadsheet export of a card."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "card_id": {"type": "integer"},
                "format": {
                    "type": "string",
                    "default": "csv",
                    "description": "Export format: csv | json | xlsx",
                },
                "title": {"type": "string", "description": "Slack file title (optional)."},
                "comment": {"type": "string", "description": "Message posted with the file."},
            },
            "required": ["card_id"],
        },
        fn=metabase_export_card_data,
    )

    # ── post_visual_report: multi-chart report in one Slack thread ─────

    async def post_visual_report(args: dict[str, Any]) -> Any:
        """Post a full visual analysis report: summary text + N charts."""
        ctx = current_slack_ctx()
        if ctx is None:
            return {"error": "no active Slack context"}

        # 1. Post the text summary first as the anchor message.
        summary = args.get("summary", "")
        header  = args.get("header", args.get("title", "Analysis Report"))
        if summary:
            await slack_client.chat_postMessage(
                channel=ctx.channel_id,
                thread_ts=ctx.thread_ts,
                text=f"*{header}*\n\n{summary}",
                mrkdwn=True,
            )

        # 2. Render and upload each chart section.
        sections = args.get("sections") or []
        uploaded: list[dict[str, Any]] = []
        errors: list[str] = []

        for section in sections:
            caption = section.get("caption", "")

            # Path A: render from inline data spec
            if "type" in section:
                try:
                    from copilot.charting import render
                    png = await asyncio.get_event_loop().run_in_executor(
                        None, render, section
                    )
                    result = await uploader.upload_image(
                        channel=ctx.channel_id,
                        thread_ts=ctx.thread_ts,
                        filename=f"{section.get('title','chart')[:40].replace(' ','_')}.png",
                        title=section.get("title", ""),
                        content=png,
                        initial_comment=caption or None,
                    )
                    uploaded.append({"title": section.get("title"), "ok": True})
                except Exception as exc:
                    errors.append(f"{section.get('title')}: {exc}")

            # Path B: existing Metabase card_id
            elif "card_id" in section:
                try:
                    png = await metabase.get_card_png(int(section["card_id"]))
                    result = await uploader.upload_image(
                        channel=ctx.channel_id,
                        thread_ts=ctx.thread_ts,
                        filename=f"card-{section['card_id']}.png",
                        title=section.get("title", f"Card {section['card_id']}"),
                        content=png,
                        initial_comment=caption or None,
                    )
                    uploaded.append({"card_id": section["card_id"], "ok": True})
                except Exception as exc:
                    errors.append(f"card {section.get('card_id')}: {exc}")

        return {
            "posted": True,
            "charts_uploaded": len(uploaded),
            "errors": errors,
            "uploaded": uploaded,
        }

    reg.register(
        name="post_visual_report",
        description=(
            "Post a full visual analysis report to the current Slack thread: "
            "a formatted summary message (Dr Chopper style) followed by chart images.\n\n"
            "ALWAYS use the Dr Chopper report format for `summary`:\n"
            "  ━━━━━ header bar ━━━━━\n"
            "  📊 *<Lender> <Campaign> — <Report Type>* | <Date>\n"
            "  *🔑 Executive Summary* — 3 bullet points with ✅/⚠️/🔴 status emojis\n"
            "  ─── *📞 Volume* ─── section\n"
            "  ─── *⚡ Quality* ─── section\n"
            "  ─── *📊 Top Dispositions* ─── section\n"
            "  ─── *🚨 Alerts* ─── section (omit if nothing notable)\n"
            "  📎 <dashboard link>\n\n"
            "STANDARD SECTION ORDER for charts in `sections`:\n"
            "  1. multi_scalar  — headline KPI grid (attempts, connect%, PTP%, min)\n"
            "  2. combo         — daily trend: bars=calls, line=connect% or PTP%\n"
            "  3. horizontal_bar— disposition breakdown ranked\n"
            "  4. pie           — connectivity status share\n"
            "  5. heatmap       — hour×day density (if hourly rows available)\n\n"
            "Each section in `sections` is either:\n"
            "  (a) An inline chart spec — same schema as `generate_chart`\n"
            "      (include `type`, `title`, and relevant col / kpis params)\n"
            "  (b) A saved Metabase card — `{card_id: 123, title: '...', caption: '...'}`\n\n"
            "Use `caption` on each section to add a 1-line insight below the chart.\n"
            "Lead `summary` with the most important number or status change."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "header":  {"type": "string", "description": "Bold title of the report"},
                "summary": {"type": "string", "description": "Markdown analysis narrative"},
                "sections": {
                    "type": "array",
                    "description": "Ordered list of chart specs or card references",
                    "items": {"type": "object"},
                },
            },
            "required": ["summary"],
        },
        fn=post_visual_report,
    )


# ── Hard-delete with 2-step confirmation ──────────────────────────────


def _register_hard_delete(
    reg: ToolRegistry,
    metabase: "MetabaseClient",
    registry: "ArtifactRegistry",
) -> None:
    import secrets
    import time

    # In-process pending confirmations. Tokens expire after 5 minutes.
    pending: dict[str, dict[str, Any]] = {}
    TTL_SECONDS = 300.0

    def _gc() -> None:
        now = time.monotonic()
        expired = [k for k, v in pending.items() if v["expires_at"] < now]
        for k in expired:
            pending.pop(k, None)

    async def metabase_request_hard_delete_card(args: dict[str, Any]) -> Any:
        from copilot.slack.context import current as current_slack_ctx

        _gc()
        card_id = int(args["card_id"])
        reason = args.get("reason") or "(no reason given)"
        ctx = current_slack_ctx()
        token = secrets.token_urlsafe(12)
        pending[token] = {
            "card_id": card_id,
            "reason": reason,
            "requested_by": ctx.user_id if ctx else "unknown",
            "thread_ts": ctx.thread_ts if ctx else None,
            "expires_at": time.monotonic() + TTL_SECONDS,
        }
        return {
            "pending_token": token,
            "card_id": card_id,
            "reason": reason,
            "expires_in_seconds": int(TTL_SECONDS),
            "next_step": (
                "Ask the requesting user to confirm. Only call "
                "`metabase_confirm_hard_delete_card` with the same token AND only "
                "after the user explicitly says 'confirm delete' in this thread."
            ),
        }

    reg.register(
        name="metabase_request_hard_delete_card",
        description=(
            "STEP 1 of hard-deleting a Metabase card. This does NOT delete anything — it returns "
            "a `pending_token`. The user must then explicitly confirm in chat (e.g. say "
            "'confirm delete') before you call `metabase_confirm_hard_delete_card`. Never call "
            "the confirm tool without a clear, explicit, in-thread user instruction."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "card_id": {"type": "integer"},
                "reason": {"type": "string"},
            },
            "required": ["card_id"],
        },
        fn=metabase_request_hard_delete_card,
    )

    async def metabase_confirm_hard_delete_card(args: dict[str, Any]) -> Any:
        from copilot.metabase.registry import ArtifactKind
        from copilot.slack.context import current as current_slack_ctx

        _gc()
        token = args["token"]
        record = pending.get(token)
        if record is None:
            return {"error": "unknown or expired token; ask the user to start the request again"}

        ctx = current_slack_ctx()
        # Confirmer must be the same user, same thread.
        if ctx is not None:
            if record["requested_by"] not in (None, "unknown", ctx.user_id):
                return {"error": "confirmation user mismatch — only the original requester can confirm"}
            if record["thread_ts"] and record["thread_ts"] != ctx.thread_ts:
                return {"error": "confirmation must happen in the same Slack thread as the request"}

        card_id = int(record["card_id"])
        await metabase.delete_card(card_id)
        # Reflect in registry: archived → hard-gone, mark as orphaned for trace.
        try:
            await registry.mark_orphaned(ArtifactKind.CARD, card_id)
        except Exception:  # pragma: no cover — non-fatal
            pass
        pending.pop(token, None)
        return {"deleted": True, "card_id": card_id}

    reg.register(
        name="metabase_confirm_hard_delete_card",
        description=(
            "STEP 2 — the only place that actually hard-deletes a Metabase card. Requires the "
            "`token` returned by `metabase_request_hard_delete_card` AND must be called only "
            "after the user explicitly confirmed in chat. The confirmer must be the original "
            "requester and must be in the same Slack thread."
        ),
        input_schema={
            "type": "object",
            "properties": {"token": {"type": "string"}},
            "required": ["token"],
        },
        fn=metabase_confirm_hard_delete_card,
    )


# ── Self-diagnostics ──────────────────────────────────────────────────


def _register_diagnostics(reg: ToolRegistry, agent_slug: str) -> None:
    import os

    # Derive candidate log paths from the agent slug.
    # "vasooli_bhai" → ["/tmp/vasooli_bhai.log", "/tmp/vasooli.log"]
    short_name = agent_slug.split("_")[0]
    default_paths = [f"/tmp/{agent_slug}.log", f"/tmp/{short_name}.log"]

    async def copilot_read_logs(args: dict[str, Any]) -> Any:
        n = int(args.get("lines", 100))
        override = args.get("log_path")
        level_raw = args.get("level")
        level_filter: list[str] | None = None
        if isinstance(level_raw, str) and level_raw.strip():
            level_filter = [lv.strip() for lv in level_raw.split(",") if lv.strip()]

        # Resolve which path to read.
        candidates = [override] if override else default_paths
        path: str | None = None
        for c in candidates:
            if c and os.path.exists(c):
                path = c
                break

        if path is None:
            return {
                "error": (
                    f"No log file found at any of {candidates}. "
                    "The process may be logging to stdout only. "
                    "Restart with: make run 2>&1 | tee /tmp/vasooli.log"
                )
            }

        try:
            with open(path) as f:
                all_lines = f.readlines()
        except OSError as exc:
            return {"error": f"Cannot read log file {path}: {exc}"}

        tail = all_lines[-n:] if len(all_lines) > n else all_lines

        if level_filter:
            levels_lower = [lv.lower() for lv in level_filter]
            tail = [ln for ln in tail if any(lv in ln.lower() for lv in levels_lower)]

        return {
            "log_path": path,
            "total_lines": len(all_lines),
            "returned_lines": len(tail),
            "content": "".join(tail),
        }

    reg.register(
        name="copilot_read_logs",
        description=(
            "Read the tail of the application log file to diagnose errors or unexpected behaviour.\n\n"
            "CALL THIS AUTOMATICALLY when:\n"
            "  - Any tool call returns an error or unexpected result.\n"
            "  - A Metabase API call fails (HTTP 4xx/5xx, timeout, auth error).\n"
            "  - An SQL query returns zero rows and you want to rule out a silent failure.\n"
            "  - The user says something 'didn't work' or asks why something failed.\n\n"
            "After reading the logs:\n"
            "  1. Identify the root cause from the log content.\n"
            "  2. If it's a fixable issue (e.g. wrong SQL syntax, wrong parameter), "
            "retry automatically with the fix.\n"
            "  3. If it requires manual action (expired auth token, permission error, "
            "infrastructure issue), post a concise summary to the user explaining exactly "
            "what failed and what they need to do."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "lines": {
                    "type": "integer",
                    "default": 100,
                    "description": "How many recent log lines to return (default 100).",
                },
                "level": {
                    "type": "string",
                    "description": (
                        "Optional log-level filter. Pass a single level like 'error' or "
                        "comma-separated levels like 'error,warning' to return only matching lines."
                    ),
                },
                "log_path": {
                    "type": "string",
                    "description": "Override the default log file path if logs land elsewhere.",
                },
            },
        },
        fn=copilot_read_logs,
    )


# ── Slack channel reading ─────────────────────────────────────────────


def _register_slack_read(reg: ToolRegistry, slack_client: Any) -> None:
    """Register tools for reading Slack channel/thread history."""

    from copilot.slack.context import current as get_slack_ctx

    async def slack_read_channel(args: dict[str, Any]) -> Any:
        limit = min(int(args.get("limit", 20)), 100)
        channel = args.get("channel_id")
        # Fall back to the current turn's channel if not explicitly given.
        if not channel:
            ctx = get_slack_ctx()
            channel = ctx.channel_id if ctx else None
        if not channel:
            return {"error": "No channel_id provided and no active Slack context."}
        try:
            result = await slack_client.conversations_history(
                channel=channel,
                limit=limit,
            )
            messages = result.get("messages", [])
            # Return only the fields that are useful for analysis.
            return [
                {
                    "ts": m.get("ts"),
                    "user": m.get("user") or m.get("bot_id"),
                    "text": m.get("text", ""),
                    "thread_ts": m.get("thread_ts"),
                    "reply_count": m.get("reply_count", 0),
                }
                for m in messages
            ]
        except Exception as exc:
            return {"error": f"Slack API error: {exc}"}

    async def slack_read_thread(args: dict[str, Any]) -> Any:
        channel = args.get("channel_id")
        thread_ts = args.get("thread_ts")
        limit = min(int(args.get("limit", 50)), 200)

        if not channel or not thread_ts:
            ctx = get_slack_ctx()
            channel = channel or (ctx.channel_id if ctx else None)
            thread_ts = thread_ts or (ctx.thread_ts if ctx else None)

        if not channel or not thread_ts:
            return {"error": "channel_id and thread_ts are required."}
        try:
            result = await slack_client.conversations_replies(
                channel=channel,
                ts=thread_ts,
                limit=limit,
            )
            messages = result.get("messages", [])
            return [
                {
                    "ts": m.get("ts"),
                    "user": m.get("user") or m.get("bot_id"),
                    "text": m.get("text", ""),
                }
                for m in messages
            ]
        except Exception as exc:
            return {"error": f"Slack API error: {exc}"}

    reg.register(
        name="slack_read_channel",
        description=(
            "Read recent messages from a Slack channel. "
            "Use this to:\n"
            "  - See what alerts or reports have already been posted in this channel.\n"
            "  - Gather context from previous analysis shared here.\n"
            "  - Check if a metric has already been reported before running a fresh query.\n"
            "If channel_id is omitted, reads from the channel where this conversation is happening. "
            "Returns messages newest-first, up to `limit` (default 20, max 100)."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "channel_id": {
                    "type": "string",
                    "description": "Slack channel ID (e.g. C0B49RGSTFD). Omit to use current channel.",
                },
                "limit": {
                    "type": "integer",
                    "description": "Number of recent messages to fetch (default 20, max 100).",
                },
            },
        },
        fn=slack_read_channel,
    )

    reg.register(
        name="slack_read_thread",
        description=(
            "Read all replies in a specific Slack thread. "
            "Use this to read a full alert or report thread for context. "
            "If channel_id / thread_ts are omitted, reads the current thread."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "channel_id": {"type": "string"},
                "thread_ts": {
                    "type": "string",
                    "description": "Thread timestamp (the ts of the parent message).",
                },
                "limit": {"type": "integer"},
            },
        },
        fn=slack_read_thread,
    )
