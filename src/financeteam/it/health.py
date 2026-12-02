"""IT checks used by the CLI (`financeteam it ...`) and by the IT agents' tools."""

from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from ..governance.sod import validate
from ..llm.registry import get_provider

if TYPE_CHECKING:
    from ..runtime import Runtime


def _check(name: str, ok: bool | None, detail: str) -> dict[str, str]:
    return {"check": name, "status": "ok" if ok else ("warn" if ok is None else "fail"), "detail": detail}


def run_health_checks(rt: "Runtime") -> list[dict[str, str]]:
    out: list[dict[str, str]] = []

    issues = validate(rt.settings, rt.registry, rt.workflows())
    errors = [i for i in issues if i.level == "error"]
    warns = [i for i in issues if i.level == "warning"]
    out.append(_check("config & segregation of duties", False if errors else (None if warns else True),
                      f"{len(errors)} error(s), {len(warns)} warning(s) — run `financeteam it access-review`"))

    used = sorted({rt.settings.agent_config(a).get("provider", "anthropic") for a in rt.settings.agent_names()})
    for p in used:
        try:
            ok, msg = get_provider(p, rt.settings.models).health_check()
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, str(exc)
        out.append(_check(f"model provider: {p}", ok, msg))

    try:
        ok, msg = rt.ledger.health_check()
    except Exception as exc:  # noqa: BLE001
        ok, msg = False, str(exc)
    out.append(_check(f"ledger connector: {rt.ledger.name}", ok, msg))

    for w in rt.integration_warnings:
        out.append(_check("integrations", None, w))
    n_mcp = len(rt.settings.integrations.get("mcp_servers") or [])
    if n_mcp and not rt.integration_warnings:
        out.append(_check("integrations", True, f"{n_mcp} MCP server(s) loaded"))

    ok, msg = rt.audit.verify()
    out.append(_check("audit log integrity", ok, msg))

    pending = rt.approvals.list("pending")
    if pending:
        oldest = min(p["created_at"] for p in pending)
        age_h = (datetime.now(timezone.utc) - datetime.fromisoformat(oldest)).total_seconds() / 3600
        out.append(_check("approval queue", None if age_h < 48 else False,
                          f"{len(pending)} pending; oldest {age_h:.1f}h"))
    else:
        out.append(_check("approval queue", True, "nothing pending"))

    out.append(_check("secrets hygiene", None if (rt.settings.config_dir.parent / ".env").exists() else True,
                      ".env present locally — ensure it is never committed and keys are rotated quarterly"
                      if (rt.settings.config_dir.parent / ".env").exists() else "no local .env file"))
    writable = os.access(rt.settings.var_dir, os.W_OK)
    out.append(_check("runtime storage", writable, str(rt.settings.var_dir)))
    return out


def access_review(rt: "Runtime") -> dict[str, Any]:
    agents = []
    for name in rt.settings.agent_names():
        cfg = rt.settings.agent_config(name)
        tools = rt.tools_for(name)
        agents.append({
            "agent": name, "title": cfg.get("title"), "department": cfg.get("department"),
            "reports_to": cfg.get("reports_to"), "independent": bool(cfg.get("independent")),
            "provider": cfg.get("provider"), "model": cfg.get("model"),
            "tools": [{"name": t, "access": rt.registry.get(t).access.value if t in rt.registry else "UNKNOWN"}
                      for t in tools],
        })
    people = [{"id": p["id"], "name": p.get("name"), "roles": p.get("roles", []),
               "placeholder": bool(p.get("placeholder"))} for p in rt.settings.org.get("people", [])]
    issues = [str(i) for i in validate(rt.settings, rt.registry, rt.workflows())]
    return {"generated_at": datetime.now(timezone.utc).isoformat(), "agents": agents, "people": people, "issues": issues}


def usage_report(rt: "Runtime") -> dict[str, Any]:
    path = rt.settings.var_dir / "usage.jsonl"
    totals: dict[tuple[str, str], dict[str, float]] = defaultdict(lambda: {"calls": 0, "input_tokens": 0, "output_tokens": 0})
    if path.exists():
        for line in path.read_text().splitlines():
            if not line.strip():
                continue
            u = json.loads(line)
            t = totals[(u["agent"], u["model"])]
            t["calls"] += 1
            t["input_tokens"] += u.get("input_tokens", 0)
            t["output_tokens"] += u.get("output_tokens", 0)
    pricing = rt.settings.models.get("pricing") or {}
    rows = []
    for (agent, model), t in sorted(totals.items()):
        row = {"agent": agent, "model": model, **t}
        if model in pricing:
            p = pricing[model]
            row["est_cost_usd"] = round(t["input_tokens"] / 1e6 * p["input"] + t["output_tokens"] / 1e6 * p["output"], 4)
        rows.append(row)
    return {"rows": rows, "pricing_configured": bool(pricing)}
