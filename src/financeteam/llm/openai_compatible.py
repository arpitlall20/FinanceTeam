"""Any OpenAI-compatible chat-completions endpoint (OpenAI, Azure OpenAI, Ollama, vLLM, ...).

Uses plain HTTP so no vendor SDK is required.
"""

from __future__ import annotations

import json
import os
from typing import Any

import requests

from .base import LLMProvider, LLMResponse, ToolCall


class OpenAICompatibleProvider(LLMProvider):
    name = "openai_compatible"

    def __init__(self, api_key_env: str = "OPENAI_API_KEY", base_url_env: str = "OPENAI_BASE_URL",
                 default_base_url: str = "https://api.openai.com/v1", max_tokens: int = 4096, **_: Any):
        self.api_key_env = api_key_env
        self.base_url = (os.environ.get(base_url_env) or default_base_url).rstrip("/")
        self.default_max_tokens = max_tokens

    def health_check(self) -> tuple[bool, str]:
        if not os.environ.get(self.api_key_env):
            return False, f"{self.api_key_env} not set"
        return True, f"API key present ({self.base_url})"

    @staticmethod
    def _to_openai(system: str, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = [{"role": "system", "content": system}]
        for m in messages:
            texts = [b["text"] for b in m["content"] if b["type"] == "text"]
            calls = [b for b in m["content"] if b["type"] == "tool_call"]
            results = [b for b in m["content"] if b["type"] == "tool_result"]
            if m["role"] == "assistant":
                msg: dict[str, Any] = {"role": "assistant", "content": "\n".join(texts) or None}
                if calls:
                    msg["tool_calls"] = [
                        {"id": c["id"], "type": "function",
                         "function": {"name": c["name"], "arguments": json.dumps(c["input"])}}
                        for c in calls
                    ]
                out.append(msg)
            else:
                for r in results:
                    out.append({"role": "tool", "tool_call_id": r["tool_call_id"], "content": r["content"]})
                # PDFs: most OpenAI-compatible endpoints can't read them, so send the extracted text
                texts += [f'<attachment name="{b.get("name")}">\n{b.get("fallback_text", "")}\n</attachment>'
                          for b in m["content"] if b["type"] == "document"]
                images = [b for b in m["content"] if b["type"] == "image"]
                if images:
                    parts: list[dict[str, Any]] = [{"type": "text", "text": "\n".join(texts)}] if texts else []
                    parts += [{"type": "image_url", "image_url": {"url": f"data:{b['media_type']};base64,{b['data']}"}}
                              for b in images]
                    out.append({"role": "user", "content": parts})
                elif texts:
                    out.append({"role": "user", "content": "\n".join(texts)})
        return out

    def complete(self, *, system, messages, tools, model, max_tokens=None, temperature=None) -> LLMResponse:
        key = os.environ.get(self.api_key_env)
        if not key:
            raise RuntimeError(f"{self.api_key_env} is not set")
        body: dict[str, Any] = {
            "model": model,
            "messages": self._to_openai(system, messages),
            "max_tokens": max_tokens or self.default_max_tokens,
        }
        if temperature is not None:
            body["temperature"] = temperature
        if tools:
            body["tools"] = [
                {"type": "function",
                 "function": {"name": t["name"], "description": t["description"], "parameters": t["input_schema"]}}
                for t in tools
            ]
        r = requests.post(f"{self.base_url}/chat/completions", json=body,
                          headers={"Authorization": f"Bearer {key}"}, timeout=120)
        r.raise_for_status()
        data = r.json()
        msg = data["choices"][0]["message"]
        calls = [
            ToolCall(id=c["id"], name=c["function"]["name"],
                     input=json.loads(c["function"].get("arguments") or "{}"))
            for c in msg.get("tool_calls") or []
        ]
        usage = data.get("usage", {})
        return LLMResponse(
            text=msg.get("content") or "",
            tool_calls=calls,
            usage={"input_tokens": usage.get("prompt_tokens", 0), "output_tokens": usage.get("completion_tokens", 0)},
            model=model,
        )
