"""Command line interface.

    financeteam org                                   # who leads what
    financeteam agents                                # the agent team
    financeteam run month_end_close --period 2026-11  # run a workflow
    financeteam ask analyst "Why did software costs jump in 2026-11?"
    financeteam approvals list | show ID | approve ID --as arpit | reject ID --as arpit --reason "..."
    financeteam audit verify | tail
    financeteam it health | access-review | usage
    financeteam web [--port 8000]                    # open the web app in your browser

Note on identity: `--as` is a placeholder for local use. In production, approvals come from an
authenticated channel (SSO / Entra ID / Slack approval buttons) — see docs/SECURITY.md.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from .governance.approvals import ApprovalError
from .orchestrator.workflow import WorkflowError, run_workflow
from .runtime import build_runtime

ICON = {"ok": "✅", "warn": "⚠️ ", "fail": "❌"}


def _p(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


def cmd_org(rt, args) -> None:
    org = rt.settings.org
    print(f"{org['organization']['name']} — leadership\n")
    for p in org.get("people", []):
        tag = " (unfilled)" if p.get("placeholder") else ""
        print(f"  {p['name']:<45} {', '.join(p['roles'])}{tag}")
    print("\nAgents by department:")
    for dept, lead in (("finance", "CFO"), ("it", "CTO")):
        names = [n for n in rt.settings.agent_names() if rt.settings.agent_config(n).get("department") == dept]
        leaders = ", ".join(p["name"] for p in rt.settings.people_with_role(lead))
        print(f"  {dept.upper()} (led by {lead}: {leaders}): {', '.join(names)}")


def cmd_agents(rt, args) -> None:
    for n in rt.settings.agent_names():
        c = rt.settings.agent_config(n)
        ind = " [independent]" if c.get("independent") else ""
        print(f"- {n:<20} {c.get('title')}{ind} → {c.get('reports_to')} | {c.get('provider')}:{c.get('model')}")
        print(f"  tools: {', '.join(f'{t}({rt.registry.get(t).access.value})' for t in rt.tools_for(n) if t in rt.registry)}")


def cmd_run(rt, args) -> None:
    state = run_workflow(rt, args.workflow, args.period, initiated_by=args.as_ or "cli")
    print(f"Run {state['run_id']}: {state['status']}")
    for s in state["steps"]:
        review = f" | review: {s['review']['verdict']}" if "review" in s else ""
        print(f"  - {s['id']:<22} {s['agent']:<20}{review}")
    if state["approvals"]:
        print(f"\n{len(state['approvals'])} item(s) await human approval → financeteam approvals list")
    print(f"Outputs: {rt.settings.var_dir / 'runs' / state['run_id']}")


def cmd_ask(rt, args) -> None:
    res = rt.agent(args.agent).run(" ".join(args.question))
    print(res.text)
    if res.approvals_requested:
        print(f"\nAwaiting approval: {', '.join(res.approvals_requested)}")


def cmd_approvals(rt, args) -> None:
    if args.action == "list":
        items = rt.approvals.list(None if args.all else "pending")
        if not items:
            print("Nothing pending." if not args.all else "No approvals.")
        for a in items:
            amt = f"{a['amount']:,.2f}" if a.get("amount") is not None else "-"
            need = a["rule"].get("distinct_approvers", 1)
            print(f"{a['id']}  [{a['status']}]  {a['action']:<18} amount={amt:<10} "
                  f"approvals={len(a['approvals'])}/{need} roles={a['rule']['any_of_roles']}\n    {a['summary']}")
        return
    if not args.id:
        sys.exit("approval id required")
    if args.action == "show":
        print_brief(rt.approvals.get(args.id))
    elif args.action == "approve":
        req = rt.approvals.get(args.id)
        print_brief(req)
        confirmed = args.confirm
        if not confirmed and sys.stdin.isatty():
            confirmed = input("\nType YES to give final approval: ").strip() == "YES"
        if not confirmed:
            sys.exit("Not approved. Read the brief above, then re-run with --confirm (or type YES).")
        req = rt.approvals.approve(args.id, args.as_, args.note or "", acknowledged=True)
        print(f"{req['id']}: {req['status']} ({len(req['approvals'])}/{req['rule'].get('distinct_approvers', 1)})")
        if req["status"] == "approved":
            done = rt.execute_approved(args.id)
            print("Executed:", json.dumps(done["result"], default=str))
    elif args.action == "reject":
        req = rt.approvals.reject(args.id, args.as_, args.reason or "no reason given")
        print(f"{req['id']}: rejected")


def print_brief(req: dict) -> None:
    b = req.get("brief") or {}
    mark = {"pass": "✅", "warn": "⚠️ ", "fail": "❌"}
    print(f"\n{b.get('headline', req['summary'])}   [{req['status']}]  {req['id']}")
    print("=" * 78)
    for label, key in (("What", "what"), ("Why", "why")):
        if b.get(key):
            print(f"{label}: {b[key]}")
    if b.get("effect"):
        print("\nEffect on the accounts:")
        for e in b["effect"]:
            print(f"  {e['side']:<6} {e['account']:<6} {e['amount']:>12,.2f}   {e['plain_english']}")
    for label, key in (("Profit", "profit_effect"), ("System", "system_effect")):
        if b.get(key):
            print(f"{label}: {b[key]}")
    for f in b.get("findings", []):
        print(f"  • finding: {f}")
    if b.get("checks"):
        print("\nChecks:")
        for c in b["checks"]:
            print(f"  {mark.get(c['status'], '•')} {c['check']}: {c['detail']}")
    for r in b.get("risks", []):
        print(f"  ⚠️  RISK: {r}")
    rv = req.get("agent_review")
    if rv:
        print(f"\n{rv.get('title') or rv.get('agent')} recommends: {rv.get('recommendation')}")
        for r in rv.get("reasons", []):
            print(f"  - {r}")
        for q in rv.get("questions", []):
            print(f"  ? {q}")
    if b.get("if_approved"):
        print(f"\nIf you approve: {b['if_approved']}")
        print(f"If you reject:  {b['if_rejected']}")
    print(f"Final approver: {b.get('final_approver', req['rule']['any_of_roles'])}")


def cmd_audit(rt, args) -> None:
    if args.action == "verify":
        ok, msg = rt.audit.verify()
        print(("✅ " if ok else "❌ ") + msg)
        sys.exit(0 if ok else 1)
    for r in rt.audit.tail(args.n):
        print(f"{r['ts']}  {r['event']:<20} {r['actor']:<22} {json.dumps(r['data'], default=str)[:140]}")


def cmd_it(rt, args) -> None:
    from .it.health import access_review, run_health_checks, usage_report

    if args.action == "health":
        checks = run_health_checks(rt)
        for c in checks:
            print(f"{ICON[c['status']]} {c['check']:<34} {c['detail']}")
        sys.exit(1 if any(c["status"] == "fail" for c in checks) else 0)
    if args.action == "access-review":
        rep = access_review(rt)
        for a in rep["agents"]:
            tools = ", ".join(f"{t['name']}:{t['access']}" for t in a["tools"])
            print(f"{a['agent']:<20} {a['department']:<8} → {a['reports_to']:<5} {'IND ' if a['independent'] else '    '}{tools}")
        print()
        for i in rep["issues"]:
            print(i)
        return
    _p(usage_report(rt))


def cmd_web(rt, args) -> None:
    import threading
    import webbrowser

    from .web.server import serve

    if not args.no_browser:
        threading.Timer(1.0, lambda: webbrowser.open(f"http://127.0.0.1:{args.port}")).start()
    serve(host=args.host, port=args.port, rt=rt)


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="financeteam", description="Agentic finance team with human governance.")
    ap.add_argument("--provider", help="override model provider for all agents (anthropic|openai_compatible|mock)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("org").set_defaults(fn=cmd_org)
    sub.add_parser("agents").set_defaults(fn=cmd_agents)

    r = sub.add_parser("run")
    r.add_argument("workflow")
    r.add_argument("--period", required=True, help="YYYY-MM")
    r.add_argument("--as", dest="as_", help="person id starting the run")
    r.set_defaults(fn=cmd_run)

    a = sub.add_parser("ask")
    a.add_argument("agent")
    a.add_argument("question", nargs="+")
    a.set_defaults(fn=cmd_ask)

    ap_ = sub.add_parser("approvals")
    ap_.add_argument("action", choices=["list", "show", "approve", "reject"])
    ap_.add_argument("id", nargs="?")
    ap_.add_argument("--as", dest="as_", help="your person id from config/org.yaml")
    ap_.add_argument("--note")
    ap_.add_argument("--reason")
    ap_.add_argument("--all", action="store_true")
    ap_.add_argument("--confirm", action="store_true", help="confirm you have read the approval brief")
    ap_.set_defaults(fn=cmd_approvals)

    au = sub.add_parser("audit")
    au.add_argument("action", choices=["verify", "tail"])
    au.add_argument("-n", type=int, default=20)
    au.set_defaults(fn=cmd_audit)

    it = sub.add_parser("it")
    it.add_argument("action", choices=["health", "access-review", "usage"])
    it.set_defaults(fn=cmd_it)

    w = sub.add_parser("web", help="start the web app")
    w.add_argument("--port", type=int, default=8000)
    w.add_argument("--host", default="127.0.0.1")
    w.add_argument("--no-browser", action="store_true")
    w.set_defaults(fn=cmd_web)
    return ap


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    rt = build_runtime(provider_override=args.provider)
    if args.cmd == "approvals" and args.action in ("approve", "reject") and not args.as_:
        sys.exit("--as <person id> is required to approve or reject")
    try:
        args.fn(rt, args)
    except (ApprovalError, WorkflowError, KeyError) as exc:
        sys.exit(f"Error: {exc}")


if __name__ == "__main__":
    main()
