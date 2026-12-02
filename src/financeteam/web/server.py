"""FinanceTeam web app: a local control centre for the CFO/CTO.

    financeteam web                    # http://127.0.0.1:8000
    financeteam --provider mock web    # offline demo

Standard library only (no extra installs). Long jobs (workflow runs, agent questions) run in
background threads; the page polls for their status.

Security model (local use):
  * Binds to 127.0.0.1 by default. Binding elsewhere requires FINANCETEAM_WEB_TOKEN.
  * Host header is checked (blocks DNS-rebinding), and every POST must be JSON with an
    X-FinanceTeam header (blocks cross-site form posts from other websites).
  * "Acting as" is chosen in the page, like the CLI's --as flag. It is NOT authentication —
    put SSO in front before sharing this beyond your own laptop (docs/SECURITY.md).
"""

from __future__ import annotations

import json
import re
import threading
import traceback
import uuid
from datetime import datetime, timezone
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from .. import ai_settings
from ..ai_settings import SettingsError
from ..files import SUPPORTED, FileError, list_outputs, prepare_attachments
from ..governance.approvals import ApprovalError
from ..it.health import access_review, run_health_checks, usage_report
from ..orchestrator.workflow import WorkflowError, run_workflow
from ..runtime import Runtime, build_runtime

STATIC = Path(__file__).parent / "static"
CONFIG_FILES = {"org", "agents", "policies", "models", "integrations"}
RUN_ID = re.compile(r"^run_[A-Za-z0-9_]+$")
APR_ID = re.compile(r"^apr_[a-f0-9]+$")
REF_ID = re.compile(r"^(run|ask)_[A-Za-z0-9_]+$")
MAX_BODY = 45 * 1024 * 1024          # room for attachments (base64)
MIME = {".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".csv": "text/csv", ".md": "text/markdown", ".txt": "text/plain", ".html": "text/html",
        ".json": "application/json"}


class HttpError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class WebApp:
    def __init__(self, rt: Runtime, provider_label: str):
        self.rt = rt
        self.provider_label = provider_label
        self.jobs: dict[str, dict[str, Any]] = {}
        self.jobs_lock = threading.Lock()

    # ---- background jobs ----------------------------------------------------
    def _start_job(self, kind: str, label: str, fn) -> dict[str, Any]:
        job = {"id": "job_" + uuid.uuid4().hex[:8], "kind": kind, "label": label, "status": "running",
               "started_at": _now(), "finished_at": None, "result": None, "error": None}
        with self.jobs_lock:
            self.jobs[job["id"]] = job

        def target() -> None:
            try:
                job["result"] = fn()
                job["status"] = "done"
            except Exception as exc:  # noqa: BLE001
                job["status"] = "failed"
                job["error"] = str(exc)
                traceback.print_exc()
            job["finished_at"] = _now()

        threading.Thread(target=target, daemon=True).start()
        return job

    # ---- helpers --------------------------------------------------------------
    def _runs(self) -> list[dict[str, Any]]:
        runs_dir = self.rt.settings.var_dir / "runs"
        out = []
        if runs_dir.exists():
            for d in sorted(runs_dir.iterdir(), reverse=True):
                f = d / "state.json"
                if f.exists():
                    s = json.loads(f.read_text())
                    out.append({k: s.get(k) for k in ("run_id", "workflow", "period", "status", "initiated_by",
                                                      "started_at", "finished_at")}
                               | {"steps": len(s.get("steps", [])), "approvals": len(s.get("approvals", []))})
        return out

    def _people(self) -> list[dict[str, Any]]:
        return self.rt.settings.org.get("people", [])

    def _require_person(self, person_id: str | None) -> str:
        if not person_id:
            raise HttpError(400, "Choose who you are acting as")
        return person_id

    # ---- routes ---------------------------------------------------------------
    def handle(self, method: str, path: str, query: dict[str, list[str]], body: dict[str, Any]) -> Any:
        rt = self.rt
        q = lambda k, d=None: (query.get(k) or [d])[0]  # noqa: E731

        if method == "GET":
            if path == "/api/overview":
                pending = rt.approvals.list("pending")
                health = run_health_checks(rt)
                return {
                    "organization": rt.settings.org.get("organization", {}),
                    "provider": self._provider_label(),
                    "mode": "demo" if rt.settings.provider_override == "mock" else "live",
                    "pending_approvals": len(pending),
                    "pending_amount": round(sum(p.get("amount") or 0 for p in pending), 2),
                    "health": health,
                    "health_summary": {s: sum(1 for c in health if c["status"] == s) for s in ("ok", "warn", "fail")},
                    "recent_runs": self._runs()[:5],
                    "agents": len(rt.settings.agent_names()),
                    "jobs": self._jobs_list()[:5],
                }
            if path == "/api/org":
                return {"organization": rt.settings.org.get("organization", {}), "people": self._people(),
                        "roles": rt.settings.org.get("roles", {}),
                        "agent_roles": rt.settings.org.get("agent_roles", {})}
            if path == "/api/agents":
                return [{**a, "purpose": rt.settings.agent_config(a["agent"]).get("purpose", "")}
                        for a in access_review(rt)["agents"]]
            if path == "/api/workflows":
                return [{"name": w.get("name"), "description": w.get("description"), "owner": w.get("owner"),
                         "steps": [{"id": s["id"], "agent": s["agent"], "checker": s.get("checker"),
                                    "signoff": s.get("signoff")} for s in w.get("steps", [])]}
                        for w in rt.workflows()]
            if path == "/api/approvals":
                status = q("status", "pending")
                items = rt.approvals.list(None if status == "all" else status)
                return sorted(items, key=lambda a: a["created_at"], reverse=True)
            if m := re.fullmatch(r"/api/approvals/([^/]+)", path):
                if not APR_ID.match(m.group(1)):
                    raise HttpError(404, "not found")
                return rt.approvals.get(m.group(1))
            if path == "/api/runs":
                return self._runs()
            if m := re.fullmatch(r"/api/runs/([^/]+)", path):
                rid = m.group(1)
                d = rt.settings.var_dir / "runs" / rid
                if not RUN_ID.match(rid) or not (d / "state.json").exists():
                    raise HttpError(404, "run not found")
                summary = d / "summary.md"
                return {"state": json.loads((d / "state.json").read_text()),
                        "summary": summary.read_text() if summary.exists() else "",
                        "files": list_outputs(rt.settings.var_dir, rid)}
            if m := re.fullmatch(r"/api/jobs/([^/]+)", path):
                job = self.jobs.get(m.group(1))
                if not job:
                    raise HttpError(404, "job not found")
                return job
            if path == "/api/jobs":
                return self._jobs_list()
            if path == "/api/it/health":
                return run_health_checks(rt)
            if path == "/api/it/access-review":
                return access_review(rt)
            if path == "/api/it/usage":
                return usage_report(rt)
            if path == "/api/audit":
                n = min(int(q("n", "100")), 1000)
                return list(reversed(rt.audit.tail(n)))
            if path == "/api/audit/verify":
                ok, msg = rt.audit.verify()
                return {"intact": ok, "detail": msg}
            if path == "/api/findings":
                f = rt.settings.var_dir / "findings.jsonl"
                return [json.loads(x) for x in f.read_text().splitlines() if x.strip()][::-1] if f.exists() else []
            if m := re.fullmatch(r"/api/outputs/([^/]+)", path):
                if not REF_ID.match(m.group(1)):
                    raise HttpError(404, "not found")
                return list_outputs(rt.settings.var_dir, m.group(1))
            if path == "/api/integrations":
                return self._integrations()
            if path == "/api/files/supported":
                return {"types": SUPPORTED, "max_files": 10, "max_mb_each": 15, "max_mb_total": 30}
            if path == "/api/settings/ai":
                return ai_settings.status(rt)
            if m := re.fullmatch(r"/api/config/([a-z]+)", path):
                if m.group(1) not in CONFIG_FILES:
                    raise HttpError(404, "unknown config")
                return {"name": m.group(1), "text": (rt.settings.config_dir / f"{m.group(1)}.yaml").read_text()}

        if method == "POST":
            if m := re.fullmatch(r"/api/approvals/([^/]+)/(approve|reject)", path):
                aid, action = m.groups()
                if not APR_ID.match(aid):
                    raise HttpError(404, "not found")
                person = self._require_person(body.get("person"))
                if action == "reject":
                    reason = (body.get("reason") or "").strip()
                    if not reason:
                        raise HttpError(400, "A reason is required to reject")
                    return rt.approvals.reject(aid, person, reason)
                req = rt.approvals.approve(aid, person, body.get("note", ""),
                                           acknowledged=body.get("acknowledged") is True)
                if req["status"] == "approved":
                    req = rt.execute_approved(aid)
                return req
            if path == "/api/settings/ai/test":
                return ai_settings.test_key(rt, body.get("provider", "anthropic"), body.get("api_key", ""),
                                            body.get("base_url"))
            if path == "/api/settings/ai/save":
                return ai_settings.save_key(rt, self._require_person(body.get("person")),
                                            body.get("provider", "anthropic"), body.get("api_key", ""),
                                            body.get("base_url"))
            if path == "/api/settings/ai/remove":
                return ai_settings.remove_key(rt, self._require_person(body.get("person")),
                                              body.get("provider", "anthropic"))
            if path == "/api/settings/ai/mode":
                return ai_settings.set_mode(rt, self._require_person(body.get("person")), body.get("mode", ""))
            if path == "/api/runs":
                wf, period = body.get("workflow"), body.get("period", "")
                person = self._require_person(body.get("person"))
                if not re.fullmatch(r"\d{4}-\d{2}", period):
                    raise HttpError(400, "Period must be YYYY-MM")
                if wf not in {w.get("name") for w in rt.workflows()}:
                    raise HttpError(400, f"Unknown workflow '{wf}'")
                return self._start_job("run", f"{wf} {period}",
                                       lambda: run_workflow(rt, wf, period, initiated_by=person)["run_id"])
            if path == "/api/ask":
                agent, question = body.get("agent"), (body.get("question") or "").strip()
                if agent not in rt.settings.agent_names():
                    raise HttpError(400, "Unknown agent")
                if not question:
                    raise HttpError(400, "Ask a question")
                ref = "ask_" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + "_" + uuid.uuid4().hex[:6]
                blocks = prepare_attachments(body.get("attachments") or [],
                                             rt.settings.var_dir / "uploads" / ref)
                names = [b.get("name") or b.get("attachment") for b in blocks]

                def ask() -> dict[str, Any]:
                    res = rt.agent(agent).run(question, run_id=ref, attachments=blocks)
                    return {"agent": agent, "question": question, "answer": res.text, "ref": ref,
                            "attachments": names, "files": list_outputs(rt.settings.var_dir, ref),
                            "tool_calls": res.tool_calls, "approvals_requested": res.approvals_requested}

                label = f"{agent}: {question[:60]}" + (f" (+{len(names)} file{'s' if len(names) > 1 else ''})" if names else "")
                return self._start_job("ask", label, ask)

        raise HttpError(404, f"No route {method} {path}")

    def _integrations(self) -> dict[str, Any]:
        from ..integrations.mcp_bridge import mcp_available

        rt = self.rt
        try:
            ok, detail = rt.ledger.health_check()
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, str(exc)
        servers = []
        for srv in rt.settings.integrations.get("mcp_servers") or []:
            tools = [{"name": t.name, "access": t.access.value, "description": t.description}
                     for t in rt.registry.tools.values() if t.source == f"mcp:{srv['name']}"]
            servers.append({"name": srv["name"], "command": " ".join([srv.get("command", "")] + srv.get("args", [])),
                            "grant_to": srv.get("grant_to", []), "write_tools": srv.get("write_tools", []),
                            "connected": bool(tools), "tools": tools})
        return {
            "ledger": {"type": rt.ledger.name, "healthy": ok, "detail": detail,
                       "bank_account": rt.ledger.bank_account},
            "mcp_installed": mcp_available(),
            "mcp_servers": servers,
            "warnings": rt.integration_warnings,
            "grants": rt.grants,
        }

    def _provider_label(self) -> str:
        o = self.rt.settings.provider_override
        if o == "mock":
            return "demo (offline mock)"
        if o:
            return o
        used = sorted({self.rt.settings.agent_config(a).get("provider") for a in self.rt.settings.agent_names()})
        return ", ".join({"anthropic": "Claude"}.get(u, u) for u in used)

    def _jobs_list(self) -> list[dict[str, Any]]:
        with self.jobs_lock:
            jobs = list(self.jobs.values())
        return sorted(({k: v for k, v in j.items() if k != "result"} for j in jobs),
                      key=lambda j: j["started_at"], reverse=True)


def make_handler(app: WebApp, allowed_hosts: set[str], token: str | None):
    class Handler(BaseHTTPRequestHandler):
        server_version = "FinanceTeam"

        def log_message(self, fmt: str, *args: Any) -> None:  # quieter console
            if "/api/jobs/" not in (args[0] if args else ""):
                super().log_message(fmt, *args)

        def _send(self, status: int, payload: Any, ctype: str = "application/json") -> None:
            data = payload if isinstance(payload, bytes) else json.dumps(payload, default=str).encode()
            self.send_response(status)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Content-Security-Policy",
                             "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
                             "img-src 'self' data:")
            self.end_headers()
            self.wfile.write(data)

        def _guard(self) -> None:
            host = (self.headers.get("Host") or "").lower()
            if host not in allowed_hosts:
                raise HttpError(403, "Host not allowed")
            if token and self.headers.get("X-Token") != token and \
                    parse_qs(urlparse(self.path).query).get("token", [None])[0] != token:
                raise HttpError(401, "Token required")

        def _dispatch(self, method: str) -> None:
            try:
                self._guard()
                url = urlparse(self.path)
                if method == "GET" and url.path in ("/", "/index.html"):
                    return self._send(200, (STATIC / "index.html").read_bytes(), "text/html; charset=utf-8")
                if method == "GET" and (m := re.fullmatch(r"/api/outputs/([^/]+)/([^/]+)", url.path)):
                    return self._download(*m.groups())
                body: dict[str, Any] = {}
                if method == "POST":
                    if self.headers.get("X-FinanceTeam") != "1" or \
                            "application/json" not in (self.headers.get("Content-Type") or ""):
                        raise HttpError(403, "Bad request origin")
                    length = int(self.headers.get("Content-Length") or 0)
                    if length > (MAX_BODY if url.path == "/api/ask" else 1_000_000):
                        raise HttpError(413, "Request too large")
                    body = json.loads(self.rfile.read(length) or b"{}")
                self._send(200, app.handle(method, url.path, parse_qs(url.query), body))
            except HttpError as e:
                self._send(e.status, {"error": str(e)})
            except (ApprovalError, WorkflowError, SettingsError, FileError, KeyError, ValueError) as e:
                self._send(400, {"error": str(e)})
            except Exception as e:  # noqa: BLE001
                traceback.print_exc()
                self._send(500, {"error": f"Server error: {e}"})

        def _download(self, ref: str, name: str) -> None:
            from urllib.parse import unquote

            name = unquote(name)
            base = (app.rt.settings.var_dir / "outputs" / ref).resolve()
            path = (base / name).resolve()
            if not REF_ID.match(ref) or path.parent != base or not path.is_file():
                raise HttpError(404, "file not found")
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", MIME.get(path.suffix.lower(), "application/octet-stream"))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Content-Disposition", f'attachment; filename="{path.name}"')
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._dispatch("GET")

        def do_POST(self) -> None:  # noqa: N802
            self._dispatch("POST")

    return Handler


def serve(host: str = "127.0.0.1", port: int = 8000, provider: str | None = None,
          rt: Runtime | None = None) -> None:
    import os

    token = os.environ.get("FINANCETEAM_WEB_TOKEN") or None
    if host not in ("127.0.0.1", "localhost") and not token:
        raise SystemExit("Refusing to listen beyond this computer without FINANCETEAM_WEB_TOKEN set.")
    rt = rt or build_runtime(provider_override=provider)
    label = "demo (offline mock)" if rt.settings.provider_override == "mock" else \
        (rt.settings.provider_override or "as configured (Claude by default)")
    allowed = {f"127.0.0.1:{port}", f"localhost:{port}", f"{host}:{port}".lower()}
    httpd = ThreadingHTTPServer((host, port), make_handler(WebApp(rt, label), allowed, token))
    print(f"FinanceTeam web app → http://{'127.0.0.1' if host in ('0.0.0.0',) else host}:{port}")
    print(f"Model provider: {label}.  Press Ctrl+C to stop.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
