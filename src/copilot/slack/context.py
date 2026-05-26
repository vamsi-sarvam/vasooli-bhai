"""Per-turn Slack context, exposed via a ContextVar.

Set by the orchestrator at the start of `handle_slack_turn` and read by
tools that need to know "which channel/thread should I post to" (file
uploads, follow-up posts).
"""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class SlackContext:
    user_id: str
    channel_id: str
    thread_ts: str


_current: ContextVar[SlackContext | None] = ContextVar("slack_context", default=None)


def set_current(ctx: SlackContext | None) -> None:
    _current.set(ctx)


def current() -> SlackContext | None:
    return _current.get()
