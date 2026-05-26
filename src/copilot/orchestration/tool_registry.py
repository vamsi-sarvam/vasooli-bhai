"""Tool registry — maps tool names to async callables and emits Anthropic schemas."""

from __future__ import annotations

import traceback
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable

from copilot.logging_config import get_logger

_log = get_logger(__name__)

ToolFn = Callable[[dict[str, Any]], Awaitable[Any]]


@dataclass(slots=True)
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    fn: ToolFn


@dataclass(slots=True)
class ToolRegistry:
    tools: dict[str, Tool] = field(default_factory=dict)

    def register(
        self,
        *,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        fn: ToolFn,
    ) -> None:
        if name in self.tools:
            raise ValueError(f"tool {name!r} already registered")
        self.tools[name] = Tool(name=name, description=description, input_schema=input_schema, fn=fn)

    def to_anthropic_schemas(self) -> list[dict[str, Any]]:
        return [
            {
                "name": t.name,
                "description": t.description,
                "input_schema": t.input_schema,
            }
            for t in self.tools.values()
        ]

    async def invoke(self, name: str, args: dict[str, Any]) -> Any:
        if name not in self.tools:
            return {"error": f"unknown tool: {name}"}
        try:
            return await self.tools[name].fn(args)
        except Exception as exc:
            # Return the error as a structured result so the LLM can read it,
            # diagnose, and self-heal — instead of crashing the whole turn.
            tb = traceback.format_exc()
            _log.error("tool.invoke.error", tool=name, error=str(exc), exc_info=True)
            return {
                "error": f"{type(exc).__name__}: {exc}",
                "tool": name,
                "traceback": tb,
                "hint": "Call copilot_read_logs to see full context, then retry with the corrected approach.",
            }
