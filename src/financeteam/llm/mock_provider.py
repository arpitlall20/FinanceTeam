"""Deterministic offline provider for tests and demos (no API key, no network).

Behaviour:
  1. First turn: calls every tool whose required inputs it can fill (period / prior_period).
  2. If a tool result contains "suggested_entries" and post_journal_entry is available,
     proposes those entries (which the governance layer turns into approval requests).
  3. Then answers with a plain summary of the tool results. If the task asks for a
     verdict JSON it appends {"verdict": "PASS", ...}; for a reviewer recommendation it
     appends {"recommendation": "APPROVE", ...}.
"""

from __future__ import annotations

import json
import re
from typing import Any

from .base import LLMProvider, LLMResponse, ToolCall

FILLABLE = {"period", "prior_period"}


def _prior(period: str) -> str:
    y, m = map(int, period.split("-"))
    y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return f"{y:04d}-{m:02d}"


class MockProvider(LLMProvider):
    name = "mock"

    def __init__(self, **_: Any):
        self._n = 0

    def _id(self) -> str:
        self._n += 1
        return f"mock_call_{self._n}"

    def complete(self, *, system, messages, tools, model, max_tokens=None, temperature=None) -> LLMResponse:
        first_text = " ".join(b.get("text", "") for b in messages[0]["content"] if b["type"] == "text")
        m = re.search(r"\b(\d{4}-\d{2})\b", first_text)
        period = m.group(1) if m else "2026-11"
        tool_by_name = {t["name"]: t for t in tools}
        assistant_turns = [x for x in messages if x["role"] == "assistant"]
        prior_calls = [b for x in assistant_turns for b in x["content"] if b["type"] == "tool_call"]
        usage = {"input_tokens": len(json.dumps(messages)) // 4, "output_tokens": 50}

        # 1) first turn: gather data
        if not assistant_turns:
            calls = []
            for t in tools:
                required = set(t["input_schema"].get("required", []))
                if required <= FILLABLE:
                    args = {"period": period, "prior_period": _prior(period)}
                    calls.append(ToolCall(self._id(), t["name"], {k: args[k] for k in required}))
            if calls:
                return LLMResponse(text="Gathering data.", tool_calls=calls, usage=usage, model="mock")

        # collect all tool results seen so far
        results: list[str] = [b["content"] for x in messages if x["role"] == "user"
                              for b in x["content"] if b["type"] == "tool_result"]

        # 2) propose suggested journal entries once
        if "post_journal_entry" in tool_by_name and not any(c["name"] == "post_journal_entry" for c in prior_calls):
            calls = []
            for r in results:
                try:
                    data = json.loads(r)
                except (ValueError, TypeError):
                    continue
                for entry in (data.get("suggested_entries") or []) if isinstance(data, dict) else []:
                    calls.append(ToolCall(self._id(), "post_journal_entry", entry))
            if calls:
                return LLMResponse(text="Proposing adjusting entries.", tool_calls=calls, usage=usage, model="mock")

        # 2b) if asked to create a spreadsheet/document and the tool exists, make one once
        if "create_file" in tool_by_name and not any(c["name"] == "create_file" for c in prior_calls) \
                and re.search(r"\b(excel|spreadsheet|xlsx|workbook|document|docx|word|report|csv)\b", first_text, re.I):
            return LLMResponse(text="Creating the file.", usage=usage, model="mock", tool_calls=[ToolCall(
                self._id(), "create_file", {
                    "filename": f"mock_output_{period}", "format": "xlsx", "title": f"Summary {period}",
                    "sheets": [{"name": "Summary", "columns": ["Item", "Value"],
                                "rows": [["Period", period], ["Tool results used", len(results)]]}]})])

        # 3) final answer
        lines = [f"[mock model] Summary for {period}:"]
        for r in results:
            lines.append("- " + (r if len(r) <= 400 else r[:400] + " …"))
        seen = [b.get("name") or b.get("attachment") for b in messages[0]["content"]
                if b["type"] in ("image", "document") or b.get("attachment")]
        if seen:
            lines.append(f"- Read {len(seen)} attachment(s): {', '.join(seen)}")
        if len(lines) == 1:
            lines.append("- No tool data was needed for this task.")
        text = "\n".join(lines)
        if '"verdict"' in first_text or '"verdict"' in system:
            text += '\n\n{"verdict": "PASS", "findings": []}'
        elif '"recommendation"' in first_text or '"recommendation"' in system:
            text += ('\n\n{"recommendation": "APPROVE", "reasons": ["[mock] Balanced, evidence cited, '
                     'not a duplicate."], "questions_for_approver": []}')
        return LLMResponse(text=text, usage=usage, model="mock")
