"""Approval queue.

Agents can only *request* actions that change external systems. Each request gets:
  1. a detailed brief (governance/brief.py) explaining exactly what would happen,
  2. a recommendation from a reviewing agent (e.g. the Financial Controller agent),
  3. a FINAL decision from a person allowed by config/policies.yaml, who must confirm they
     have read the brief. Agents can never give final approval.
"""

from __future__ import annotations

import functools
import json
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .audit import AuditLog


class ApprovalError(Exception):
    pass


_LOCK = threading.RLock()   # read-modify-write of approvals.json must be atomic


def _locked(fn):
    @functools.wraps(fn)
    def wrapper(*a, **kw):
        with _LOCK:
            return fn(*a, **kw)
    return wrapper


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ApprovalStore:
    def __init__(self, var_dir: Path, policies: dict[str, Any], org: dict[str, Any], audit: AuditLog):
        self.path = Path(var_dir) / "approvals.json"
        self.policies = policies
        self.org = org
        self.audit = audit

    # ---- persistence ---------------------------------------------------------
    def _load(self) -> dict[str, dict[str, Any]]:
        return json.loads(self.path.read_text()) if self.path.exists() else {}

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        self.path.write_text(json.dumps(data, indent=2, default=str))

    # ---- policy --------------------------------------------------------------
    def rule_for(self, action: str, amount: float | None, payload: dict[str, Any]) -> dict[str, Any]:
        """Pick the first matching rule and normalise it.

        Returned keys: any_of_roles (people roles allowed to give FINAL approval),
        distinct_approvers (default 1), agent_review (agent that reviews first), risk_flags.
        """
        rules = self.policies.get("approvals", {}).get("rules", [])
        chosen = None
        for rule in rules:
            if rule["action"] not in (action, "*"):
                continue
            cap = rule.get("max_amount")
            if cap is not None and (amount is None or amount > cap):
                continue
            chosen = dict(rule)
            break
        if chosen is None:
            raise ApprovalError(f"No approval rule matches action '{action}'")
        chosen["any_of_roles"] = chosen.pop("final_approver_roles", None) or chosen.get("any_of_roles") or []
        chosen.setdefault("distinct_approvers", 1)
        flags = [chosen.pop("risk_flag")] if chosen.get("risk_flag") else []
        restricted = {str(k): v for k, v in (self.policies.get("restricted_accounts") or {}).items()} \
            if isinstance(self.policies.get("restricted_accounts"), dict) \
            else {str(a): "restricted" for a in self.policies.get("restricted_accounts") or []}
        hit = sorted({str(ln.get("account")) for ln in payload.get("lines", []) if isinstance(ln, dict)} & set(restricted))
        if hit:
            flags.append("Restricted account(s): " + ", ".join(f"{a} {restricted[a]}" for a in hit))
        chosen["risk_flags"] = flags
        return chosen

    # ---- lifecycle -----------------------------------------------------------
    @_locked
    def request(self, *, action: str, requested_by: str, payload: dict[str, Any], summary: str,
                amount: float | None = None, run_id: str | None = None) -> dict[str, Any]:
        rule = self.rule_for(action, amount, payload)
        req = {
            "id": "apr_" + uuid.uuid4().hex[:10],
            "action": action,
            "requested_by": requested_by,
            "run_id": run_id,
            "summary": summary,
            "amount": amount,
            "payload": payload,
            "rule": rule,
            "status": "pending",
            "approvals": [],
            "rejection": None,
            "created_at": _now(),
            "result": None,
        }
        data = self._load()
        data[req["id"]] = req
        self._save(data)
        self.audit.record("approval.requested", requested_by,
                          {"id": req["id"], "action": action, "amount": amount, "rule": rule}, run_id)
        return req

    def get(self, approval_id: str) -> dict[str, Any]:
        data = self._load()
        if approval_id not in data:
            raise ApprovalError(f"No approval '{approval_id}'")
        return data[approval_id]

    def list(self, status: str | None = None) -> list[dict[str, Any]]:
        items = list(self._load().values())
        return [i for i in items if status is None or i["status"] == status]

    def _person(self, person_id: str) -> dict[str, Any]:
        p = next((p for p in self.org.get("people", []) if p["id"] == person_id), None)
        if p is None:
            raise ApprovalError(f"Unknown person '{person_id}' (see config/org.yaml)")
        if p.get("placeholder"):
            raise ApprovalError(f"'{person_id}' is a placeholder — fill in config/org.yaml first")
        if p.get("is_agent"):
            raise ApprovalError("Agents cannot give final approval")
        return p

    @_locked
    def approve(self, approval_id: str, person_id: str, note: str = "",
                acknowledged: bool = False) -> dict[str, Any]:
        """FINAL approval. Only a person (never an agent) holding an allowed role, who confirms
        they have read the brief."""
        data = self._load()
        req = data.get(approval_id) or {}
        if not req:
            raise ApprovalError(f"No approval '{approval_id}'")
        if req["status"] != "pending":
            raise ApprovalError(f"Approval is '{req['status']}', not pending")
        if not acknowledged:
            raise ApprovalError("Confirm you have read the approval brief before approving")
        person = self._person(person_id)
        allowed = set(req["rule"]["any_of_roles"])
        held = allowed & set(person.get("roles", []))
        if not held:
            raise ApprovalError(f"{person_id} lacks a required role {sorted(allowed)}")
        if any(a["person"] == person_id for a in req["approvals"]):
            raise ApprovalError(f"{person_id} already approved this request")
        review = req.get("agent_review") or {}
        req["approvals"].append({"person": person_id, "role": sorted(held)[0], "note": note, "at": _now(),
                                 "acknowledged_brief": True,
                                 "agent_recommendation": review.get("recommendation")})
        if len(req["approvals"]) >= req["rule"].get("distinct_approvers", 1):
            req["status"] = "approved"
        data[approval_id] = req
        self._save(data)
        self.audit.record("approval.approved", person_id,
                          {"id": approval_id, "status": req["status"], "note": note, "acknowledged_brief": True,
                           "agent_recommendation": review.get("recommendation"),
                           "brief_seen": req.get("brief")}, req["run_id"])
        return req

    @_locked
    def attach(self, approval_id: str, key: str, value: Any) -> dict[str, Any]:
        """Attach supporting information (the brief, the agent review) to a request."""
        if key not in ("brief", "agent_review"):
            raise ApprovalError(f"Cannot attach '{key}'")
        data = self._load()
        req = data[approval_id]
        req[key] = value
        data[approval_id] = req
        self._save(data)
        return req

    @_locked
    def reject(self, approval_id: str, person_id: str, reason: str) -> dict[str, Any]:
        data = self._load()
        req = data.get(approval_id)
        if not req:
            raise ApprovalError(f"No approval '{approval_id}'")
        if req["status"] != "pending":
            raise ApprovalError(f"Approval is '{req['status']}', not pending")
        self._person(person_id)
        req["status"] = "rejected"
        req["rejection"] = {"person": person_id, "reason": reason, "at": _now()}
        data[approval_id] = req
        self._save(data)
        self.audit.record("approval.rejected", person_id, {"id": approval_id, "reason": reason}, req["run_id"])
        return req

    @_locked
    def claim_for_execution(self, approval_id: str) -> dict[str, Any]:
        """Atomically move approved -> executing so an action can never run twice."""
        data = self._load()
        req = data.get(approval_id)
        if not req:
            raise ApprovalError(f"No approval '{approval_id}'")
        if req["status"] != "approved":
            raise ApprovalError(f"Approval is '{req['status']}', not approved")
        req["status"] = "executing"
        data[approval_id] = req
        self._save(data)
        return req

    @_locked
    def mark_failed(self, approval_id: str, error: str) -> dict[str, Any]:
        data = self._load()
        req = data[approval_id]
        req["status"] = "failed"
        req["result"] = {"error": error}
        data[approval_id] = req
        self._save(data)
        self.audit.record("approval.failed", "system", {"id": approval_id, "error": error}, req["run_id"])
        return req

    @_locked
    def mark_executed(self, approval_id: str, result: Any) -> dict[str, Any]:
        data = self._load()
        req = data[approval_id]
        if req["status"] not in ("approved", "executing"):
            raise ApprovalError("Only approved requests can be executed")
        req["status"] = "executed"
        req["result"] = result
        data[approval_id] = req
        self._save(data)
        self.audit.record("approval.executed", "system", {"id": approval_id, "result": result}, req["run_id"])
        return req
