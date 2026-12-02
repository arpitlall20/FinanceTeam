"""Microsoft Dynamics 365 Business Central connector (REST API v2.0, OAuth2 client credentials).

Setup (done once by the CTO / IT Lead):
  1. Register an app in Microsoft Entra ID; add API permission
     "Dynamics 365 Business Central > API.ReadWrite.All" (application) and grant consent.
  2. In Business Central, open "Microsoft Entra Applications", add the client ID and give it
     the least-privilege permission sets the agents need (read GL; write journals only if used).
  3. Put the IDs in .env (see .env.example) and set ledger.type: business_central in
     config/integrations.yaml.

Safety: approved journal entries are created as *journal lines* in a nominated general journal
batch. They are NOT posted automatically — a person posts the batch inside Business Central,
which gives you a second human checkpoint inside the ERP itself.

Field names follow the standard v2.0 API; verify against your BC version and extensions.
"""

from __future__ import annotations

import csv
import os
import time
from calendar import monthrange
from pathlib import Path
from typing import Any

import requests

from .base import LedgerConnector, in_period

TOKEN_URL = "https://login.microsoftonline.com/{tenant}/oauth2/v2.0/token"
API_BASE = "https://api.businesscentral.dynamics.com/v2.0/{tenant}/{env}/api/v2.0/companies({company})"
SCOPE = "https://api.businesscentral.dynamics.com/.default"


class BusinessCentralConnector(LedgerConnector):
    name = "business_central"

    def __init__(self, tenant_id_env="BC_TENANT_ID", client_id_env="BC_CLIENT_ID",
                 client_secret_env="BC_CLIENT_SECRET", environment_env="BC_ENVIRONMENT",
                 company_id_env="BC_COMPANY_ID", bank_account_no: str = "2910",
                 journal_id: str | None = None, bank_statement_csv: str | None = None, **_: Any):
        self.tenant = os.environ.get(tenant_id_env, "")
        self.client_id = os.environ.get(client_id_env, "")
        self.secret = os.environ.get(client_secret_env, "")
        self.env = os.environ.get(environment_env, "production")
        self.company = os.environ.get(company_id_env, "")
        self.bank_account = str(bank_account_no)
        self.journal_id = journal_id
        # Bank statements usually come from the bank feed, not the GL. Point this at an export,
        # or replace bank_transactions() with your bank-feed / MCP source.
        self.bank_statement_csv = Path(bank_statement_csv) if bank_statement_csv else None
        self._token: tuple[str, float] | None = None

    # ---- auth ----------------------------------------------------------------
    def _access_token(self) -> str:
        if self._token and self._token[1] > time.time() + 60:
            return self._token[0]
        r = requests.post(TOKEN_URL.format(tenant=self.tenant), data={
            "grant_type": "client_credentials", "client_id": self.client_id,
            "client_secret": self.secret, "scope": SCOPE,
        }, timeout=30)
        r.raise_for_status()
        body = r.json()
        self._token = (body["access_token"], time.time() + int(body.get("expires_in", 3600)))
        return self._token[0]

    def _url(self, path: str) -> str:
        return API_BASE.format(tenant=self.tenant, env=self.env, company=self.company) + path

    def _get_all(self, path: str, params: dict[str, str]) -> list[dict[str, Any]]:
        headers = {"Authorization": f"Bearer {self._access_token()}"}
        url, out = self._url(path), []
        while url:
            r = requests.get(url, headers=headers, params=params, timeout=60)
            r.raise_for_status()
            body = r.json()
            out.extend(body.get("value", []))
            url, params = body.get("@odata.nextLink"), {}
        return out

    def health_check(self) -> tuple[bool, str]:
        missing = [n for n, v in [("tenant", self.tenant), ("client_id", self.client_id),
                                  ("secret", self.secret), ("company", self.company)] if not v]
        if missing:
            return False, f"Business Central not configured: missing {missing}"
        try:
            self._access_token()
            return True, f"authenticated to BC environment '{self.env}'"
        except Exception as exc:  # noqa: BLE001
            return False, f"BC auth failed: {exc}"

    # ---- reads ---------------------------------------------------------------
    def gl_entries(self, period: str) -> list[dict[str, Any]]:
        y, m = map(int, period.split("-"))
        start, end = f"{period}-01", f"{period}-{monthrange(y, m)[1]:02d}"
        rows = self._get_all("/generalLedgerEntries", {
            "$filter": f"postingDate ge {start} and postingDate le {end}",
        })
        return [{
            "date": r.get("postingDate"),
            "account": str(r.get("accountNumber")),
            "account_name": r.get("accountName", ""),
            "description": r.get("description", ""),
            "debit": float(r.get("debitAmount") or 0),
            "credit": float(r.get("creditAmount") or 0),
            "reference": r.get("documentNumber", ""),
        } for r in rows]

    def bank_transactions(self, period: str) -> list[dict[str, Any]]:
        if not self.bank_statement_csv or not self.bank_statement_csv.exists():
            raise RuntimeError("No bank statement source configured (bank_statement_csv or an MCP bank feed)")
        with self.bank_statement_csv.open(newline="") as f:
            return [{**r, "amount": float(r["amount"])} for r in csv.DictReader(f) if in_period(r["date"], period)]

    # ---- writes (only ever called after human approval) ---------------------
    def post_journal_entry(self, entry: dict[str, Any]) -> dict[str, Any]:
        if not self.journal_id:
            raise RuntimeError("Set ledger.journal_id in config/integrations.yaml to a general journal batch id")
        headers = {"Authorization": f"Bearer {self._access_token()}", "Content-Type": "application/json"}
        created = []
        for line in entry["lines"]:
            amount = float(line.get("debit") or 0) - float(line.get("credit") or 0)
            r = requests.post(self._url(f"/journals({self.journal_id})/journalLines"), headers=headers, json={
                "accountType": "G/L Account",
                "accountNumber": str(line["account"]),
                "postingDate": entry["date"],
                "documentNumber": entry.get("reference", "")[:20],
                "amount": amount,
                "description": (line.get("description") or entry.get("memo", ""))[:100],
            }, timeout=60)
            r.raise_for_status()
            created.append(r.json().get("id"))
        return {"posted": False, "staged_in_bc_journal": self.journal_id, "journal_line_ids": created,
                "note": "Lines staged. Post the journal batch in Business Central to finalise."}
