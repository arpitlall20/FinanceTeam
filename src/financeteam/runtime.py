"""Wires everything together: settings, audit, approvals, ledger, tools, MCP, agents."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import yaml

from .config import Settings, load_settings
from .governance.approvals import ApprovalError, ApprovalStore
from .governance.audit import AuditLog
from .integrations import LedgerConnector, build_ledger
from .integrations.mcp_bridge import load_mcp_tools
from .it.tools import register_it_tools
from .tools.base import ToolContext, ToolRegistry
from .tools.finance import register_finance_tools


@dataclass
class Runtime:
    settings: Settings
    audit: AuditLog
    approvals: ApprovalStore
    ledger: LedgerConnector
    registry: ToolRegistry
    grants: dict[str, list[str]] = field(default_factory=dict)
    integration_warnings: list[str] = field(default_factory=list)

    def tools_for(self, agent: str) -> list[str]:
        return list(self.settings.agent_config(agent).get("tools", [])) + self.grants.get(agent, [])

    def agent(self, name: str):
        from .agents.base import Agent
        return Agent(name, self)

    def workflows(self) -> list[dict[str, Any]]:
        d = self.settings.workflows_dir
        return [yaml.safe_load(p.read_text()) for p in sorted(d.glob("*.yaml"))] if d.exists() else []

    def execute_approved(self, approval_id: str) -> dict[str, Any]:
        """Run an approved action. Only humans reach this, via `financeteam approvals approve`."""
        req = self.approvals.claim_for_execution(approval_id)   # raises unless 'approved'
        try:
            if req["action"] in self.registry:
                ctx = ToolContext(runtime=self, agent=f"approved:{req['requested_by']}", run_id=req["run_id"])
                result = self.registry.execute_approved(req["action"], req["payload"], ctx)
            else:  # sign-offs / exception reviews: the approval itself is the outcome
                result = {"acknowledged": True, "action": req["action"]}
        except Exception as exc:  # noqa: BLE001
            self.approvals.mark_failed(approval_id, str(exc))
            raise ApprovalError(f"Execution failed: {exc}") from exc
        return self.approvals.mark_executed(approval_id, result)


def build_runtime(settings: Settings | None = None, **kwargs: Any) -> Runtime:
    settings = settings or load_settings(**kwargs)
    audit = AuditLog(settings.var_dir)
    registry = ToolRegistry()
    register_finance_tools(registry)
    register_it_tools(registry)
    rt = Runtime(
        settings=settings,
        audit=audit,
        approvals=ApprovalStore(settings.var_dir, settings.policies, settings.org, audit),
        ledger=build_ledger(settings),
        registry=registry,
    )
    rt.grants, rt.integration_warnings = load_mcp_tools(rt)
    return rt
