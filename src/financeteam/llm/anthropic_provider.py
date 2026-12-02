"""Claude via the Anthropic Messages API (default provider)."""

from __future__ import annotations

import os
from typing import Any

from .base import LLMProvider, LLMResponse, ToolCall


class AnthropicProvider(LLMProvider):
    name = "anthropic"

    def __init__(self, api_key_env: str = "ANTHROPIC_API_KEY", max_tokens: int = 4096, **_: Any):
        self.api_key_env = api_key_env
        self.default_max_tokens = max_tokens
        self._client = None

    @property
    def client(self):
        if self._client is None:
            try:
                import anthropic
            except ImportError as exc:  # pragma: no cover
                raise RuntimeError("Install the Claude SDK: pip install -e '.[anthropic]'") from exc
            key = os.environ.get(self.api_key_env)
            if not key:
                raise RuntimeError(f"{self.api_key_env} is not set (see .env.example)")
            self._client = anthropic.Anthropic(api_key=key)
        return self._client

    def health_check(self) -> tuple[bool, str]:
        if not os.environ.get(self.api_key_env):
            return False, f"{self.api_key_env} not set"
        try:
            import anthropic  # noqa: F401
        except ImportError:
            return False, "anthropic SDK not installed (pip install -e '.[anthropic]')"
        return True, "API key present"

    @staticmethod
    def _to_anthropic(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out = []
        for m in messages:
            blocks = []
            for b in m["content"]:
                if b["type"] == "text":
                    blocks.append({"type": "text", "text": b["text"]})
                elif b["type"] == "image":
                    blocks.append({"type": "image", "source": {"type": "base64", "media_type": b["media_type"],
                                                               "data": b["data"]}})
                elif b["type"] == "document":
                    blocks.append({"type": "document", "title": b.get("name", "document"),
                                   "source": {"type": "base64", "media_type": b["media_type"], "data": b["data"]}})
                elif b["type"] == "tool_call":
                    blocks.append({"type": "tool_use", "id": b["id"], "name": b["name"], "input": b["input"]})
                elif b["type"] == "tool_result":
                    blocks.append({"type": "tool_result", "tool_use_id": b["tool_call_id"],
                                   "content": b["content"], "is_error": b.get("is_error", False)})
            out.append({"role": m["role"], "content": blocks})
        return out

    def complete(self, *, system, messages, tools, model, max_tokens=None, temperature=None) -> LLMResponse:
        kwargs: dict[str, Any] = dict(
            model=model,
            system=system,
            messages=self._to_anthropic(messages),
            max_tokens=max_tokens or self.default_max_tokens,
        )
        if temperature is not None:
            kwargs["temperature"] = temperature
        if tools:
            kwargs["tools"] = tools
        try:
            resp = self.client.messages.create(**kwargs)
        except TypeError as exc:
            # Newer SDK/model versions drop sampling settings; retry without them.
            if "temperature" not in str(exc) or "temperature" not in kwargs:
                raise
            kwargs.pop("temperature")
            resp = self.client.messages.create(**kwargs)
        text_parts, calls = [], []
        for block in resp.content:
            if block.type == "text":
                text_parts.append(block.text)
            elif block.type == "tool_use":
                calls.append(ToolCall(id=block.id, name=block.name, input=dict(block.input or {})))
        return LLMResponse(
            text="\n".join(text_parts),
            tool_calls=calls,
            usage={"input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens},
            model=model,
        )
