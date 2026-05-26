"""Slack Bolt async app, mounted into FastAPI under /slack/events.

The app is constructed in two phases so dependencies (e.g. SlackUploader)
can be wired in between:

    bolt = make_slack_app(settings)                 # 1) build AsyncApp
    uploader = SlackUploader(bolt.client)           # 2) wrap web client
    orchestrator = Orchestrator(..., slack_uploader=uploader)
    register_handlers(bolt, orchestrator)           # 3) attach event handlers
    mount_slack(app, bolt, settings)                # 4) expose /slack/events

This keeps the dependency graph linear.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler
from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler
from slack_bolt.async_app import AsyncApp

from copilot.config import Settings
from copilot.logging_config import get_logger

log = get_logger(__name__)


def make_slack_app(settings: Settings) -> AsyncApp:
    return AsyncApp(
        token=settings.slack.bot_token.get_secret_value(),
        signing_secret=settings.slack.signing_secret.get_secret_value(),
    )


def mount_slack(fastapi_app: FastAPI, slack_app: AsyncApp, settings: Settings) -> None:
    handler = AsyncSlackRequestHandler(slack_app)

    @fastapi_app.post("/slack/events")
    async def slack_events(req: Request):  # type: ignore[no-untyped-def]
        return await handler.handle(req)

    log.info("slack.mounted", socket_mode=settings.slack.socket_mode)


async def start_socket_mode(slack_app: AsyncApp, app_token: str) -> AsyncSocketModeHandler:
    """Open a Socket Mode websocket and return the handler.

    The connection stays open in the background — caller must `close_async()`
    on shutdown. Doesn't block; returns once the websocket is connected.
    """
    handler = AsyncSocketModeHandler(slack_app, app_token)
    await handler.connect_async()
    log.info("slack.socket_mode.connected")
    return handler


# Back-compat: existing call sites import this name.
def build_slack_app(settings: Settings, orchestrator):  # type: ignore[no-untyped-def]
    """Deprecated convenience builder — prefer the explicit two-phase flow."""
    from copilot.slack.handlers import register_handlers

    app = make_slack_app(settings)
    register_handlers(app, orchestrator)
    return app
