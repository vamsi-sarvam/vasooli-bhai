"""Tests for the Gemini provider — schema translation + response parsing.

We don't hit Vertex here; we exercise the pure-functional pieces.
"""

from __future__ import annotations

from copilot.orchestration.llm.gemini import (
    GeminiConversation,
    _anthropic_to_gemini_tool,
    _clean_schema,
    _parse_response,
)
from copilot.orchestration.llm.base import LLMResponse, ToolResult


def test_clean_schema_strips_rejected_keys():
    schema = {
        "type": "object",
        "default": "ignored",
        "additionalProperties": False,
        "properties": {
            "x": {"type": "integer", "default": 0, "examples": [1, 2]},
        },
    }
    cleaned = _clean_schema(schema)
    assert "default" not in cleaned
    assert "additionalProperties" not in cleaned
    assert "default" not in cleaned["properties"]["x"]
    assert "examples" not in cleaned["properties"]["x"]
    assert cleaned["properties"]["x"]["type"] == "integer"


def test_anthropic_to_gemini_tool():
    anthropic_tool = {
        "name": "metabase_search",
        "description": "search",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
    }
    g = _anthropic_to_gemini_tool(anthropic_tool)
    assert g["name"] == "metabase_search"
    assert g["description"] == "search"
    assert g["parameters"]["type"] == "object"
    assert g["parameters"]["properties"]["query"]["type"] == "string"
    assert "input_schema" not in g


def test_conversation_round_trip():
    conv = GeminiConversation()
    conv.append_user("hello")
    assert conv.contents[0] == {"role": "user", "parts": [{"text": "hello"}]}

    # Simulate an assistant tool-call turn
    from copilot.orchestration.llm.base import ToolCall

    resp = LLMResponse(
        text="",
        tool_calls=[ToolCall(id="abc", name="metabase_search", arguments={"query": "x"})],
        stop_reason="tool_use",
        raw=None,
    )
    conv.append_assistant_response(resp)
    assert conv.contents[1]["role"] == "model"
    assert conv.contents[1]["parts"][0]["functionCall"]["name"] == "metabase_search"

    conv.append_tool_results(
        [ToolResult(tool_call_id="abc", name="metabase_search", content={"rows": [1, 2]})]
    )
    last = conv.contents[-1]
    assert last["role"] == "user"
    assert last["parts"][0]["functionResponse"]["name"] == "metabase_search"
    assert last["parts"][0]["functionResponse"]["response"] == {"rows": [1, 2]}


def test_conversation_wraps_non_dict_tool_result():
    conv = GeminiConversation()
    conv.append_tool_results(
        [ToolResult(tool_call_id="a", name="x", content="just a string")]
    )
    fr = conv.contents[0]["parts"][0]["functionResponse"]
    assert fr["response"] == {"result": "just a string"}


def test_conversation_snapshot_round_trip():
    conv = GeminiConversation()
    conv.append_user("hi")
    snap = conv.snapshot()
    restored = GeminiConversation.from_snapshot(snap)
    assert restored.contents == conv.contents


class _FakeFunctionCall:
    def __init__(self, name, args):
        self.name = name
        self.args = args


class _FakePart:
    def __init__(self, *, text=None, function_call=None):
        self.text = text
        self.function_call = function_call


class _FakeContent:
    def __init__(self, parts):
        self.parts = parts


class _FakeCandidate:
    def __init__(self, content, finish_reason):
        self.content = content
        self.finish_reason = finish_reason


class _FakeResponse:
    def __init__(self, candidates):
        self.candidates = candidates


def test_parse_response_text_only():
    r = _FakeResponse(
        [_FakeCandidate(_FakeContent([_FakePart(text="hello world")]), "STOP")]
    )
    out = _parse_response(r)
    assert out.text == "hello world"
    assert out.tool_calls == []
    assert out.stop_reason == "end_turn"


def test_parse_response_tool_call():
    r = _FakeResponse(
        [
            _FakeCandidate(
                _FakeContent(
                    [
                        _FakePart(
                            function_call=_FakeFunctionCall(
                                "metabase_search", {"query": "idfc"}
                            )
                        )
                    ]
                ),
                "STOP",
            )
        ]
    )
    out = _parse_response(r)
    assert out.stop_reason == "tool_use"
    assert len(out.tool_calls) == 1
    assert out.tool_calls[0].name == "metabase_search"
    assert out.tool_calls[0].arguments == {"query": "idfc"}


def test_parse_response_max_tokens():
    r = _FakeResponse([_FakeCandidate(_FakeContent([]), "MAX_TOKENS")])
    out = _parse_response(r)
    assert out.stop_reason == "max_tokens"
