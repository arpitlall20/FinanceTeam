"""Tool registry with access levels.

    READ      – no side effects
    INTERNAL  – writes only FinanceTeam's own records (findings, notes)
    WRITE     – changes an external system. Never executed by an agent: the registry turns
                the call into an approval request, and it runs only after humans approve.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from ..runtime import Runtime


class Access(str, Enum):
    READ = "read"
    INTERNAL = "internal"
    WRITE = "write"


@dataclass
class ToolContext:
    runtime: "Runtime"
    agent: str
    run_id: str | None = None


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    func: Callable[[dict[str, Any], ToolContext], Any]
    access: Access = Access.READ
    source: str = "builtin"                                   # builtin | connector | mcp:<server>
    validator: Callable[[dict[str, Any]], str | None] | None = None   # returns error message or None
    amount_fn: Callable[[dict[str, Any]], float | None] | None = None  # for approval thresholds
    summary_fn: Callable[[dict[str, Any]], str] | None = None

    def schema(self) -> dict[str, Any]:
        desc = self.description
        if self.access == Access.WRITE:
            desc += " NOTE: this action is queued for human approval and is not executed immediately."
        return {"name": self.name, "description": desc, "input_schema": self.input_schema}


class ToolError(Exception):
    pass


@dataclass
class ToolRegistry:
    tools: dict[str, Tool] = field(default_factory=dict)

    def register(self, tool: Tool) -> None:
        if tool.name in self.tools:
            raise ValueError(f"Tool '{tool.name}' already registered")
        self.tools[tool.name] = tool

    def get(self, name: str) -> Tool:
        if name not in self.tools:
            raise ToolError(f"Unknown tool '{name}'")
        return self.tools[name]

    def __contains__(self, name: str) -> bool:
        return name in self.tools

    def schemas(self, names: list[str]) -> list[dict[str, Any]]:
        return [self.tools[n].schema() for n in names if n in self.tools]

    def execute(self, name: str, args: dict[str, Any], ctx: ToolContext, allowed: list[str]) -> str:
        """Run a tool for an agent. Returns a JSON string for the model."""
        if name not in allowed:
            raise ToolError(f"Agent '{ctx.agent}' is not permitted to use '{name}'")
        tool = self.get(name)
        missing = [k for k in tool.input_schema.get("required", []) if k not in args]
        if missing:
            raise ToolError(f"Missing required input(s): {missing}")
        if tool.validator and (err := tool.validator(args)):
            raise ToolError(err)

        if tool.access == Access.WRITE:
            req = ctx.runtime.request_approval(
                action=name,
                requested_by=ctx.agent,
                payload=args,
                summary=tool.summary_fn(args) if tool.summary_fn else f"{name} requested by {ctx.agent}",
                amount=tool.amount_fn(args) if tool.amount_fn else None,
                run_id=ctx.run_id,
            )
            return json.dumps({
                "status": "pending_approval",
                "approval_id": req["id"],
                "required": req["rule"],
                "agent_review": (req.get("agent_review") or {}).get("recommendation"),
                "message": "Not executed. Queued for the final approver with a detailed brief.",
            })
        return json.dumps(tool.func(args, ctx), default=str)

    def execute_approved(self, name: str, args: dict[str, Any], ctx: ToolContext) -> Any:
        """Called by the runtime only after an approval reaches 'approved'."""
        return self.get(name).func(args, ctx)
