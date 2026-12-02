import json

import pytest

from financeteam.orchestrator.workflow import WorkflowError, parse_verdict, run_workflow
from financeteam.tools.base import ToolContext
from financeteam.tools.calculator import safe_eval


def _call(rt, tool, args, agent="auditor"):
    return json.loads(rt.registry.execute(tool, args, ToolContext(rt, agent), [tool]))


def test_calculator_is_safe():
    assert safe_eval("(2400-900)/900*100") == pytest.approx(166.6667, rel=1e-4)
    with pytest.raises(ValueError):
        safe_eval("__import__('os').system('echo hi')")


def test_trial_balance_balances(rt):
    tb = _call(rt, "get_trial_balance", {"period": "2026-11"})
    assert tb["balanced"]
    assert tb["entries_missing_reference"] == 2   # the accrual has no reference (2 lines)


def test_bank_reconciliation(rt):
    r = _call(rt, "reconcile_bank", {"period": "2026-11"})
    assert r["matched_count"] == 5
    refs = {s["reference"] for s in r["suggested_entries"]}
    assert refs == {"BF-1130", "INT-1130"}
    review = {x.get("reference") for x in r["needs_human_review"]}
    assert review == {"TRF-8841", "RCT-1102"}      # unknown transfer + receipt not yet in bank


def test_variance_flags_material_movements(rt):
    v = _call(rt, "variance_analysis", {"period": "2026-11", "prior_period": "2026-10"}, agent="analyst")
    by = {a["account"]: a for a in v["accounts"]}
    assert by["6300"]["change"] == 1500 and by["6300"]["material"]


def test_month_end_close_end_to_end(rt):
    state = run_workflow(rt, "month_end_close", "2026-11")
    assert state["status"] == "awaiting_approval"
    assert [s["id"] for s in state["steps"]][-1] == "management_report"
    actions = sorted(rt.approvals.get(a)["action"] for a in state["approvals"])
    assert actions == ["post_journal_entry", "post_journal_entry", "report_signoff"]
    assert rt.audit.verify()[0]


def test_it_daily_check(rt):
    assert run_workflow(rt, "it_daily_check", "2026-11")["status"] == "completed"


def test_bad_period_rejected(rt):
    with pytest.raises(WorkflowError):
        run_workflow(rt, "month_end_close", "Nov 2026")


def test_parse_verdict():
    assert parse_verdict('blah\n{"verdict": "fail", "findings": ["x"]}')["verdict"] == "FAIL"
    assert parse_verdict("no json")["verdict"] == "UNKNOWN"
