"""Approval brief: a plain-English, detailed explanation of exactly what the final approver is
approving. Built in code (deterministic) from the request, the ledger and the policies, so it
can be trusted; the reviewing agent's opinion is attached separately.

Sections:
    headline, what, why, effect (per line + P&L + balance sheet), system_effect,
    checks (pass / warn / fail), risks, if_approved, if_rejected, context
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..runtime import Runtime

INCREASES_ON_DEBIT = {"asset", "expense"}
NAMES = {"asset": "Asset", "liability": "Liability", "equity": "Equity", "income": "Income", "expense": "Expense"}


def _money(x: float, ccy: str) -> str:
    return f"{ccy} {x:,.2f}"


def _account_type(rt: "Runtime", account: str) -> str:
    coa = {str(k): v for k, v in (rt.settings.policies.get("chart_of_accounts") or {}).items()}
    return coa.get(str(account)[:1], "unknown")


def _check(name: str, status: str, detail: str) -> dict[str, str]:
    return {"check": name, "status": status, "detail": detail}


def _agent_title(rt: "Runtime", name: str) -> str:
    try:
        return f"{rt.settings.agent_config(name).get('title', name)} agent"
    except KeyError:
        return name


# ----------------------------------------------------------------------------- journal entries
def _journal_brief(rt: "Runtime", req: dict[str, Any], ccy: str) -> dict[str, Any]:
    p = req["payload"]
    lines = p.get("lines", [])
    total = sum(float(ln.get("debit") or 0) for ln in lines)
    period = str(p.get("date", ""))[:7]

    effect, pnl, bs = [], 0.0, []
    for ln in lines:
        acct = str(ln.get("account"))
        name = ln.get("account_name") or ln.get("description") or ""
        atype = _account_type(rt, acct)
        dr, cr = float(ln.get("debit") or 0), float(ln.get("credit") or 0)
        amt = dr or cr
        up = (dr > 0) == (atype in INCREASES_ON_DEBIT) if atype != "unknown" else None
        direction = "unknown direction" if up is None else ("increases" if up else "decreases")
        effect.append({
            "account": acct, "account_name": name, "type": NAMES.get(atype, "Unknown"),
            "side": "Debit" if dr else "Credit", "amount": amt,
            "plain_english": f"{name or acct} ({NAMES.get(atype, 'unknown type').lower()}) {direction} by {_money(amt, ccy)}",
        })
        if atype == "income":
            pnl += cr - dr
        elif atype == "expense":
            pnl -= dr - cr
        elif atype in ("asset", "liability", "equity"):
            bs.append(f"{name or acct} {direction} by {_money(amt, ccy)}")

    pnl_text = ("No effect on profit." if abs(pnl) < 0.005
                else f"Profit for {period} {'increases' if pnl > 0 else 'decreases'} by {_money(abs(pnl), ccy)}.")

    # checks
    checks = []
    td = round(sum(float(ln.get("debit") or 0) for ln in lines), 2)
    tc = round(sum(float(ln.get("credit") or 0) for ln in lines), 2)
    checks.append(_check("Entry balances", "pass" if abs(td - tc) < 0.005 else "fail",
                         f"Debits {_money(td, ccy)} = credits {_money(tc, ccy)}"))
    checks.append(_check("Evidence provided", "pass" if str(p.get("evidence", "")).strip() else "fail",
                         p.get("evidence") or "No evidence given"))
    unknown = [e["account"] for e in effect if e["type"] == "Unknown"]
    checks.append(_check("Accounts recognised", "warn" if unknown else "pass",
                         f"Unrecognised account(s): {unknown}" if unknown else "All accounts map to the chart of accounts"))
    try:
        existing = [r for r in rt.ledger.gl_entries(period) if p.get("reference") and r.get("reference") == p.get("reference")]
        checks.append(_check("Not already in the ledger", "warn" if existing else "pass",
                             f"Reference {p.get('reference')} already has {len(existing)} ledger line(s) in {period} — possible duplicate"
                             if existing else f"Reference {p.get('reference')} not found in the {period} ledger"))
    except Exception as exc:  # noqa: BLE001
        checks.append(_check("Not already in the ledger", "warn", f"Could not check the ledger: {exc}"))
    flags = req["rule"].get("risk_flags", [])
    checks.append(_check("Policy limits", "warn" if flags else "pass",
                         "; ".join(flags) if flags else "Within normal limits; no restricted accounts"))

    ledger = rt.ledger.name
    system_effect = {
        "csv": "The lines are added to the FinanceTeam ledger file (var/ledger_postings.csv).",
        "business_central": "The lines are staged in the agents' journal batch in Business Central. "
                            "They are NOT posted until someone posts that batch inside Business Central.",
    }.get(ledger, f"The entry is sent to the '{ledger}' ledger connector.")

    return {
        "headline": f"Post journal {p.get('reference')} — {_money(total, ccy)}",
        "what": f"{str(p.get('memo', '')).rstrip('.')}. Dated {p.get('date')}, reference {p.get('reference')}, "
                f"{len(lines)} lines totalling {_money(total, ccy)}.",
        "effect": effect,
        "profit_effect": pnl_text,
        "balance_sheet_effect": bs or ["No balance-sheet accounts affected."],
        "system_effect": system_effect,
        "checks": checks,
        "if_approved": f"{system_effect} Your approval, your note and this brief are written to the audit log.",
        "if_rejected": "Nothing is posted. The request is closed as rejected with your reason, and the "
                       "requesting agent's proposal stays in the audit log.",
    }


# ----------------------------------------------------------------------------- sign-offs / exceptions
def _run_context(rt: "Runtime", run_id: str | None) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    if not run_id:
        return None, []
    path = rt.settings.var_dir / "runs" / run_id / "state.json"
    state = json.loads(path.read_text()) if path.exists() else None
    others = [a for a in rt.approvals.list() if a.get("run_id") == run_id]
    return state, others


def _signoff_brief(rt: "Runtime", req: dict[str, Any], ccy: str) -> dict[str, Any]:
    state, others = _run_context(rt, req.get("run_id"))
    checks = []
    if state:
        for st in state.get("steps", []):
            if st.get("review"):
                v = st["review"]["verdict"]
                checks.append(_check(f"Step '{st['id']}' reviewed by {st['review']['checker']}",
                                     "pass" if v == "PASS" else "fail", f"Verdict: {v}"))
            if st.get("stopped_early"):
                checks.append(_check(f"Step '{st['id']}' completed", "warn", "Agent stopped before finishing"))
    pending = [a for a in others if a["status"] == "pending" and a["id"] != req["id"]]
    checks.append(_check("Other items in this run settled", "warn" if pending else "pass",
                         f"{len(pending)} item(s) from this run still await your decision: "
                         + "; ".join(a["summary"] for a in pending) if pending else "Nothing else outstanding"))
    doc = req["payload"].get("document")
    return {
        "headline": req["summary"],
        "what": f"You are signing off the report produced by the {_agent_title(rt, req['requested_by'])} "
                f"for run {req.get('run_id')}. Read the report before approving.",
        "document": doc,
        "effect": [],
        "profit_effect": "No effect on the ledger.",
        "balance_sheet_effect": ["No effect on the ledger."],
        "system_effect": "Records your sign-off of the report in the audit log. Nothing in the ledger changes.",
        "checks": checks,
        "if_approved": "The report is marked as signed off by you, with the date and your note.",
        "if_rejected": "The report is marked as not accepted, with your reason. Re-run the workflow after fixing the issues.",
    }


def _exception_brief(rt: "Runtime", req: dict[str, Any], ccy: str) -> dict[str, Any]:
    findings = req["payload"].get("findings", [])
    return {
        "headline": req["summary"],
        "what": f"An independent reviewer did not pass step '{req['payload'].get('step')}'. "
                "Approving means you have looked at the findings and accept the work as it stands.",
        "effect": [],
        "findings": findings,
        "profit_effect": "No direct effect on the ledger.",
        "balance_sheet_effect": ["No direct effect on the ledger."],
        "system_effect": "Records that you accepted the exception. Nothing in the ledger changes.",
        "checks": [_check("Findings to consider", "warn" if findings else "pass", f"{len(findings)} finding(s)")],
        "if_approved": "The exception is closed as accepted by you.",
        "if_rejected": "The exception stays on record as not accepted. Fix the issue and re-run the step.",
    }


def build_brief(rt: "Runtime", req: dict[str, Any]) -> dict[str, Any]:
    ccy = rt.settings.org.get("organization", {}).get("base_currency", "AUD")
    action = req["action"]
    if action == "post_journal_entry":
        brief = _journal_brief(rt, req, ccy)
    elif action == "report_signoff":
        brief = _signoff_brief(rt, req, ccy)
    elif action == "exception_review":
        brief = _exception_brief(rt, req, ccy)
    else:
        tool = rt.registry.tools.get(action)
        brief = {
            "headline": req["summary"],
            "what": f"The {_agent_title(rt, req['requested_by'])} asks to run '{action}'"
                    + (f" on {tool.source}" if tool else "") + " with the inputs shown.",
            "inputs": req["payload"],
            "effect": [],
            "profit_effect": "Not determined automatically — read the inputs carefully.",
            "balance_sheet_effect": ["Not determined automatically."],
            "system_effect": f"Runs '{action}' once with exactly these inputs.",
            "checks": [_check("Policy limits", "warn" if req["rule"].get("risk_flags") else "pass",
                              "; ".join(req["rule"].get("risk_flags") or []) or "No policy flags")],
            "if_approved": f"'{action}' runs once with these inputs; the result is recorded in the audit log.",
            "if_rejected": "Nothing runs. The request is closed as rejected with your reason.",
        }
    approvers = [p["name"] for p in rt.settings.org.get("people", [])
                 if set(p.get("roles", [])) & set(req["rule"]["any_of_roles"]) and not p.get("placeholder")]
    brief.update({
        "why": f"Requested by the {_agent_title(rt, req['requested_by'])}"
               + (f" during run {req['run_id']}" if req.get("run_id") else "") + ".",
        "risks": req["rule"].get("risk_flags", []) + [c["detail"] for c in brief["checks"] if c["status"] == "fail"],
        "final_approver": f"{', '.join(req['rule']['any_of_roles'])} ({', '.join(approvers) or 'nobody assigned'})",
        "agent_reviewer": _agent_title(rt, req["rule"].get("agent_review")) if req["rule"].get("agent_review") else None,
    })
    return brief
