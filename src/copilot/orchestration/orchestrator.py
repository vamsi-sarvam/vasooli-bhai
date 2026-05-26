"""The provider-agnostic tool-loop orchestrator.

Owns:
  - per-thread conversation state (held by the LLM provider's `Conversation`)
  - tool registry (built from injected dependencies)
  - the bounded multi-turn loop

The LLM is accessed only via the `LLMClient` protocol so swapping providers
(Claude ↔ Gemini) requires zero changes here.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, TYPE_CHECKING

from copilot.agent_profile import AgentProfile, get_profile
from copilot.config import Settings
from copilot.logging_config import get_logger
from copilot.memory.store import InMemoryStore, ThreadKey
from copilot.orchestration.llm import (
    Conversation,
    LLMClient,
    ToolResult,
    build_llm_client,
)
from copilot.orchestration.tool_registry import ToolRegistry
from copilot.slack.context import SlackContext, set_current

if TYPE_CHECKING:
    from copilot.metabase.client import MetabaseClient
    from copilot.metabase.dashboards import DashboardManager
    from copilot.metabase.registry import ArtifactRegistry
    from copilot.metabase.scope import ScopeGuard
    from copilot.observability.audit import AuditLog
    from copilot.scheduling import ScheduleStore
    from copilot.slack.handlers import SlackTurn
    from copilot.slack.uploader import SlackUploader

log = get_logger(__name__)


class Orchestrator:
    def __init__(
        self,
        *,
        settings: Settings,
        metabase: "MetabaseClient | None",
        dashboards: "DashboardManager | None",
        registry: "ArtifactRegistry",
        audit: "AuditLog",
        schedule_store: "ScheduleStore | None" = None,
        slack_uploader: "SlackUploader | None" = None,
        slack_web_client: Any = None,
        scope: "ScopeGuard | None" = None,
    ) -> None:
        self._settings = settings
        self._metabase = metabase
        self._dashboards = dashboards
        self._registry = registry
        self._audit = audit
        self._schedule_store = schedule_store
        self._slack_uploader = slack_uploader
        self._slack_web_client = slack_web_client
        self._scope = scope
        self._profile: AgentProfile = get_profile(settings.app.agent)
        _var_dir = Path(settings.registry.registry_db_path).parent
        self._memory = InMemoryStore(
            seed_fn=self._profile.seed_fn,
            persist_path=_var_dir / "kpi_store.json",
        )
        self._tools = ToolRegistry()
        self._llm: LLMClient | None = None
        try:
            self._llm = build_llm_client(settings)
        except (RuntimeError, ValueError) as e:
            log.warning("orchestrator.llm.disabled", reason=str(e))
        log.info(
            "orchestrator.profile",
            agent=self._profile.slug,
            display_name=self._profile.display_name,
            domain=self._profile.domain_summary,
        )
        self._register_default_tools()

    # ── public API ────────────────────────────────────────────────────

    async def is_engaged_thread(self, channel: str, thread_ts: str) -> bool:
        return await self._memory.has_thread(ThreadKey(channel, thread_ts))

    async def handle_slack_turn(self, turn: "SlackTurn") -> str:
        if self._llm is None:
            return ":warning: No LLM provider configured."

        key = ThreadKey(turn.channel_id, turn.thread_ts)
        snapshot = await self._memory.get_snapshot(key)
        conv: Conversation = (
            self._llm.restore_conversation(snapshot)
            if snapshot
            else self._llm.new_conversation()
        )

        prefixed = (
            f"[slack_user={turn.user_id} slack_channel={turn.channel_id} "
            f"slack_thread_ts={turn.thread_ts}]\n{turn.text}"
        )
        conv.append_user(prefixed)

        # Set per-turn Slack context so tools (chart upload etc) know where to post.
        set_current(
            SlackContext(
                user_id=turn.user_id,
                channel_id=turn.channel_id,
                thread_ts=turn.thread_ts,
            )
        )
        try:
            reply = await self._run_tool_loop(conv)
        finally:
            set_current(None)
        await self._memory.set_snapshot(key, conv.snapshot())
        return reply

    # ── tool loop ─────────────────────────────────────────────────────

    async def _run_tool_loop(self, conv: Conversation) -> str:
        assert self._llm is not None
        tools = self._tools.to_anthropic_schemas()
        max_iters = self._settings.llm.tool_loop_max_iters
        _nudged = False  # allow one nudge when model returns blank text

        # Track which tools were called so the fallback message can be contextual.
        _visual_tools = {
            "generate_chart", "post_visual_report", "slack_attach_card_chart",
        }
        _data_tools = {
            "metabase_run_sql", "metabase_run_card", "metabase_search",
            "metabase_get_dashboard",
        }
        _called_tool_names: list[str] = []

        for _ in range(max_iters):
            response = await self._llm.turn(
                conv, system=self._profile.system_prompt, tools=tools
            )
            conv.append_assistant_response(response)

            if response.stop_reason == "tool_use" and response.tool_calls:
                tool_results: list[ToolResult] = []
                for tc in response.tool_calls:
                    _called_tool_names.append(tc.name)
                    result = await self._tools.invoke(tc.name, tc.arguments)
                    tool_results.append(
                        ToolResult(tool_call_id=tc.id, name=tc.name, content=_coerce(result))
                    )
                conv.append_tool_results(tool_results)
                continue

            # Model stopped — return text if we have it.
            if response.text:
                return response.text

            # Model returned nothing (blank end_turn / "other") — nudge once.
            if not _nudged:
                _nudged = True
                posted_visuals = any(t in _visual_tools for t in _called_tool_names)
                fetched_data   = any(t in _data_tools   for t in _called_tool_names)

                if posted_visuals:
                    nudge = (
                        "You've posted charts/reports to Slack. "
                        "Now write a SHORT text summary (3-5 lines) of the key numbers "
                        "and takeaways so the user has a plain-text answer in this thread. "
                        "Lead with the most important metric. Use ✅/⚠️/🔴 to flag status."
                    )
                elif fetched_data:
                    nudge = (
                        "You retrieved the data. "
                        "Now write a clear, concise Slack reply with the key numbers — "
                        "format it like the Dr Chopper report style: "
                        "headline stat first, then supporting breakdown, then one-line insight."
                    )
                else:
                    nudge = (
                        "Please respond to the user's question directly. "
                        "Lead with the answer, then supporting evidence."
                    )

                log.warning(
                    "orchestrator.blank_response.nudge",
                    visual=posted_visuals,
                    data=fetched_data,
                )
                conv.append_user(nudge)
                continue

            # Second blank — give up with a contextual message.
            log.warning("orchestrator.blank_response.giving_up",
                        tools_called=_called_tool_names)
            if any(t in _visual_tools for t in _called_tool_names):
                return (
                    "Results and charts posted above ↑ "
                    "(I had trouble generating a text summary — "
                    "please scroll up to see the data.)"
                )
            return (
                "I ran the query but couldn't generate a formatted response. "
                "Try asking a more specific question or check the logs."
            )

        log.warning("orchestrator.loop.exhausted", iters=max_iters)
        return "(tool loop exhausted — please refine your question)"

    # ── tool registration ────────────────────────────────────────────

    def _register_default_tools(self) -> None:
        from copilot.orchestration.tools import register_builtin_tools

        register_builtin_tools(
            self._tools,
            metabase=self._metabase,
            dashboards=self._dashboards,
            registry=self._registry,
            memory=self._memory,
            safety=self._settings.safety,
            schedule_store=self._schedule_store,
            slack_uploader=self._slack_uploader,
            slack_web_client=self._slack_web_client,
            scope=self._scope,
            agent_slug=self._profile.slug,
            email_settings=self._settings.email,
        )


def _coerce(result: Any) -> Any:
    if isinstance(result, (dict, list, str, int, float, bool)) or result is None:
        return result
    return str(result)
