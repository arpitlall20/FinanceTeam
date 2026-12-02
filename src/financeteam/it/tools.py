"""Tools for the IT agents (it_ops, security_officer). All read-only."""

from __future__ import annotations

from ..tools.base import Tool, ToolContext, ToolRegistry
from .health import access_review, run_health_checks, usage_report

EMPTY = {"type": "object", "properties": {}}


def register_it_tools(reg: ToolRegistry) -> None:
    reg.register(Tool("system_health", "Run platform health checks: config/SoD, model providers, connectors, "
                      "audit integrity, approval queue, storage.", EMPTY,
                      lambda a, ctx: run_health_checks(ctx.runtime)))
    reg.register(Tool("access_review", "Matrix of every agent's tools/access level and every person's roles, "
                      "plus segregation-of-duties issues.", EMPTY,
                      lambda a, ctx: access_review(ctx.runtime)))
    reg.register(Tool("usage_report", "Model calls and tokens per agent/model (and cost if pricing is configured).",
                      EMPTY, lambda a, ctx: usage_report(ctx.runtime)))
    reg.register(Tool("verify_audit_log", "Verify the hash chain of the audit log (tamper detection).", EMPTY,
                      lambda a, ctx: dict(zip(("intact", "detail"), ctx.runtime.audit.verify()))))
