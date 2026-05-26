"""FastAPI entrypoint.

Owns the application lifespan: configures logging, builds clients, wires
Slack Bolt + scheduler, and tears everything down on shutdown.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import AsyncIterator

from fastapi import FastAPI

from copilot.api.routes import router as api_router
from copilot.config import Settings, get_settings
from copilot.logging_config import configure_logging, get_logger
from copilot.metabase.client import MetabaseClient
from copilot.metabase.dashboards import DashboardManager
from copilot.metabase.hygiene import HygieneJob
from copilot.metabase.registry import ArtifactRegistry
from copilot.metabase.scope import ScopeGuard
from copilot.observability.audit import AuditLog
from copilot.orchestration.orchestrator import Orchestrator
from copilot.scheduling import ScheduleStore, Scheduler
from copilot.scheduling.executor import SlackPostingExecutor
from copilot.slack.app import make_slack_app, mount_slack, start_socket_mode
from copilot.slack.handlers import register_handlers
from copilot.slack.uploader import SlackUploader


log = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = get_settings()
    configure_logging(settings.app.log_level, settings.app.log_json)

    log.info("startup.begin", env=settings.app.env)

    audit = AuditLog(settings.registry.audit_db_path)
    await audit.init()

    registry = ArtifactRegistry(settings.registry.registry_db_path)
    await registry.init()

    metabase = MetabaseClient(settings.metabase, audit=audit) if settings.metabase.enabled else None
    if metabase:
        await metabase.start()

    scope = ScopeGuard(settings.metabase)

    dashboards: DashboardManager | None = None
    if metabase is not None:
        dashboards = DashboardManager(
            metabase,
            registry,
            default_collection_id=settings.metabase.default_collection_id,
            scope=scope,
        )

    schedule_store: ScheduleStore | None = None
    scheduler: Scheduler | None = None
    if settings.scheduler.enabled:
        schedule_store = ScheduleStore(settings.registry.scheduler_db_path)
        await schedule_store.init()

    # Two-phase Slack build: app first (so we have a web client), then orchestrator
    # (which needs the uploader for chart attachments), then handler wiring.
    slack_app = make_slack_app(settings) if settings.slack.enabled else None
    slack_uploader = SlackUploader(slack_app.client if slack_app is not None else None)

    orchestrator = Orchestrator(
        settings=settings,
        metabase=metabase,
        dashboards=dashboards,
        registry=registry,
        audit=audit,
        schedule_store=schedule_store,
        slack_uploader=slack_uploader,
        slack_web_client=slack_app.client if slack_app is not None else None,
        scope=scope,
    )

    socket_handler = None
    if slack_app is not None:
        register_handlers(slack_app, orchestrator)
        if settings.slack.socket_mode:
            # Socket Mode: long-lived outbound websocket. No /slack/events route.
            socket_handler = await start_socket_mode(
                slack_app, settings.slack.app_token.get_secret_value()
            )
        else:
            # HTTP Mode: mount /slack/events for Slack's event-subscription webhooks.
            mount_slack(app, slack_app, settings)
            log.info("slack.http_mode.mounted")
        app.state.slack = slack_app
        log.info("slack.enabled", socket_mode=settings.slack.socket_mode)
    else:
        log.warning("slack.disabled", reason="missing credentials")

    if schedule_store is not None:
        slack_web = slack_app.client if slack_app is not None else None
        executor = SlackPostingExecutor(orchestrator, slack_web)
        scheduler = Scheduler(
            schedule_store, executor, tick_seconds=settings.scheduler.tick_seconds
        )
        await scheduler.start()

    hygiene: HygieneJob | None = None
    if (
        settings.hygiene.enabled
        and dashboards is not None
        and settings.metabase.default_collection_id is not None
    ):
        hygiene = HygieneJob(
            dashboards,
            home_collection_id=settings.metabase.default_collection_id,
            interval_seconds=settings.hygiene.interval_seconds,
            auto_reclaim=settings.hygiene.auto_reclaim,
            startup_grace_seconds=settings.hygiene.startup_grace_seconds,
        )
        await hygiene.start()

    app.state.settings = settings
    app.state.audit = audit
    app.state.registry = registry
    app.state.metabase = metabase
    app.state.dashboards = dashboards
    app.state.orchestrator = orchestrator
    app.state.schedule_store = schedule_store
    app.state.scheduler = scheduler
    app.state.hygiene = hygiene

    log.info("startup.complete")
    try:
        yield
    finally:
        log.info("shutdown.begin")
        if socket_handler is not None:
            try:
                await socket_handler.close_async()
            except Exception:  # pragma: no cover — defensive
                log.exception("slack.socket_mode.close_error")
        if hygiene is not None:
            await hygiene.stop()
        if scheduler is not None:
            await scheduler.stop()
        if schedule_store is not None:
            await schedule_store.close()
        if metabase is not None:
            await metabase.close()
        await audit.close()
        await registry.close()
        log.info("shutdown.complete")


def create_app() -> FastAPI:
    app = FastAPI(
        title="samvaad-analytics-copilot",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.include_router(api_router)
    return app


app = create_app()


def run() -> None:  # pragma: no cover — entrypoint
    import uvicorn

    settings = get_settings()
    uvicorn.run(
        "copilot.main:app",
        host=settings.app.host,
        port=settings.app.port,
        log_config=None,
    )
