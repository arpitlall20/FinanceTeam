import json
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from financeteam.web.server import HttpError, WebApp, make_handler


@pytest.fixture
def app(rt):
    return WebApp(rt, "mock")


def _wait(app, job_id, timeout=20):
    end = time.time() + timeout
    while time.time() < end:
        job = app.handle("GET", f"/api/jobs/{job_id}", {}, {})
        if job["status"] != "running":
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_run_approve_and_execute_via_api(app):
    job = app.handle("POST", "/api/runs", {}, {"workflow": "month_end_close", "period": "2026-11", "person": "arpit"})
    done = _wait(app, job["id"])
    assert done["status"] == "done"
    run = app.handle("GET", f"/api/runs/{done['result']}", {}, {})
    assert run["state"]["status"] == "awaiting_approval" and run["summary"]

    pending = app.handle("GET", "/api/approvals", {"status": ["pending"]}, {})
    journal = next(a for a in pending if a["action"] == "post_journal_entry")
    assert journal["brief"]["effect"] and journal["agent_review"]["recommendation"] == "APPROVE"
    with pytest.raises(Exception, match="read the approval brief"):
        app.handle("POST", f"/api/approvals/{journal['id']}/approve", {}, {"person": "arpit"})
    out = app.handle("POST", f"/api/approvals/{journal['id']}/approve", {}, {"person": "arpit", "acknowledged": True})
    assert out["status"] == "executed"
    # cannot execute twice
    with pytest.raises(Exception):
        app.handle("POST", f"/api/approvals/{journal['id']}/approve", {}, {"person": "arpit", "acknowledged": True})


def test_reject_needs_reason_and_person(app, rt):
    req = rt.approvals.request(action="report_signoff", requested_by="reporter", payload={}, summary="x")
    with pytest.raises(HttpError):
        app.handle("POST", f"/api/approvals/{req['id']}/reject", {}, {"person": "arpit", "reason": ""})
    with pytest.raises(HttpError):
        app.handle("POST", f"/api/approvals/{req['id']}/approve", {}, {})
    assert app.handle("POST", f"/api/approvals/{req['id']}/reject", {}, {"person": "arpit", "reason": "no"})["status"] == "rejected"


def test_input_validation(app):
    with pytest.raises(HttpError):
        app.handle("POST", "/api/runs", {}, {"workflow": "month_end_close", "period": "bad", "person": "arpit"})
    with pytest.raises(HttpError):
        app.handle("GET", "/api/runs/../../etc", {}, {})
    with pytest.raises(HttpError):
        app.handle("GET", "/api/config/secrets", {}, {})


def test_read_endpoints(app):
    for path in ["/api/overview", "/api/org", "/api/agents", "/api/workflows", "/api/it/health",
                 "/api/it/access-review", "/api/it/usage", "/api/audit", "/api/audit/verify", "/api/findings",
                 "/api/config/policies"]:
        app.handle("GET", path, {}, {})


def test_http_guards(app):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = make_handler(app, {f"127.0.0.1:{port}"}, None)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    try:
        assert b"FinanceTeam" in urllib.request.urlopen(base + "/").read()
        # cross-site style POST (no custom header) is refused
        req = urllib.request.Request(base + "/api/ask", data=b'{"agent":"analyst","question":"hi"}',
                                     headers={"Content-Type": "text/plain"}, method="POST")
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403
        # DNS-rebinding style Host header is refused
        req = urllib.request.Request(base + "/api/org", headers={"Host": "evil.example:80"})
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req)
        assert e.value.code == 403
        ok = urllib.request.Request(base + "/api/org")
        assert json.loads(urllib.request.urlopen(ok).read())["people"]
    finally:
        httpd.shutdown()
