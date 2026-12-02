"""Deterministic workflow runner.

The sequence of work is defined in code/YAML (workflows/*.yaml), not improvised by a model —
that keeps finance processes repeatable and auditable. Within each step, the agent is free to
use its tools.

Step fields:
  id, agent, task           – who does what ({period} / {prior_period} are filled in)
  uses: [step ids]          – which earlier outputs are passed as context (default: all)
  checker: <agent>          – independent reviewer (maker–checker); must differ from agent
  on_fail: halt | escalate  – if the checker fails the work: stop, or raise an exception_review
  signoff: <action>         – create a human approval (e.g. report_signoff) for this output
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import yaml

from ..governance.sod import validate

if TYPE_CHECKING:
    from ..runtime import Runtime


class WorkflowError(Exception):
    pass


def _prior(period: str) -> str:
    y, m = map(int, period.split("-"))
    y, m = (y - 1, 12) if m == 1 else (y, m - 1)
    return f"{y:04d}-{m:02d}"


def load_workflow(rt: "Runtime", name: str) -> dict[str, Any]:
    path = rt.settings.workflows_dir / f"{name}.yaml"
    if not path.exists():
        available = [p.stem for p in rt.settings.workflows_dir.glob("*.yaml")]
        raise WorkflowError(f"No workflow '{name}'. Available: {available}")
    return yaml.safe_load(path.read_text())


def parse_verdict(text: str) -> dict[str, Any]:
    for m in reversed(list(re.finditer(r"\{[^{}]*\"verdict\"[^{}]*\}", text, re.S))):
        try:
            v = json.loads(m.group(0))
            v["verdict"] = str(v.get("verdict", "")).upper()
            return v
        except ValueError:
            continue
    return {"verdict": "UNKNOWN", "findings": ["Checker did not return a parseable verdict"]}


REVIEW_TASK = """Independently review the work below, produced by the {maker} agent for step "{step}" \
(period {period}). Re-perform key figures with your tools rather than trusting them. \
End with a JSON object: {{"verdict": "PASS" | "FAIL", "findings": ["..."]}}"""


def run_workflow(rt: "Runtime", name: str, period: str, initiated_by: str = "cli") -> dict[str, Any]:
    if not re.fullmatch(r"\d{4}-\d{2}", period):
        raise WorkflowError("period must be YYYY-MM")
    wf = load_workflow(rt, name)

    errors = [i for i in validate(rt.settings, rt.registry, [wf]) if i.level == "error"]
    if errors:
        raise WorkflowError("Configuration errors block this run:\n" + "\n".join(map(str, errors)))

    run_id = f"run_{datetime.now(timezone.utc):%Y%m%dT%H%M%S}_{uuid.uuid4().hex[:6]}"
    run_dir = rt.settings.var_dir / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    vars_ = {"period": period, "prior_period": _prior(period)}
    state: dict[str, Any] = {"run_id": run_id, "workflow": name, "period": period, "status": "running",
                             "initiated_by": initiated_by, "started_at": datetime.now(timezone.utc).isoformat(),
                             "steps": [], "approvals": []}
    rt.audit.record("workflow.started", initiated_by, {"workflow": name, "period": period}, run_id)
    outputs: dict[str, str] = {}

    def save() -> None:
        (run_dir / "state.json").write_text(json.dumps(state, indent=2, default=str))

    for step in wf["steps"]:
        sid = step["id"]
        uses = step.get("uses") or list(outputs)
        context = "\n\n".join(f"## Output of step '{u}'\n{outputs[u]}" for u in uses if u in outputs)
        res = rt.agent(step["agent"]).run(step["task"].format(**vars_), context=context, run_id=run_id)
        outputs[sid] = res.text
        rec: dict[str, Any] = {"id": sid, "agent": step["agent"], "output": res.text,
                               "tool_calls": res.tool_calls, "approvals_requested": res.approvals_requested,
                               "usage": res.usage, "stopped_early": res.stopped_early}
        state["approvals"].extend(res.approvals_requested)

        if step.get("checker"):
            review = rt.agent(step["checker"]).run(
                REVIEW_TASK.format(maker=step["agent"], step=sid, **vars_),
                context=f"## Work under review\n{res.text}", run_id=run_id)
            verdict = parse_verdict(review.text)
            rec["review"] = {"checker": step["checker"], "verdict": verdict["verdict"],
                             "findings": verdict.get("findings", []), "output": review.text}
            outputs[f"{sid}__review"] = review.text
            if verdict["verdict"] != "PASS":
                if step.get("on_fail", "escalate") == "halt":
                    state["steps"].append(rec)
                    state["status"] = "halted"
                    rt.audit.record("workflow.halted", step["checker"], {"step": sid, "verdict": verdict}, run_id)
                    save()
                    return state
                exc = rt.approvals.request(action="exception_review", requested_by=step["checker"],
                                           payload={"step": sid, "findings": verdict.get("findings", [])},
                                           summary=f"Checker {step['checker']} did not pass step '{sid}'",
                                           run_id=run_id)
                state["approvals"].append(exc["id"])
                rec["exception_review"] = exc["id"]

        if step.get("signoff"):
            path = run_dir / f"{sid}.md"
            path.write_text(res.text)
            so = rt.approvals.request(action=step["signoff"], requested_by=step["agent"],
                                      payload={"run_id": run_id, "document": str(path)},
                                      summary=f"Sign off '{sid}' for {period}", run_id=run_id)
            state["approvals"].append(so["id"])
            rec["signoff"] = so["id"]
        state["steps"].append(rec)
        save()

    state["status"] = "awaiting_approval" if state["approvals"] else "completed"
    state["finished_at"] = datetime.now(timezone.utc).isoformat()
    (run_dir / "summary.md").write_text(render_summary(state))
    rt.audit.record("workflow.finished", "orchestrator", {"status": state["status"],
                                                          "approvals": state["approvals"]}, run_id)
    save()
    return state


def render_summary(state: dict[str, Any]) -> str:
    lines = [f"# {state['workflow']} — {state['period']}", "",
             f"Run: `{state['run_id']}`  ", f"Status: **{state['status']}**", ""]
    for s in state["steps"]:
        lines.append(f"## {s['id']} ({s['agent']})")
        if "review" in s:
            lines.append(f"*Review by {s['review']['checker']}: {s['review']['verdict']}*")
        lines += ["", s["output"].strip(), ""]
    if state["approvals"]:
        lines += ["## Awaiting human approval", ""] + [f"- `{a}`" for a in state["approvals"]]
        lines += ["", "Review with `financeteam approvals list`."]
    return "\n".join(lines)
