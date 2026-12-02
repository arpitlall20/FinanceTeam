"""Wires everything together: settings, audit, approvals, ledger, tools, MCP, agents."""

from __future__ import annotations

import json
import re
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
from .tools.file_tools import register_file_tools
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

    def request_approval(self, *, action: str, requested_by: str, payload: dict[str, Any], summary: str,
                         amount: float | None = None, run_id: str | None = None) -> dict[str, Any]:
        """Create an approval request, attach its detailed brief, and have the reviewing agent
        (e.g. the Financial Controller agent) recommend a decision. Final approval is a person's."""
        from .governance.brief import build_brief

        req = self.approvals.request(action=action, requested_by=requested_by, payload=payload,
                                     summary=summary, amount=amount, run_id=run_id)
        req = self.approvals.attach(req["id"], "brief", build_brief(self, req))
        reviewer = req["rule"].get("agent_review")
        if reviewer:
            req = self.approvals.attach(req["id"], "agent_review", self._agent_review(req, reviewer))
        return req

    def _agent_review(self, req: dict[str, Any], reviewer: str) -> dict[str, Any]:
        if reviewer == req["requested_by"]:          # nobody reviews their own request
            reviewer = "auditor" if req["requested_by"] != "auditor" else ""
        if not reviewer or reviewer not in self.settings.agent_names():
            return {"agent": None, "recommendation": "UNAVAILABLE", "reasons": ["No eligible reviewer agent"]}
        task = (f"Review approval request {req['id']} ({req['action']}) before the final approver decides. "
                'Use the brief and your tools. End with a JSON object: {"recommendation": "APPROVE" | '
                '"REJECT" | "NEEDS_INFO", "reasons": ["..."], "questions_for_approver": ["..."]}')
        context = json.dumps({"summary": req["summary"], "amount": req.get("amount"), "payload": req["payload"],
                              "brief": req.get("brief")}, default=str, indent=1)
        try:
            res = self.agent(reviewer).run(task, context=context, run_id=req.get("run_id"))
        except Exception as exc:  # noqa: BLE001 — a failed review must not block the request
            return {"agent": reviewer, "recommendation": "UNAVAILABLE", "reasons": [f"Review failed: {exc}"]}
        parsed: dict[str, Any] = {}
        for m in reversed(list(re.finditer(r"\{[^{}]*\"recommendation\"[^{}]*\}", res.text, re.S))):
            try:
                parsed = json.loads(m.group(0))
                break
            except ValueError:
                continue
        rec = str(parsed.get("recommendation", "UNCLEAR")).upper()
        return {
            "agent": reviewer,
            "title": self.settings.agent_config(reviewer).get("title"),
            "role": self.settings.agent_config(reviewer).get("holds_role"),
            "recommendation": rec if rec in {"APPROVE", "REJECT", "NEEDS_INFO"} else "UNCLEAR",
            "reasons": parsed.get("reasons", []),
            "questions": parsed.get("questions_for_approver", []),
            "notes": res.text,
        }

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
    register_file_tools(registry)
    rt = Runtime(
        settings=settings,
        audit=audit,
        approvals=ApprovalStore(settings.var_dir, settings.policies, settings.org, audit),
        ledger=build_ledger(settings),
        registry=registry,
    )
    rt.grants, rt.integration_warnings = load_mcp_tools(rt)
    return rt
