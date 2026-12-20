"""Tool calling for providers that only speak text.

The subscription CLIs do not accept a caller's tool schema, so Ray describes its
tools in the prompt and reads the request back out of the reply. The model still
decides nothing about whether a tool runs: what comes out of here is the same
``ToolCall`` a native API returns, and it meets the same approval gate (ADR-0014).
"""

import json
import re
from collections.abc import Sequence

from ray.llm.base import ToolCall, ToolSpec

_START = re.compile(r'(?:^|\n)[ \t]*(?:```(?:json)?\s*)?\{\s*"tool"\s*:')
# What an unfinished line could still turn into: the same shape, cut short anywhere.
_MAYBE = re.compile(
    r"[ \t]*(?:`{1,3}(?:j(?:s(?:o(?:n)?)?)?)?\s*)?"
    r"""(?:\{\s*(?:"(?:t(?:o(?:o(?:l"?\s*)?)?)?)?)?)?"""
)


def instructions(tools: Sequence[ToolSpec]) -> str:
    lines = [f"- {tool.name}({_arguments(tool)}): {tool.description}" for tool in tools]
    return (
        "## Tools\n\n"
        "These are the only tools that act for the user. Any tools of your own (planning, "
        "shell, files, search) do nothing for them, so use these instead and never say one of "
        "these is unavailable. To use one, reply with only this JSON and nothing else, one "
        "object per line:\n"
        '{"tool": "name", "arguments": {}}\n'
        "The result arrives in the next message. Arguments marked * are required. Use a "
        "tool only when the answer depends on it; otherwise just answer. Never describe a "
        "tool as used unless its result is in this conversation.\n\n" + "\n".join(lines)
    )


def _arguments(tool: ToolSpec) -> str:
    properties = tool.parameters.get("properties")
    required = tool.parameters.get("required")
    if not isinstance(properties, dict):
        return ""
    needed = required if isinstance(required, list) else []
    parts: list[str] = []
    for name, schema in properties.items():
        detail = schema if isinstance(schema, dict) else {}
        choices = detail.get("enum")
        kind = "|".join(map(str, choices)) if choices else str(detail.get("type", "string"))
        parts.append(f"{name}{'*' if name in needed else ''}: {kind}")
    return ", ".join(parts)


class ToolCallFilter:
    """Lets prose through as it streams and holds back anything shaped like a call."""

    def __init__(self, tools: Sequence[ToolSpec]) -> None:
        self._names = {tool.name for tool in tools}
        self._pending = ""
        self._holding = False

    def feed(self, text: str) -> str:
        self._pending += text
        if self._holding:
            return ""
        match = _START.search(self._pending)
        if match:
            self._holding = True
            visible, self._pending = self._pending[: match.start()], self._pending[match.start() :]
            return visible
        # Keep back the tail that might be the beginning of a call.
        cut = len(self._pending)
        for start in (self._pending.rfind("\n```"), self._pending.rfind("\n"), -1):
            if start < -1:
                continue
            if _MAYBE.fullmatch(self._pending[start + 1 :]):
                cut = max(start, 0)
                break
        visible, self._pending = self._pending[:cut], self._pending[cut:]
        return visible

    def finish(self) -> tuple[str, tuple[ToolCall, ...]]:
        """The calls found, and any held text that turned out to be prose."""
        if not self._holding:
            return self._pending, ()
        decoder = json.JSONDecoder()
        calls: list[ToolCall] = []
        position = 0
        while (start := self._pending.find("{", position)) != -1:
            try:
                value, position = decoder.raw_decode(self._pending, start)
            except ValueError:
                position = start + 1
                continue
            if isinstance(value, dict) and value.get("tool") in self._names:
                arguments = value.get("arguments")
                calls.append(
                    ToolCall(
                        name=str(value["tool"]),
                        arguments=arguments if isinstance(arguments, dict) else {},
                    )
                )
        return ("", tuple(calls)) if calls else (self._pending, ())
