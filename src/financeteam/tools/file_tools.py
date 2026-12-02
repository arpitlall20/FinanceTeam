"""create_file: lets an agent produce a spreadsheet, document or data file for you.

Access level INTERNAL: files are written only to FinanceTeam's own outputs folder
(var/outputs/<run or ask id>/) for you to download. Nothing in your ledger or ERP changes.
"""

from __future__ import annotations

from typing import Any

from ..files import FORMATS, FileError, create_output_file
from .base import Access, Tool, ToolContext, ToolRegistry


def _create_file(args: dict[str, Any], ctx: ToolContext) -> dict[str, Any]:
    ref = ctx.run_id or "adhoc"
    out_dir = ctx.runtime.settings.var_dir / "outputs" / ref
    try:
        path = create_output_file(out_dir, args["filename"], args["format"], title=args.get("title"),
                                  content=args.get("content"), sheets=args.get("sheets"),
                                  columns=args.get("columns"), rows=args.get("rows"))
    except FileError as exc:
        return {"created": False, "error": str(exc)}
    ctx.runtime.audit.record("file.created", ctx.agent, {"file": path.name, "ref": ref,
                                                         "bytes": path.stat().st_size}, ctx.run_id)
    return {"created": True, "file": path.name, "download": f"/api/outputs/{ref}/{path.name}",
            "note": "Tell the user the file name; they can download it from the app."}


def register_file_tools(reg: ToolRegistry) -> None:
    reg.register(Tool(
        "create_file",
        "Create a file for the user to download: an Excel workbook (xlsx: give 'sheets' = "
        "[{name, columns, rows}]), a CSV (columns + rows), a Word document (docx: give 'content' in simple "
        "Markdown — # headings, - bullets, | tables |, **bold**), or md/txt/html/json (content). "
        "Put real numbers in cells (not text). Use exact figures from tools or attachments only.",
        {"type": "object", "properties": {
            "filename": {"type": "string", "description": "e.g. 'November variance analysis'"},
            "format": {"type": "string", "enum": sorted(FORMATS)},
            "title": {"type": "string"},
            "content": {"type": "string"},
            "sheets": {"type": "array", "items": {"type": "object", "properties": {
                "name": {"type": "string"}, "columns": {"type": "array", "items": {"type": "string"}},
                "rows": {"type": "array", "items": {"type": "array"}}}}},
            "columns": {"type": "array", "items": {"type": "string"}},
            "rows": {"type": "array", "items": {"type": "array"}},
        }, "required": ["filename", "format"]},
        _create_file,
        access=Access.INTERNAL,
    ))
