"""Tests for ClaudeClient provider selection (direct vs vertex)."""

from __future__ import annotations

import pytest
from anthropic import AsyncAnthropic, AsyncAnthropicVertex

from copilot.config import AnthropicSettings
from copilot.orchestration.llm.claude import ClaudeClient


def test_direct_provider_uses_async_anthropic():
    s = AnthropicSettings(
        ANTHROPIC_PROVIDER="direct",
        ANTHROPIC_API_KEY="sk-test",
        ANTHROPIC_MODEL="claude-opus-4-7",
    )
    c = ClaudeClient(s)
    assert isinstance(c._client, AsyncAnthropic)  # noqa: SLF001
    assert not isinstance(c._client, AsyncAnthropicVertex)  # noqa: SLF001


def test_vertex_provider_uses_async_anthropic_vertex():
    s = AnthropicSettings(
        ANTHROPIC_PROVIDER="vertex",
        GCP_PROJECT_ID="sarvam-prod",
        GCP_REGION="us-east5",
        ANTHROPIC_MODEL="claude-opus-4-7@20260301",
    )
    c = ClaudeClient(s)
    assert isinstance(c._client, AsyncAnthropicVertex)  # noqa: SLF001


def test_vertex_without_project_id_raises():
    s = AnthropicSettings(
        ANTHROPIC_PROVIDER="vertex",
        GCP_PROJECT_ID="",
    )
    with pytest.raises(RuntimeError, match="GCP_PROJECT_ID"):
        ClaudeClient(s)


def test_enabled_flag_per_provider():
    assert not AnthropicSettings(ANTHROPIC_PROVIDER="direct", ANTHROPIC_API_KEY="").enabled
    assert AnthropicSettings(ANTHROPIC_PROVIDER="direct", ANTHROPIC_API_KEY="k").enabled
    assert not AnthropicSettings(ANTHROPIC_PROVIDER="vertex", GCP_PROJECT_ID="").enabled
    assert AnthropicSettings(ANTHROPIC_PROVIDER="vertex", GCP_PROJECT_ID="p").enabled
