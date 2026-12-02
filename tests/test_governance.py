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


def test_small_entry_single_approval_then_posts(rt):
    req = rt.approvals.request(action="post_journal_entry", requested_by="bookkeeper",
                               payload=_entry(45), summary="fee", amount=45)
    assert rt.approvals.approve(req["id"], "arpit")["status"] == "approved"
    done = rt.execute_approved(req["id"])
    assert done["status"] == "executed" and done["result"]["posted"]


def test_large_entry_needs_two_distinct_people(real_person_org):
    rt = real_person_org
    req = rt.approvals.request(action="post_journal_entry", requested_by="bookkeeper",
                               payload=_entry(50000), summary="big", amount=50000)
    assert req["rule"]["distinct_approvers"] == 2
    assert rt.approvals.approve(req["id"], "arpit")["status"] == "pending"
    with pytest.raises(ApprovalError, match="different person"):
        rt.approvals.approve(req["id"], "arpit")
    assert rt.approvals.approve(req["id"], "controller")["status"] == "approved"


def test_restricted_account_forces_dual_control(rt):
    req = rt.approvals.request(action="post_journal_entry", requested_by="bookkeeper",
                               payload=_entry(100, debit_acct="3000"), summary="equity", amount=100)
    assert req["rule"]["distinct_approvers"] == 2


def test_placeholders_and_wrong_roles_cannot_approve(rt):
    req = rt.approvals.request(action="report_signoff", requested_by="reporter", payload={}, summary="x")
    with pytest.raises(ApprovalError, match="placeholder"):
        rt.approvals.approve(req["id"], "controller")
    with pytest.raises(ApprovalError, match="Unknown person"):
        rt.approvals.approve(req["id"], "bookkeeper")   # agents are not people


def test_sod_blocks_independent_agent_with_write_tool(rt):
    rt.settings.agents["agents"]["auditor"]["tools"].append("post_journal_entry")
    errors = [i for i in validate(rt.settings, rt.registry) if i.level == "error"]
    assert any(i.code == "SOD_INDEPENDENT_WRITE" for i in errors)


def test_sod_flags_cfo_cto_conflict(rt):
    codes = {i.code for i in validate(rt.settings, rt.registry)}
    assert "SOD_ROLE_CONFLICT" in codes


def test_self_review_is_an_error(rt):
    wf = {"name": "x", "steps": [{"id": "s", "agent": "analyst", "checker": "analyst"}]}
    assert any(i.code == "SOD_SELF_REVIEW" for i in validate(rt.settings, rt.registry, [wf]))
