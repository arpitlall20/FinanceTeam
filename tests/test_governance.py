import json

import pytest

from financeteam.governance.approvals import ApprovalError
from financeteam.governance.sod import validate
from financeteam.tools.base import ToolContext, ToolError


def _entry(amount, debit_acct="6100", ref="T-1"):
    return {"date": "2026-11-30", "memo": "test", "reference": ref, "evidence": "stmt line",
            "lines": [{"account": debit_acct, "debit": amount, "credit": 0},
                      {"account": "1000", "debit": 0, "credit": amount}]}


def test_audit_chain_detects_tampering(rt):
    rt.audit.record("a", "x", {"n": 1})
    rt.audit.record("b", "x", {"n": 2})
    assert rt.audit.verify()[0]
    lines = rt.audit.path.read_text().splitlines()
    rec = json.loads(lines[0])
    rec["data"]["n"] = 999
    lines[0] = json.dumps(rec)
    rt.audit.path.write_text("\n".join(lines) + "\n")
    ok, msg = rt.audit.verify()
    assert not ok and "modified" in msg


def test_write_tool_is_queued_not_executed(rt):
    ctx = ToolContext(rt, "bookkeeper")
    out = json.loads(rt.registry.execute("post_journal_entry", _entry(45), ctx, rt.tools_for("bookkeeper")))
    assert out["status"] == "pending_approval"
    assert not (rt.settings.var_dir / "ledger_postings.csv").exists()


def test_agent_cannot_use_unlisted_tool(rt):
    with pytest.raises(ToolError):
        rt.registry.execute("post_journal_entry", _entry(45), ToolContext(rt, "analyst"), rt.tools_for("analyst"))


def test_unbalanced_entry_rejected(rt):
    bad = _entry(45)
    bad["lines"][1]["credit"] = 40
    with pytest.raises(ToolError, match="does not balance"):
        rt.registry.execute("post_journal_entry", bad, ToolContext(rt, "bookkeeper"), rt.tools_for("bookkeeper"))


def _request(rt, payload, amount, action="post_journal_entry"):
    return rt.request_approval(action=action, requested_by="bookkeeper", payload=payload,
                               summary="test", amount=amount)


def test_request_gets_brief_and_agent_review(rt):
    req = _request(rt, _entry(45, ref="BF-1130"), 45)
    b = req["brief"]
    texts = [e["plain_english"] for e in b["effect"]]
    assert any("(expense) increases by AUD 45.00" in t for t in texts)
    assert any("(asset) decreases by AUD 45.00" in t for t in texts)
    assert b["profit_effect"] == "Profit for 2026-11 decreases by AUD 45.00."
    assert {c["check"] for c in b["checks"]} >= {"Entry balances", "Evidence provided", "Not already in the ledger"}
    assert b["if_approved"] and b["if_rejected"] and "Arpit" in b["final_approver"]
    rv = req["agent_review"]
    assert rv["agent"] == "financial_controller" and rv["recommendation"] == "APPROVE"


def test_final_approval_requires_reading_the_brief(rt):
    req = _request(rt, _entry(45), 45)
    with pytest.raises(ApprovalError, match="read the approval brief"):
        rt.approvals.approve(req["id"], "arpit")
    assert rt.approvals.approve(req["id"], "arpit", acknowledged=True)["status"] == "approved"
    done = rt.execute_approved(req["id"])
    assert done["status"] == "executed" and done["result"]["posted"]


def test_high_value_needs_only_arpit_but_is_flagged(rt):
    req = _request(rt, _entry(50000), 50000)
    assert req["rule"]["distinct_approvers"] == 1
    assert any("High value" in f for f in req["rule"]["risk_flags"])
    assert any("High value" in r for r in req["brief"]["risks"])
    assert rt.approvals.approve(req["id"], "arpit", acknowledged=True)["status"] == "approved"


def test_restricted_account_is_flagged(rt):
    req = _request(rt, _entry(100, debit_acct="3000"), 100)
    assert any("Restricted" in f and "Equity" in f for f in req["rule"]["risk_flags"])


def test_duplicate_reference_is_warned(rt):
    req = _request(rt, _entry(4000, debit_acct="6200", ref="RENT-11"), 4000)
    dup = next(c for c in req["brief"]["checks"] if c["check"] == "Not already in the ledger")
    assert dup["status"] == "warn" and "duplicate" in dup["detail"]


def test_agents_can_never_give_final_approval(rt):
    req = _request(rt, _entry(45), 45)
    for agent in ("financial_controller", "bookkeeper", "auditor"):
        with pytest.raises(ApprovalError, match="Unknown person"):
            rt.approvals.approve(req["id"], agent, acknowledged=True)


def test_policy_cannot_make_an_agent_role_the_final_approver(rt):
    rt.settings.policies["approvals"]["rules"][0]["final_approver_roles"] = ["FINANCIAL_CONTROLLER"]
    assert any(i.code == "AGENT_FINAL_APPROVER" for i in validate(rt.settings, rt.registry))


def test_reviewer_never_reviews_own_request(rt):
    req = rt.request_approval(action="exception_review", requested_by="financial_controller",
                              payload={"step": "x", "findings": []}, summary="x")
    assert req["agent_review"]["agent"] == "auditor"


def test_sod_blocks_independent_agent_with_write_tool(rt):
    rt.settings.agents["agents"]["auditor"]["tools"].append("post_journal_entry")
    errors = [i for i in validate(rt.settings, rt.registry) if i.level == "error"]
    assert any(i.code == "SOD_INDEPENDENT_WRITE" for i in errors)


def test_cfo_cto_conflict_is_reported_as_accepted_risk(rt):
    issue = next(i for i in validate(rt.settings, rt.registry) if i.code == "SOD_ROLE_CONFLICT")
    assert issue.level == "info" and "Accepted by arpit" in issue.message
    rt.settings.policies["segregation_of_duties"]["conflicting_roles"][0].pop("accepted")
    issue = next(i for i in validate(rt.settings, rt.registry) if i.code == "SOD_ROLE_CONFLICT")
    assert issue.level == "warning"


def test_no_warnings_with_default_config(rt):
    assert [str(i) for i in validate(rt.settings, rt.registry, rt.workflows()) if i.level != "info"] == []


def test_self_review_is_an_error(rt):
    wf = {"name": "x", "steps": [{"id": "s", "agent": "analyst", "checker": "analyst"}]}
    assert any(i.code == "SOD_SELF_REVIEW" for i in validate(rt.settings, rt.registry, [wf]))
