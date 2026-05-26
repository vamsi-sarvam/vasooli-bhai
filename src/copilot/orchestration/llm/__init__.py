"""LLM provider abstraction.

Public API:
    LLMResponse, ToolCall, ToolResult, LLMClient, Conversation  — from `base`
    build_llm_client(settings)                                  — factory

Selecting a provider is config-driven via `LLM_PROVIDER`:
    "claude"  → Anthropic Claude (direct or vertex)
    "gemini"  → Google Gemini on Vertex
"""

from __future__ import annotations

from copilot.config import Settings
from copilot.orchestration.llm.base import (
    Conversation,
    LLMClient,
    LLMResponse,
    ToolCall,
    ToolResult,
)


def build_llm_client(settings: Settings) -> LLMClient:
    """Construct the configured LLM client.

    Raises if neither provider is fully configured.
    """
    provider = settings.llm.provider
    if provider == "gemini":
        from copilot.orchestration.llm.gemini import GeminiClient

        if not settings.llm.gcp_project_id:
            raise RuntimeError("LLM_PROVIDER=gemini requires GCP_PROJECT_ID")
        return GeminiClient(settings.llm)

    if provider == "claude":
        from copilot.orchestration.llm.claude import ClaudeClient

        if not settings.anthropic.enabled:
            raise RuntimeError(
                "LLM_PROVIDER=claude but Anthropic settings are not configured."
            )
        return ClaudeClient(settings.anthropic)

    raise ValueError(f"unknown LLM_PROVIDER: {provider!r}")


__all__ = [
    "LLMClient",
    "LLMResponse",
    "ToolCall",
    "ToolResult",
    "Conversation",
    "build_llm_client",
]
