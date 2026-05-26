"""Google Gemini (Vertex AI) provider — implements `LLMClient`.

Auth: Application Default Credentials. Run once on the host:
    gcloud auth application-default login

We use the unified `google-genai` SDK in Vertex mode. The `global` location
is used because preview Gemini variants are typically only reachable
there for projects that don't have regional access yet.

Tool calling translation
------------------------
Gemini's function calling shape is JSON-Schema-based and very close to
Anthropic's `input_schema`. We map:

  Anthropic                     Gemini
  ─────────────────────────────────────────────────────────────────
  {name, description,           {name, description,
   input_schema: {type, ...}}    parameters: {type, ...}}

Tool calls in the response are surfaced as `parts[].function_call`.
Tool results going back are `parts[].function_response`.
"""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from google import genai
from google.genai import types as gtypes

from copilot.config import LLMSettings
from copilot.logging_config import get_logger
from copilot.orchestration.llm.base import (
    LLMResponse,
    ToolCall,
    ToolResult,
)

log = get_logger(__name__)


# A schema property we strip — Anthropic uses `default` freely, Gemini's strict
# schema validator sometimes objects.
_STRIP_SCHEMA_KEYS = {"default", "examples", "$schema", "additionalProperties"}


@dataclass(slots=True)
class GeminiConversation:
    """Gemini Content-list shape."""

    contents: list[dict[str, Any]] = field(default_factory=list)
    _pending_tool_calls: list[ToolCall] = field(default_factory=list)

    def append_user(self, text: str) -> None:
        self.contents.append({"role": "user", "parts": [{"text": text}]})

    def append_assistant_response(self, response: LLMResponse) -> None:
        # Use the raw SDK Content object so thought parts (including
        # thought_signature) are preserved verbatim.  Gemini rejects history
        # where a functionCall block is missing its thought_signature.
        raw = response.raw
        cand = ((getattr(raw, "candidates", None) or [None])[0]) if raw is not None else None
        content = getattr(cand, "content", None) if cand else None

        if content is not None:
            parts = [
                d
                for p in (getattr(content, "parts", None) or [])
                if (d := _serialize_part(p))
            ]
        else:
            # Fallback: no raw content available — reconstruct best-effort.
            parts = []
            if response.text:
                parts.append({"text": response.text})
            for tc in response.tool_calls:
                parts.append({"functionCall": {"name": tc.name, "args": tc.arguments}})

        if parts:
            self.contents.append({"role": "model", "parts": parts})
        self._pending_tool_calls = list(response.tool_calls)

    def append_tool_results(self, results: list[ToolResult]) -> None:
        parts: list[dict[str, Any]] = []
        for r in results:
            content = r.content
            # Gemini's functionResponse requires the result wrapped under a
            # `response` key with an object payload.
            if not isinstance(content, dict):
                content = {"result": content}
            parts.append(
                {
                    "functionResponse": {
                        "name": r.name,
                        "response": content,
                    }
                }
            )
        if parts:
            # All function responses go in a single user turn.
            self.contents.append({"role": "user", "parts": parts})
        self._pending_tool_calls = []

    def snapshot(self) -> Any:
        return {"provider": "gemini", "contents": self.contents}

    @classmethod
    def from_snapshot(cls, data: Any) -> "GeminiConversation":
        if not data:
            return cls()
        return cls(contents=list(data.get("contents", [])))


class GeminiClient:
    """Implements `LLMClient` for Gemini via Vertex."""

    name = "gemini"

    def __init__(self, settings: LLMSettings) -> None:
        self._settings = settings
        self.model = settings.gemini_model
        self._client = genai.Client(
            vertexai=True,
            project=settings.gcp_project_id,
            location=settings.gcp_region,
        )
        log.info(
            "gemini.client.ready",
            project=settings.gcp_project_id,
            region=settings.gcp_region,
            model=settings.gemini_model,
        )

    def new_conversation(self) -> GeminiConversation:
        return GeminiConversation()

    def restore_conversation(self, snapshot: Any) -> GeminiConversation:
        return GeminiConversation.from_snapshot(snapshot)

    async def turn(
        self,
        conversation: GeminiConversation,
        *,
        system: str,
        tools: list[dict[str, Any]],
    ) -> LLMResponse:
        function_declarations = [_anthropic_to_gemini_tool(t) for t in tools]
        gemini_tools = (
            [gtypes.Tool(function_declarations=function_declarations)]
            if function_declarations
            else None
        )
        config = gtypes.GenerateContentConfig(
            system_instruction=system,
            tools=gemini_tools,
            max_output_tokens=self._settings.max_tokens,
        )
        response = await self._client.aio.models.generate_content(
            model=self._settings.gemini_model,
            contents=conversation.contents,
            config=config,
        )
        return _parse_response(response)


# ── translation helpers ───────────────────────────────────────────────


def _serialize_part(p: Any) -> dict[str, Any]:
    """Serialize a Gemini SDK Part to a dict.

    Thought parts carry a `thought_signature` that Gemini validates on replay —
    omitting it causes a 400 INVALID_ARGUMENT on the next turn.
    """
    d: dict[str, Any] = {}
    # Thought metadata — preserve exactly as returned by the API.
    thought = getattr(p, "thought", None)
    if thought:
        d["thought"] = thought
    sig = getattr(p, "thought_signature", None)
    if sig:
        d["thought_signature"] = sig
    # Text (may accompany a thought or stand alone).
    text = getattr(p, "text", None)
    if text:
        d["text"] = text
    # Function call (camelCase to match existing convention in this file).
    fc = getattr(p, "function_call", None)
    if fc is not None:
        d["functionCall"] = {"name": fc.name, "args": _args_to_dict(fc.args)}
    return d


def _anthropic_to_gemini_tool(tool: dict[str, Any]) -> dict[str, Any]:
    """Map an Anthropic-style tool schema to Gemini's `FunctionDeclaration`."""
    return {
        "name": tool["name"],
        "description": tool.get("description", ""),
        "parameters": _clean_schema(tool.get("input_schema", {"type": "object"})),
    }


def _clean_schema(schema: Any) -> Any:
    """Strip JSON-Schema keys Gemini's validator rejects."""
    if isinstance(schema, dict):
        return {
            k: _clean_schema(v)
            for k, v in schema.items()
            if k not in _STRIP_SCHEMA_KEYS
        }
    if isinstance(schema, list):
        return [_clean_schema(x) for x in schema]
    return schema


def _parse_response(response: Any) -> LLMResponse:
    text_parts: list[str] = []
    tool_calls: list[ToolCall] = []

    candidates = getattr(response, "candidates", None) or []
    cand = candidates[0] if candidates else None
    finish = getattr(cand, "finish_reason", None) if cand else None

    content = getattr(cand, "content", None) if cand else None
    parts = getattr(content, "parts", None) or [] if content else []
    for p in parts:
        text = getattr(p, "text", None)
        fc = getattr(p, "function_call", None)
        if text:
            text_parts.append(text)
        elif fc:
            tool_calls.append(
                ToolCall(
                    id=f"call_{uuid.uuid4().hex[:12]}",
                    name=fc.name,
                    arguments=_args_to_dict(fc.args),
                )
            )

    # Translate finish reason → orchestrator vocabulary.
    if tool_calls:
        stop = "tool_use"
    else:
        finish_str = str(finish or "").upper()
        if finish_str in ("STOP", "FINISH_REASON_STOP"):
            stop = "end_turn"
        elif "MAX_TOKENS" in finish_str:
            stop = "max_tokens"
        else:
            stop = "end_turn" if text_parts else "other"

    return LLMResponse(
        text="\n".join(t for t in text_parts if t).strip(),
        tool_calls=tool_calls,
        stop_reason=stop,
        raw=response,
    )


def _args_to_dict(args: Any) -> dict[str, Any]:
    if args is None:
        return {}
    if isinstance(args, dict):
        return dict(args)
    # google-genai may surface a proto Struct; coerce via JSON.
    try:
        return json.loads(json.dumps(args, default=lambda o: dict(o) if hasattr(o, "items") else str(o)))
    except (TypeError, ValueError):
        return {}
