"""Anthropic Claude provider — implements `LLMClient`.

Supports both transports:
  - direct  → console.anthropic.com API key
  - vertex  → Google Vertex AI Model Garden (ADC auth)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from anthropic import AsyncAnthropic, AsyncAnthropicVertex

from copilot.config import AnthropicSettings
from copilot.logging_config import get_logger
from copilot.orchestration.llm.base import (
    Conversation,
    LLMResponse,
    ToolCall,
    ToolResult,
)

log = get_logger(__name__)


@dataclass(slots=True)
class ClaudeConversation:
    """Anthropic message-list shape."""

    messages: list[dict[str, Any]] = field(default_factory=list)
    _last_response_content: list[Any] | None = None

    def append_user(self, text: str) -> None:
        self.messages.append({"role": "user", "content": text})

    def append_assistant_response(self, response: LLMResponse) -> None:
        raw = response.raw
        content = [b.model_dump() for b in getattr(raw, "content", [])]
        self.messages.append({"role": "assistant", "content": content})

    def append_tool_results(self, results: list[ToolResult]) -> None:
        blocks = [
            {
                "type": "tool_result",
                "tool_use_id": r.tool_call_id,
                "content": r.content,
            }
            for r in results
        ]
        self.messages.append({"role": "user", "content": blocks})

    def snapshot(self) -> Any:
        return {"provider": "claude", "messages": self.messages}

    @classmethod
    def from_snapshot(cls, data: Any) -> "ClaudeConversation":
        if not data:
            return cls()
        return cls(messages=list(data.get("messages", [])))


class ClaudeClient:
    """Implements `LLMClient` for Anthropic Claude."""

    name = "claude"

    def __init__(self, settings: AnthropicSettings) -> None:
        self._settings = settings
        self.model = settings.model
        self._client: AsyncAnthropic | AsyncAnthropicVertex = _build_client(settings)
        log.info(
            "claude.client.ready",
            provider=settings.provider,
            model=settings.model,
            region=settings.gcp_region if settings.provider == "vertex" else None,
        )

    def new_conversation(self) -> ClaudeConversation:
        return ClaudeConversation()

    def restore_conversation(self, snapshot: Any) -> ClaudeConversation:
        return ClaudeConversation.from_snapshot(snapshot)

    async def turn(
        self,
        conversation: ClaudeConversation,
        *,
        system: str,
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        response = await self._client.messages.create(
            model=self._settings.model,
            max_tokens=self._settings.max_tokens,
            system=_cached_system(system),
            messages=conversation.messages,
            tools=tools or [],
        )
        return _parse_response(response)


def _build_client(settings: AnthropicSettings) -> AsyncAnthropic | AsyncAnthropicVertex:
    if settings.provider == "vertex":
        if not settings.gcp_project_id:
            raise RuntimeError(
                "ANTHROPIC_PROVIDER=vertex requires GCP_PROJECT_ID. "
                "Auth via `gcloud auth application-default login`."
            )
        return AsyncAnthropicVertex(
            project_id=settings.gcp_project_id,
            region=settings.gcp_region,
        )
    return AsyncAnthropic(api_key=settings.api_key.get_secret_value())


def _cached_system(prompt: str) -> list[dict[str, Any]]:
    return [{"type": "text", "text": prompt, "cache_control": {"type": "ephemeral"}}]


def _parse_response(response: Any) -> LLMResponse:
    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []
    for block in getattr(response, "content", []):
        btype = getattr(block, "type", None)
        if btype == "text":
            text_parts.append(getattr(block, "text", "") or "")
        elif btype == "tool_use":
            tool_calls.append(
                ToolCall(
                    id=block.id,
                    name=block.name,
                    arguments=dict(block.input or {}),
                )
            )
    return LLMResponse(
        text="\n".join(t for t in text_parts if t).strip(),
        tool_calls=tool_calls,
        stop_reason=getattr(response, "stop_reason", "other") or "other",
        raw=response,
    )
