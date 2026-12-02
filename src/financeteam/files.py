"""Attachments in, generated files out.

Attachments (what you give an agent):
    PDF and images  → sent to the model natively (Claude reads them directly); a text version of
                      PDFs is kept for providers that can't read PDFs.
    Excel, Word, CSV, text, JSON, Markdown → converted to text the model can read.

Generated files (what an agent makes for you, via the create_file tool):
    xlsx, csv, docx, md, txt, html, json → saved under var/outputs/<run or ask id>/ and
    downloadable from the web app. These are FinanceTeam's own files, not changes to your ledger.
"""

from __future__ import annotations

import base64
import csv
import io
import json
import re
from pathlib import Path
from typing import Any

MAX_FILES = 10
MAX_FILE_BYTES = 15 * 1024 * 1024
MAX_TOTAL_BYTES = 30 * 1024 * 1024
MAX_TEXT_CHARS = 150_000          # per attachment, after conversion

IMAGE_TYPES = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp"}
TEXT_TYPES = {".txt", ".csv", ".tsv", ".md", ".json", ".xml", ".log"}
SUPPORTED = sorted(set(IMAGE_TYPES) | TEXT_TYPES | {".pdf", ".xlsx", ".xlsm", ".docx"})


class FileError(Exception):
    pass


def safe_name(name: str, max_len: int = 80) -> str:
    base = Path(str(name)).name
    base = re.sub(r"[^A-Za-z0-9 ._()-]", "_", base).strip(" .")
    if not base:
        raise FileError("Invalid file name")
    stem, dot, ext = base.rpartition(".")
    if not dot:
        stem, ext = base, ""
    return (stem[: max_len - len(ext) - 1] + ("." + ext if ext else "")) if len(base) > max_len else base


def _truncate(text: str) -> str:
    if len(text) <= MAX_TEXT_CHARS:
        return text
    return text[:MAX_TEXT_CHARS] + f"\n…[truncated: {len(text) - MAX_TEXT_CHARS:,} more characters not shown]"


# ----------------------------------------------------------------------------- conversions
def xlsx_to_text(data: bytes) -> str:
    import warnings

    from openpyxl import load_workbook

    with warnings.catch_warnings():          # e.g. "Data Validation extension is not supported" — harmless
        warnings.simplefilter("ignore", UserWarning)
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    parts = []
    for ws in wb.worksheets:
        buf = io.StringIO()
        w = csv.writer(buf)
        n = 0
        for row in ws.iter_rows(values_only=True):
            if row is None or all(v is None for v in row):
                continue
            w.writerow(["" if v is None else v for v in row])
            n += 1
            if n >= 5000:
                buf.write("…[more rows not shown]\n")
                break
        parts.append(f"## Sheet: {ws.title}\n{buf.getvalue()}")
    return "\n".join(parts)


def docx_to_text(data: bytes) -> str:
    import docx

    d = docx.Document(io.BytesIO(data))
    out = [p.text for p in d.paragraphs if p.text.strip()]
    for i, t in enumerate(d.tables, 1):
        out.append(f"\n[Table {i}]")
        for r in t.rows:
            out.append(" | ".join(c.text.strip() for c in r.cells))
    return "\n".join(out)


def pdf_to_text(data: bytes) -> str:
    try:
        from pypdf import PdfReader
    except ImportError:
        return "[PDF text extraction unavailable: install pypdf]"
    try:
        reader = PdfReader(io.BytesIO(data))
        return "\n\n".join(f"[Page {i}]\n{(p.extract_text() or '').strip()}" for i, p in enumerate(reader.pages, 1))
    except Exception as exc:  # noqa: BLE001
        return f"[Could not read PDF text: {exc}]"


# ----------------------------------------------------------------------------- attachments in
def prepare_attachments(files: list[dict[str, Any]], dest: Path) -> list[dict[str, Any]]:
    """files: [{"name": str, "data": base64 str}] → neutral content blocks (see llm/base.py).
    Saves originals to `dest` so the audit trail can point at exactly what the agent saw."""
    if not files:
        return []
    if len(files) > MAX_FILES:
        raise FileError(f"At most {MAX_FILES} attachments at a time")
    dest.mkdir(parents=True, exist_ok=True)
    blocks, total = [], 0
    for f in files:
        name = safe_name(f.get("name", ""))
        ext = Path(name).suffix.lower()
        if ext not in SUPPORTED:
            raise FileError(f"{name}: unsupported type. Supported: {', '.join(SUPPORTED)}")
        try:
            raw = base64.b64decode(f.get("data", ""), validate=True)
        except (ValueError, TypeError) as exc:
            raise FileError(f"{name}: could not read the file") from exc
        if len(raw) > MAX_FILE_BYTES:
            raise FileError(f"{name}: larger than {MAX_FILE_BYTES // 1024 // 1024} MB")
        total += len(raw)
        if total > MAX_TOTAL_BYTES:
            raise FileError(f"Attachments larger than {MAX_TOTAL_BYTES // 1024 // 1024} MB in total")
        (dest / name).write_bytes(raw)
        b64 = base64.b64encode(raw).decode()
        meta = {"name": name, "size": len(raw)}
        if ext in IMAGE_TYPES:
            blocks.append({"type": "image", "media_type": IMAGE_TYPES[ext], "data": b64, **meta})
        elif ext == ".pdf":
            blocks.append({"type": "document", "media_type": "application/pdf", "data": b64,
                           "fallback_text": _truncate(pdf_to_text(raw)), **meta})
        else:
            try:
                if ext in (".xlsx", ".xlsm"):
                    text = xlsx_to_text(raw)
                elif ext == ".docx":
                    text = docx_to_text(raw)
                else:
                    text = raw.decode("utf-8", errors="replace")
            except Exception as exc:  # noqa: BLE001
                raise FileError(f"{name}: could not read the file ({exc.__class__.__name__})") from exc
            blocks.append({"type": "text", "attachment": name, "size": len(raw),
                           "text": f'<attachment name="{name}">\n{_truncate(text)}\n</attachment>'})
    return blocks


def describe_attachments(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Safe summary for the audit log (no file contents)."""
    return [{"name": b.get("name") or b.get("attachment"), "kind": b["type"], "size": b.get("size")} for b in blocks]


# ----------------------------------------------------------------------------- generated files out
FORMATS = {"xlsx", "csv", "docx", "md", "txt", "html", "json"}
MAX_OUTPUT_CHARS = 2_000_000


def _md_to_docx(title: str | None, content: str) -> bytes:
    import docx

    d = docx.Document()
    if title:
        d.add_heading(title, level=0)
    table_rows: list[list[str]] = []

    def flush_table() -> None:
        rows = [r for r in table_rows if not re.fullmatch(r"[\s|:-]+", "|".join(r))]
        if rows:
            t = d.add_table(rows=len(rows), cols=max(len(r) for r in rows))
            t.style = "Table Grid"
            for i, r in enumerate(rows):
                for j, c in enumerate(r):
                    t.cell(i, j).text = c
                    if i == 0:
                        for run in t.cell(i, j).paragraphs[0].runs:
                            run.bold = True
        table_rows.clear()

    for line in content.splitlines():
        s = line.rstrip()
        if s.strip().startswith("|") and s.strip().endswith("|"):
            table_rows.append([c.strip() for c in s.strip().strip("|").split("|")])
            continue
        flush_table()
        if m := re.match(r"^(#{1,4})\s+(.*)", s):
            d.add_heading(m.group(2), level=len(m.group(1)))
        elif m := re.match(r"^\s*[-*]\s+(.*)", s):
            d.add_paragraph(m.group(1), style="List Bullet")
        elif m := re.match(r"^\s*\d+\.\s+(.*)", s):
            d.add_paragraph(m.group(1), style="List Number")
        elif s.strip():
            p = d.add_paragraph()
            for part in re.split(r"(\*\*[^*]+\*\*)", s):
                if part.startswith("**") and part.endswith("**"):
                    p.add_run(part[2:-2]).bold = True
                elif part:
                    p.add_run(part)
    flush_table()
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


def _xlsx(sheets: list[dict[str, Any]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = Workbook()
    wb.remove(wb.active)
    for sh in sheets or [{"name": "Sheet1", "columns": [], "rows": []}]:
        ws = wb.create_sheet(re.sub(r"[\[\]:*?/\\]", "_", str(sh.get("name") or "Sheet"))[:31])
        cols = sh.get("columns") or []
        if cols:
            ws.append(cols)
            for c in ws[1]:
                c.font = Font(bold=True, color="FFFFFF")
                c.fill = PatternFill("solid", fgColor="2F5BEA")
            ws.freeze_panes = "A2"
        for row in (sh.get("rows") or [])[:100_000]:
            ws.append(list(row))
        for i in range(1, ws.max_column + 1):
            width = max((len(str(c.value)) for c in ws[get_column_letter(i)] if c.value is not None), default=8)
            ws.column_dimensions[get_column_letter(i)].width = min(max(10, width + 2), 60)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def create_output_file(out_dir: Path, filename: str, fmt: str, *, title: str | None = None,
                       content: str | None = None, sheets: list[dict[str, Any]] | None = None,
                       columns: list[str] | None = None, rows: list[list[Any]] | None = None) -> Path:
    fmt = (fmt or "").lower()
    if fmt not in FORMATS:
        raise FileError(f"format must be one of {sorted(FORMATS)}")
    name = safe_name(filename)
    if not name.lower().endswith("." + fmt):
        name = f"{Path(name).stem}.{fmt}"
    if content and len(content) > MAX_OUTPUT_CHARS:
        raise FileError("content too large")
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / name

    if fmt == "xlsx":
        if not sheets and (columns or rows):
            sheets = [{"name": title or "Sheet1", "columns": columns or [], "rows": rows or []}]
        if not sheets:
            raise FileError("xlsx needs 'sheets' (or 'columns' + 'rows')")
        path.write_bytes(_xlsx(sheets))
    elif fmt == "csv":
        if rows is None and sheets:
            columns, rows = sheets[0].get("columns"), sheets[0].get("rows")
        if rows is None:
            raise FileError("csv needs 'columns' and 'rows'")
        buf = io.StringIO()
        w = csv.writer(buf)
        if columns:
            w.writerow(columns)
        w.writerows(rows)
        path.write_text(buf.getvalue(), encoding="utf-8-sig")
    elif fmt == "docx":
        path.write_bytes(_md_to_docx(title, content or ""))
    elif fmt == "json":
        try:
            parsed = json.loads(content or "null")
        except ValueError as exc:
            raise FileError("json content is not valid JSON") from exc
        path.write_text(json.dumps(parsed, indent=2))
    else:
        text = content or ""
        if fmt == "md" and title and not text.lstrip().startswith("#"):
            text = f"# {title}\n\n{text}"
        path.write_text(text, encoding="utf-8")
    return path


def list_outputs(var_dir: Path, ref: str) -> list[dict[str, Any]]:
    d = var_dir / "outputs" / ref
    if not d.exists():
        return []
    return [{"name": p.name, "size": p.stat().st_size} for p in sorted(d.iterdir()) if p.is_file()]
