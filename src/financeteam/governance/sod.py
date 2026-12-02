"""Segregation-of-duties and configuration checks.

Run automatically before every workflow and by `financeteam it access-review`.
Errors block execution; warnings are reported to the CTO/Security Officer.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..config import Settings
    from ..tools.base import ToolRegistry


@dataclass
class Issue:
    level: str        # "error" | "warning"
    code: str
    message: str

    def __str__(self) -> str:
        return f"[{self.level.upper()}] {self.code}: {self.message}"


def validate(settings: "Settings", registry: "ToolRegistry",
             workflows: list[dict[str, Any]] | None = None) -> list[Issue]:
    from ..tools.base import Access

    issues: list[Issue] = []
    roles = set(settings.org.get("roles", {}))

    # --- agents ---------------------------------------------------------------
    for name in settings.agent_names():
        cfg = settings.agent_config(name)
        if cfg.get("reports_to") not in roles:
            issues.append(Issue("error", "AGENT_NO_OWNER", f"{name} reports_to unknown role {cfg.get('reports_to')}"))
        for tool in cfg.get("tools", []):
            if tool not in registry:
                issues.append(Issue("error", "UNKNOWN_TOOL", f"{name} lists unknown tool '{tool}'"))
                continue
            if cfg.get("independent") and registry.get(tool).access == Access.WRITE:
                issues.append(Issue("error", "SOD_INDEPENDENT_WRITE",
                                    f"{name} is independent but holds write tool '{tool}'"))

    # --- workflows: maker must not check own work ------------------------------
    for wf in workflows or []:
        for step in wf.get("steps", []):
            if step.get("checker") and step.get("checker") == step.get("agent"):
                issues.append(Issue("error", "SOD_SELF_REVIEW",
                                    f"workflow {wf.get('name')} step {step.get('id')}: agent reviews its own work"))

    # --- people: conflicting roles --------------------------------------------
    for rule in settings.policies.get("segregation_of_duties", {}).get("conflicting_roles", []):
        pair = set(rule["roles"])
        for person in settings.org.get("people", []):
            if pair <= set(person.get("roles", [])):
                issues.append(Issue("warning", "SOD_ROLE_CONFLICT",
                                    f"{person['id']} holds {sorted(pair)}. Risk: {rule['risk'].strip()} "
                                    f"Mitigation: {rule['mitigation'].strip()}"))

    # --- approval rules must be satisfiable ------------------------------------
    real_people = [p for p in settings.org.get("people", []) if not p.get("placeholder")]
    for rule in settings.policies.get("approvals", {}).get("rules", []):
        eligible = {p["id"] for p in real_people if set(rule["any_of_roles"]) & set(p.get("roles", []))}
        need = rule.get("distinct_approvers", 1)
        if len(eligible) < need:
            issues.append(Issue("warning", "APPROVAL_UNSATISFIABLE",
                                f"rule for '{rule['action']}' (max_amount={rule.get('max_amount', 'none')})"
                                f" needs {need} distinct approvers from {rule['any_of_roles']} but only "
                                f"{len(eligible)} real person(s) qualify — fill placeholders in config/org.yaml"))

    for p in settings.org.get("people", []):
        if p.get("placeholder"):
            issues.append(Issue("warning", "PLACEHOLDER_PERSON", f"{p['id']} ({', '.join(p['roles'])}) is not yet assigned"))
    return issues
