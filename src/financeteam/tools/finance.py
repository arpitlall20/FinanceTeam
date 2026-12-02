"""Finance tools. All numbers are computed in code, never by the model."""

from __future__ import annotations

import json
from datetime import date
from typing import Any

from .base import Access, Tool, ToolContext, ToolRegistry
from .calculator import safe_eval

PERIOD = {"type": "string", "description": "Accounting period as YYYY-MM", "pattern": r"^\d{4}-\d{2}$"}

# Simple, explainable rules for unmatched bank lines. Anything else goes to a human.
SUGGESTION_RULES = [
    {"keywords": ["fee", "charge"], "debit": "6100", "debit_name": "Bank Fees", "credit": None},
    {"keywords": ["interest"], "debit": None, "credit": "4900", "credit_name": "Interest Income"},
]


def _trial_balance(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    tb: dict[str, dict[str, Any]] = {}
    for r in rows:
        a = tb.setdefault(str(r["account"]), {"account": str(r["account"]), "account_name": r.get("account_name", ""),
                                              "debit": 0.0, "credit": 0.0})
        a["debit"] += float(r["debit"])
        a["credit"] += float(r["credit"])
    for a in tb.values():
        a["debit"], a["credit"] = round(a["debit"], 2), round(a["credit"], 2)
        a["net"] = round(a["debit"] - a["credit"], 2)
    return tb


def get_gl_entries(args, ctx: ToolContext):
    rows = ctx.runtime.ledger.gl_entries(args["period"])
    if args.get("account"):
        rows = [r for r in rows if str(r["account"]) == str(args["account"])]
    return {"period": args["period"], "count": len(rows), "entries": rows}


def get_bank_transactions(args, ctx: ToolContext):
    rows = ctx.runtime.ledger.bank_transactions(args["period"])
    return {"period": args["period"], "count": len(rows), "transactions": rows,
            "net_movement": round(sum(r["amount"] for r in rows), 2)}


def get_trial_balance(args, ctx: ToolContext):
    rows = ctx.runtime.ledger.gl_entries(args["period"])
    tb = _trial_balance(rows)
    td = round(sum(a["debit"] for a in tb.values()), 2)
    tc = round(sum(a["credit"] for a in tb.values()), 2)
    refs = [r.get("reference") for r in rows]
    return {
        "period": args["period"],
        "accounts": sorted(tb.values(), key=lambda a: a["account"]),
        "total_debit": td, "total_credit": tc, "balanced": abs(td - tc) < 0.005,
        "entry_count": len(rows),
        "entries_missing_reference": sum(1 for x in refs if not x),
    }


def reconcile_bank(args, ctx: ToolContext):
    ledger = ctx.runtime.ledger
    period = args["period"]
    bank = [dict(b) for b in ledger.bank_transactions(period)]
    gl = [dict(r, amount=round(r["debit"] - r["credit"], 2))
          for r in ledger.gl_entries(period) if str(r["account"]) == ledger.bank_account]

    matched, used_gl = [], set()
    # pass 1: reference + amount
    for b in bank:
        for i, g in enumerate(gl):
            if i not in used_gl and b.get("reference") and b["reference"] == g.get("reference") \
                    and abs(b["amount"] - g["amount"]) < 0.005:
                matched.append({"bank": b, "ledger": g, "rule": "reference+amount"})
                used_gl.add(i)
                b["_m"] = True
                break
    # pass 2: amount within 3 days
    for b in bank:
        if b.get("_m"):
            continue
        for i, g in enumerate(gl):
            if i in used_gl or abs(b["amount"] - g["amount"]) >= 0.005:
                continue
            if abs((date.fromisoformat(b["date"]) - date.fromisoformat(g["date"])).days) <= 3:
                matched.append({"bank": b, "ledger": g, "rule": "amount+date(±3d)"})
                used_gl.add(i)
                b["_m"] = True
                break

    unmatched_bank = [{k: v for k, v in b.items() if k != "_m"} for b in bank if not b.get("_m")]
    unmatched_ledger = [g for i, g in enumerate(gl) if i not in used_gl]

    suggestions = []
    for b in unmatched_bank:
        desc = b.get("description", "").lower()
        for rule in SUGGESTION_RULES:
            if any(k in desc for k in rule["keywords"]):
                amt = abs(b["amount"])
                if b["amount"] < 0:
                    lines = [{"account": rule["debit"] or "6100", "account_name": rule.get("debit_name", ""), "debit": amt, "credit": 0},
                             {"account": ledger.bank_account, "account_name": "Bank", "debit": 0, "credit": amt}]
                else:
                    lines = [{"account": ledger.bank_account, "account_name": "Bank", "debit": amt, "credit": 0},
                             {"account": rule["credit"] or "4900", "account_name": rule.get("credit_name", ""), "debit": 0, "credit": amt}]
                suggestions.append({
                    "date": b["date"], "reference": b.get("reference") or f"BANK-{b['date']}",
                    "memo": f"Record bank item not in ledger: {b.get('description')}",
                    "evidence": f"Bank statement line {b.get('reference')} on {b['date']}: {b.get('description')} {b['amount']}",
                    "lines": lines,
                })
                break

    bank_total = round(sum(b["amount"] for b in bank), 2)
    ledger_total = round(sum(g["amount"] for g in gl), 2)
    return {
        "period": period,
        "bank_account": ledger.bank_account,
        "bank_net_movement": bank_total,
        "ledger_net_movement": ledger_total,
        "difference": round(bank_total - ledger_total, 2),
        "matched_count": len(matched),
        "unmatched_bank": unmatched_bank,
        "unmatched_ledger": unmatched_ledger,
        "suggested_entries": suggestions,
        "needs_human_review": [b for b in unmatched_bank
                               if not any(s["reference"] == (b.get("reference") or f"BANK-{b['date']}") for s in suggestions)]
                              + unmatched_ledger,
    }


def variance_analysis(args, ctx: ToolContext):
    cur = _trial_balance(ctx.runtime.ledger.gl_entries(args["period"]))
    pri = _trial_balance(ctx.runtime.ledger.gl_entries(args["prior_period"]))
    mat = ctx.runtime.settings.policies.get("materiality", {})
    abs_t, pct_t = float(mat.get("absolute", 1000)), float(mat.get("percent", 10))
    rows = []
    for acct in sorted(set(cur) | set(pri)):
        c = cur.get(acct, {}).get("net", 0.0)
        p = pri.get(acct, {}).get("net", 0.0)
        change = round(c - p, 2)
        pct = round(change / abs(p) * 100, 1) if p else None
        rows.append({
            "account": acct,
            "account_name": (cur.get(acct) or pri.get(acct))["account_name"],
            "current": c, "prior": p, "change": change, "change_pct": pct,
            "material": abs(change) >= abs_t or (pct is not None and abs(pct) >= pct_t and abs(change) > 0),
        })
    rows.sort(key=lambda r: abs(r["change"]), reverse=True)
    return {"period": args["period"], "prior_period": args["prior_period"],
            "materiality": {"absolute": abs_t, "percent": pct_t},
            "note": "net = debit - credit (revenue/liabilities show as negative)",
            "accounts": rows}


def calculate(args, ctx: ToolContext):
    return {"expression": args["expression"], "result": safe_eval(args["expression"])}


def get_policies(args, ctx: ToolContext):
    return ctx.runtime.settings.policies


def record_finding(args, ctx: ToolContext):
    finding = {"agent": ctx.agent, "run_id": ctx.run_id, "severity": args["severity"],
               "finding": args["finding"], "evidence": args.get("evidence", "")}
    ctx.runtime.audit.record("finding.recorded", ctx.agent, finding, ctx.run_id)
    path = ctx.runtime.settings.var_dir / "findings.jsonl"
    with path.open("a") as f:
        f.write(json.dumps(finding) + "\n")
    return {"recorded": True}


# ---- journal entry (WRITE) ----------------------------------------------------
def _validate_journal(args: dict[str, Any]) -> str | None:
    lines = args.get("lines") or []
    if len(lines) < 2:
        return "A journal entry needs at least two lines"
    for ln in lines:
        d, c = float(ln.get("debit") or 0), float(ln.get("credit") or 0)
        if d < 0 or c < 0 or (d and c) or not (d or c):
            return f"Each line needs exactly one positive debit or credit: {ln}"
    td = sum(float(ln.get("debit") or 0) for ln in lines)
    tc = sum(float(ln.get("credit") or 0) for ln in lines)
    if abs(td - tc) >= 0.005:
        return f"Entry does not balance: debits {td:.2f} vs credits {tc:.2f}"
    if not str(args.get("evidence", "")).strip():
        return "Evidence is required (policy: journal_rules.require_evidence)"
    return None


def _journal_amount(args: dict[str, Any]) -> float:
    return round(sum(float(ln.get("debit") or 0) for ln in args.get("lines", [])), 2)


def post_journal_entry(args, ctx: ToolContext):
    return ctx.runtime.ledger.post_journal_entry(args)


def register_finance_tools(reg: ToolRegistry) -> None:
    P = lambda **props: {"type": "object", "properties": props, "required": [k for k in props if k != "account"]}  # noqa: E731
    reg.register(Tool("get_gl_entries", "General-ledger entries for a period (optionally one account).",
                      P(period=PERIOD, account={"type": "string"}), get_gl_entries))
    reg.register(Tool("get_bank_transactions", "Bank statement transactions for a period.",
                      P(period=PERIOD), get_bank_transactions))
    reg.register(Tool("get_trial_balance", "Trial balance by account for a period, with balance and completeness checks.",
                      P(period=PERIOD), get_trial_balance))
    reg.register(Tool("reconcile_bank", "Match bank statement to the ledger bank account; returns matches, "
                      "unmatched items and suggested adjusting entries.", P(period=PERIOD), reconcile_bank))
    reg.register(Tool("variance_analysis", "Account-by-account movement vs a prior period with materiality flags.",
                      P(period=PERIOD, prior_period=PERIOD), variance_analysis))
    reg.register(Tool("calculate", "Evaluate an arithmetic expression exactly, e.g. '(1200-950)/950*100'.",
                      P(expression={"type": "string"}), calculate))
    reg.register(Tool("get_policies", "Finance policies: materiality, approval limits, restricted accounts.",
                      {"type": "object", "properties": {}}, get_policies))
    reg.register(Tool("record_finding", "Record an audit/compliance finding in the audit trail.",
                      {"type": "object", "properties": {
                          "severity": {"type": "string", "enum": ["low", "medium", "high", "critical"]},
                          "finding": {"type": "string"}, "evidence": {"type": "string"}},
                       "required": ["severity", "finding"]}, record_finding, access=Access.INTERNAL))
    reg.register(Tool(
        "post_journal_entry",
        "Propose a balanced journal entry for the ledger. Must cite evidence.",
        {"type": "object", "properties": {
            "date": {"type": "string", "description": "YYYY-MM-DD"},
            "memo": {"type": "string"},
            "reference": {"type": "string"},
            "evidence": {"type": "string", "description": "Source document / statement line justifying the entry"},
            "lines": {"type": "array", "items": {"type": "object", "properties": {
                "account": {"type": "string"}, "account_name": {"type": "string"},
                "debit": {"type": "number"}, "credit": {"type": "number"}, "description": {"type": "string"}},
                "required": ["account"]}},
        }, "required": ["date", "memo", "reference", "evidence", "lines"]},
        post_journal_entry,
        access=Access.WRITE,
        validator=_validate_journal,
        amount_fn=_journal_amount,
        summary_fn=lambda a: f"Journal {a.get('reference')}: {a.get('memo')} ({_journal_amount(a):,.2f})",
    ))
