"""Scheduled-report executor.

Wires a `ScheduledJob` payload into the orchestrator and posts the result to
the originating Slack channel/thread. This is the bridge that lets a
scheduled job re-run the same analysed-report pipeline as a live `@copilot`
mention.

Job payload shape (set by the orchestrator's `copilot_schedule_report` tool):
    {
        "prompt": "<question text the user asked>",
        "channel": "<slack channel id>",
        "thread_ts": "<slack thread ts (optional — None to start a new thread)>",
        "user": "<slack user id>"
    }
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from copilot.logging_config import get_logger

if TYPE_CHECKING:
    from copilot.orchestration.orchestrator import Orchestrator
    from copilot.scheduling.scheduler import ScheduledJob
    from slack_sdk.web.async_client import AsyncWebClient

log = get_logger(__name__)


class SlackPostingExecutor:
    """Runs the orchestrator over the job's prompt and posts to Slack."""

    def __init__(
        self,
        orchestrator: "Orchestrator",
        slack_client: "AsyncWebClient | None",
    ) -> None:
        self._orch = orchestrator
        self._slack = slack_client

    async def run(self, job: "ScheduledJob") -> None:
        prompt = job.payload.get("prompt")
        channel = job.payload.get("channel")
        thread_ts = job.payload.get("thread_ts")
        user = job.payload.get("user", "copilot-schedule")

        if not prompt or not channel:
            raise ValueError("scheduled job payload missing 'prompt' or 'channel'")

        from copilot.slack.handlers import SlackTurn

        turn = SlackTurn(
            user_id=user,
            channel_id=channel,
            thread_ts=thread_ts or "",
            text=f"(scheduled: {job.name})\n{prompt}",
            raw_event={},
        )
        reply = await self._orch.handle_slack_turn(turn)

        if self._slack is None:
            log.warning("scheduler.executor.no_slack_client", job_id=job.id, reply_len=len(reply))
            return

        kwargs: dict[str, Any] = {"channel": channel, "text": reply}
        if thread_ts:
            kwargs["thread_ts"] = thread_ts
        await self._slack.chat_postMessage(**kwargs)
        log.info("scheduler.executor.posted", job_id=job.id, channel=channel)
