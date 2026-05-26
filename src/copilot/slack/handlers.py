"""Slack event handlers.

Strategy: minimal logic here. Each event is converted into a `SlackTurn`
DTO and handed to the orchestrator. Responses are streamed back as a
threaded reply.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, TYPE_CHECKING

from slack_bolt.async_app import AsyncApp

from copilot.logging_config import get_logger
from copilot.slack.context import SlackContext, set_current

if TYPE_CHECKING:
    from copilot.orchestration.orchestrator import Orchestrator

log = get_logger(__name__)

_USER_TAG_RE = re.compile(r"<@[A-Z0-9]+>")


@dataclass(slots=True)
class SlackTurn:
    user_id: str
    channel_id: str
    thread_ts: str
    text: str
    raw_event: dict[str, Any]


def register_handlers(app: AsyncApp, orchestrator: "Orchestrator") -> None:
    @app.event("app_mention")
    async def on_mention(event: dict[str, Any], say: Any) -> None:  # type: ignore[no-untyped-def]
        turn = _build_turn(event)
        log.info(
            "slack.mention",
            user=turn.user_id,
            channel=turn.channel_id,
            thread_ts=turn.thread_ts,
        )
        try:
            response = await orchestrator.handle_slack_turn(turn)
        except Exception as exc:  # pragma: no cover — defensive
            log.exception("slack.handler.error")
            response = (
                f":warning: Fatal error in the request handler (outside the tool loop):\n"
                f"```{type(exc).__name__}: {exc}```\n"
                f"Check `/tmp/vasooli.log` for the full traceback."
            )

        # Guard: Slack silently drops empty text. Always post something.
        if not response or not response.strip():
            log.warning("slack.handler.empty_response", user=turn.user_id)
            response = (
                "I ran the query and posted the results above ↑ "
                "(tap the chart / table to expand). "
                "Let me know if you'd like a different view or more detail."
            )
        await say(text=response, thread_ts=turn.thread_ts)

    @app.event("message")
    async def on_message(event: dict[str, Any], say: Any) -> None:  # type: ignore[no-untyped-def]
        # Only respond to thread replies on threads we're already in.
        if event.get("subtype") or event.get("bot_id"):
            return
        thread_ts = event.get("thread_ts")
        if not thread_ts:
            return
        turn = _build_turn(event)
        if not await orchestrator.is_engaged_thread(turn.channel_id, thread_ts):
            return
        response = await orchestrator.handle_slack_turn(turn)
        if not response or not response.strip():
            log.warning("slack.handler.empty_response_thread", user=turn.user_id)
            response = (
                "Done — results posted above ↑ "
                "Let me know if you need a different angle on this."
            )
        await say(text=response, thread_ts=thread_ts)


def _build_turn(event: dict[str, Any]) -> SlackTurn:
    text = _strip_user_tags(event.get("text", ""))
    return SlackTurn(
        user_id=event.get("user", ""),
        channel_id=event.get("channel", ""),
        thread_ts=event.get("thread_ts") or event.get("ts", ""),
        text=text,
        raw_event=event,
    )


def _strip_user_tags(text: str) -> str:
    return _USER_TAG_RE.sub("", text).strip()
