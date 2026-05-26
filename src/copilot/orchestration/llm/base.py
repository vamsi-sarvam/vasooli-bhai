"""Provider-agnostic LLM interface.

The orchestrator works against this contract; concrete providers (Claude
direct, Claude on Vertex, Gemini on Vertex) implement it. Each provider
owns its native message/tool/response shapes — the orchestrator never
sees those.

Why a class hierarchy, not just functions?
------------------------------------------
Providers store mutable history per conversation (the message list shape
is provider-specific). Keeping that inside the client keeps the contract
small. The orchestrator passes a `Conversation` object across turns.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(slots=True)
class ToolCall:
    """Provider-agnostic tool invocation request from the model."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass(slots=True)
class ToolResult:
    """Provider-agnostic tool result going back to the model."""

    tool_call_id: str
    name: str
    content: Any  # JSON-serialisable


@dataclass(slots=True)
class LLMResponse:
    """One turn of model output."""

    text: str
    tool_calls: list[ToolCall]
    stop_reason: str  # "end_turn" | "tool_use" | "max_tokens" | "other"
    raw: Any = None  # provider-native object, for debugging


class Conversation(Protocol):
    """Opaque per-thread conversation state. Provider-owned."""

    def append_user(self, text: str) -> None: ...
    def append_assistant_response(self, response: LLMResponse) -> None: ...
    def append_tool_results(self, results: list[ToolResult]) -> None: ...
    def snapshot(self) -> Any:
        """Serialisable representation for persistence."""
    @classmethod
    def from_snapshot(cls, data: Any) -> "Conversation": ...  # noqa: D401


class LLMClient(Protocol):
    """A provider that can run the analyst tool loop."""

    name: str  # "claude" | "gemini"
    model: str

    def new_conversation(self) -> Conversation: ...

    def restore_conversation(self, snapshot: Any) -> Conversation: ...

    async def turn(
        self,
        conversation: Conversation,
        *,
        system: str,
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        """Send the next user/tool-result round to the model and parse the response."""
