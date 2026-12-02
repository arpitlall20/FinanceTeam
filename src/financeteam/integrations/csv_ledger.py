"""CSV ledger: sample data for demos, tests and offline work.

Approved journal postings are appended to var/ledger_postings.csv (sample files are never modified).
"""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from .base import LedgerConnector, in_period

GL_FIELDS = ["date", "account", "account_name", "description", "debit", "credit", "reference"]


class CsvLedgerConnector(LedgerConnector):
    name = "csv"

    def __init__(self, path: Path, var_dir: Path, bank_account_no: str = "1000"):
        self.path = Path(path)
        self.postings = Path(var_dir) / "ledger_postings.csv"
        self.bank_account = str(bank_account_no)

    def _read(self, file: Path) -> list[dict[str, Any]]:
        if not file.exists():
            return []
        with file.open(newline="") as f:
            return list(csv.DictReader(f))

    def health_check(self) -> tuple[bool, str]:
        gl = self.path / "gl_entries.csv"
        bank = self.path / "bank_transactions.csv"
        missing = [p.name for p in (gl, bank) if not p.exists()]
        return (not missing, f"missing {missing}" if missing else f"reading {self.path}")

    def gl_entries(self, period: str) -> list[dict[str, Any]]:
        rows = self._read(self.path / "gl_entries.csv") + self._read(self.postings)
        out = []
        for r in rows:
            if in_period(r["date"], period):
                r["debit"] = round(float(r.get("debit") or 0), 2)
                r["credit"] = round(float(r.get("credit") or 0), 2)
                out.append(r)
        return out

    def bank_transactions(self, period: str) -> list[dict[str, Any]]:
        out = []
        for r in self._read(self.path / "bank_transactions.csv"):
            if in_period(r["date"], period):
                r["amount"] = round(float(r["amount"]), 2)
                out.append(r)
        return out

    def post_journal_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        new = not self.postings.exists()
        self.postings.parent.mkdir(parents=True, exist_ok=True)
        with self.postings.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=GL_FIELDS)
            if new:
                w.writeheader()
            for line in entry["lines"]:
                w.writerow({
                    "date": entry["date"],
                    "account": line["account"],
                    "account_name": line.get("account_name", ""),
                    "description": line.get("description") or entry.get("memo", ""),
                    "debit": line.get("debit", 0) or 0,
                    "credit": line.get("credit", 0) or 0,
                    "reference": entry.get("reference", ""),
                })
        return {"posted": True, "system": "csv", "lines": len(entry["lines"]), "reference": entry.get("reference")}
