import base64
import io
import json
import time
import urllib.error
import urllib.request
import threading
from http.server import ThreadingHTTPServer

import pytest

from financeteam.files import FileError, create_output_file, prepare_attachments
from financeteam.llm.anthropic_provider import AnthropicProvider
from financeteam.llm.openai_compatible import OpenAICompatibleProvider
from financeteam.web.server import WebApp, make_handler


def b64(data: bytes) -> str:
    return base64.b64encode(data).decode()


def _xlsx_bytes():
    from openpyxl import Workbook
    wb = Workbook(); ws = wb.active; ws.title = "Invoices"
    ws.append(["Invoice", "Amount"]); ws.append(["INV-9", 1234.5])
    buf = io.BytesIO(); wb.save(buf); return buf.getvalue()


def _docx_bytes():
    import docx
    d = docx.Document(); d.add_paragraph("Contract renewal at 4,000 per month")
    buf = io.BytesIO(); d.save(buf); return buf.getvalue()


def _pdf_bytes():
    from pypdf import PdfWriter
    w = PdfWriter(); w.add_blank_page(200, 200)
    buf = io.BytesIO(); w.write(buf); return buf.getvalue()


PNG = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==")


def test_prepare_all_supported_kinds(tmp_path):
    blocks = prepare_attachments([
        {"name": "inv.xlsx", "data": b64(_xlsx_bytes())},
        {"name": "contract.docx", "data": b64(_docx_bytes())},
        {"name": "statement.pdf", "data": b64(_pdf_bytes())},
        {"name": "receipt.png", "data": b64(PNG)},
        {"name": "notes.csv", "data": b64(b"a,b\n1,2\n")},
    ], tmp_path)
    kinds = [b["type"] for b in blocks]
    assert kinds == ["text", "text", "document", "image", "text"]
    assert "INV-9" in blocks[0]["text"] and "1234.5" in blocks[0]["text"]
    assert "Contract renewal" in blocks[1]["text"]
    assert "fallback_text" in blocks[2]
    assert (tmp_path / "receipt.png").exists()


def test_attachment_limits_and_bad_names(tmp_path):
    with pytest.raises(FileError, match="unsupported"):
        prepare_attachments([{"name": "virus.exe", "data": b64(b"x")}], tmp_path)
    with pytest.raises(FileError, match="At most"):
        prepare_attachments([{"name": f"{i}.txt", "data": b64(b"x")} for i in range(11)], tmp_path)
    blocks = prepare_attachments([{"name": "../../etc/passwd.txt", "data": b64(b"hi")}], tmp_path)
    assert blocks[0]["attachment"] == "passwd.txt" and (tmp_path / "passwd.txt").exists()


def test_create_files(tmp_path):
    x = create_output_file(tmp_path, "Variance Nov", "xlsx",
                           sheets=[{"name": "Var", "columns": ["Acct", "Change"], "rows": [["6300", 1500]]}])
    from openpyxl import load_workbook
    ws = load_workbook(x).active
    assert x.name == "Variance Nov.xlsx" and ws["B2"].value == 1500
    d = create_output_file(tmp_path, "memo", "docx", title="Memo",
                           content="# Heading\n- point\n| A | B |\n|---|---|\n| 1 | 2 |\n**bold** text")
    import docx
    doc = docx.Document(d)
    assert any(p.text == "point" for p in doc.paragraphs) and len(doc.tables) == 1
    c = create_output_file(tmp_path, "data", "csv", columns=["a"], rows=[[1], [2]])
    assert c.read_text(encoding="utf-8-sig").splitlines() == ["a", "1", "2"]
    with pytest.raises(FileError):
        create_output_file(tmp_path, "x", "exe", content="")


def test_providers_translate_attachments():
    msgs = [{"role": "user", "content": [
        {"type": "text", "text": "check these"},
        {"type": "image", "media_type": "image/png", "data": "AAA", "name": "r.png"},
        {"type": "document", "media_type": "application/pdf", "data": "BBB", "name": "s.pdf", "fallback_text": "PDF TEXT"}]}]
    a = AnthropicProvider._to_anthropic(msgs)[0]["content"]
    assert a[1]["type"] == "image" and a[1]["source"]["data"] == "AAA"
    assert a[2]["type"] == "document" and a[2]["title"] == "s.pdf"
    o = OpenAICompatibleProvider._to_openai("sys", msgs)[1]["content"]
    assert o[0]["type"] == "text" and "PDF TEXT" in o[0]["text"]
    assert o[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_ask_with_attachments_creates_downloadable_file(rt):
    app = WebApp(rt, "mock")
    job = app.handle("POST", "/api/ask", {}, {
        "agent": "assistant", "question": "Summarise these into an Excel spreadsheet for 2026-11",
        "attachments": [{"name": "inv.xlsx", "data": b64(_xlsx_bytes())}, {"name": "r.png", "data": b64(PNG)}]})
    for _ in range(200):
        j = app.handle("GET", f"/api/jobs/{job['id']}", {}, {})
        if j["status"] != "running":
            break
        time.sleep(0.05)
    assert j["status"] == "done", j
    r = j["result"]
    assert r["attachments"] == ["inv.xlsx", "r.png"] and "Read 2 attachment(s)" in r["answer"]
    assert r["files"] and r["files"][0]["name"].endswith(".xlsx")
    # the audit log records file names, never contents
    log = rt.audit.path.read_text()
    assert "inv.xlsx" in log and b64(PNG) not in log

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), None)
    port = httpd.server_address[1]
    httpd.RequestHandlerClass = make_handler(app, {f"127.0.0.1:{port}"}, None)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{port}/api/outputs/{r['ref']}/{r['files'][0]['name']}"
        resp = urllib.request.urlopen(url)
        assert resp.headers["Content-Disposition"].startswith("attachment") and resp.read()[:2] == b"PK"
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(f"http://127.0.0.1:{port}/api/outputs/{r['ref']}/..%2F..%2Fapprovals.json")
    finally:
        httpd.shutdown()


def test_integrations_endpoint(rt):
    x = WebApp(rt, "mock").handle("GET", "/api/integrations", {}, {})
    assert x["ledger"]["type"] == "csv" and x["ledger"]["healthy"] and x["mcp_servers"] == []
