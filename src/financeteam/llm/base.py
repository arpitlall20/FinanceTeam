"""Provider-neutral interface for language models.

Agents only ever talk to `LLMProvider`. To add a new model vendor, implement `complete()`
and register the type in `registry.py` — no agent code changes.

Neutral message format (list of {"role": "user"|"assistant", "content": [blocks]}):
    {"type": "text", "text": "..."}
    {"type": "tool_call", "id": "...", "name": "...", "input": {...}}          (assistant)
    {"type": "tool_result", "tool_call_id": "...", "content": "...", "is_error": bool}  (user)
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolCall:
    id: str
    name: str
    input: dict[str, Any]


@dataclass
class LLMResponse:
    text: str
    tool_calls: list[ToolCall] = field(default_factory=list)
    usage: dict[str, int] = field(default_factory=dict)   # input_tokens, output_tokens
    model: str = ""

    @property
    def wants_tools(self) -> bool:
        return bool(self.tool_calls)


class LLMProvider(ABC):
    name: str = "base"

    @abstractmethod
    def complete(
        self,
        *,
        system: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
        model: str,
        max_tokens: int = 4096,
        temperature: float | None = None,
    ) -> LLMResponse:
        """Run one model turn. `tools` items are {"name", "description", "input_schema"}.
        `temperature` is optional: providers send it only when set."""

    def health_check(self) -> tuple[bool, str]:
        return True, "ok"
