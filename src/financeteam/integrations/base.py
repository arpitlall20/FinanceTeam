"""Ledger connector interface.

Finance tools only talk to `LedgerConnector`, so swapping CSV for Dynamics 365, Xero, NetSuite,
SAP, MYOB, QuickBooks, ... means writing one class — agents and workflows stay the same.

Normalised records:
    GL entry:  {date, account, account_name, description, debit, credit, reference}
    Bank txn:  {date, description, amount, reference}      (amount: +inflow / -outflow)
    Journal:   {date, memo, reference, evidence, lines: [{account, debit, credit, description?}]}
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class LedgerConnector(ABC):
    name: str = "base"
    bank_account: str = "1000"     # GL account that represents the bank

    @abstractmethod
    def gl_entries(self, period: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def bank_transactions(self, period: str) -> list[dict[str, Any]]: ...

    @abstractmethod
    def post_journal_entry(self, entry: dict[str, Any]) -> dict[str, Any]: ...

    def health_check(self) -> tuple[bool, str]:
        return True, "ok"


def in_period(date: str, period: str) -> bool:
    return str(date)[:7] == period
