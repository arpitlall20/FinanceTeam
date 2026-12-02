"""Connectors to outside systems (ledgers/ERPs, bank feeds, MCP servers)."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from .base import LedgerConnector

if TYPE_CHECKING:
    from ..config import Settings

_LEDGERS: dict[str, type] = {}


def register_ledger_type(name: str, cls: type) -> None:
    """Add a new ERP: register_ledger_type("xero", XeroConnector)."""
    _LEDGERS[name] = cls


def build_ledger(settings: "Settings") -> LedgerConnector:
    from ..config import ROOT
    from .business_central import BusinessCentralConnector
    from .csv_ledger import CsvLedgerConnector

    _LEDGERS.setdefault("csv", CsvLedgerConnector)
    _LEDGERS.setdefault("business_central", BusinessCentralConnector)

    cfg = dict(settings.integrations.get("ledger") or {"type": "csv", "path": "data/sample"})
    ltype = cfg.pop("type")
    if ltype not in _LEDGERS:
        raise KeyError(f"Unknown ledger type '{ltype}'. Known: {sorted(_LEDGERS)}")
    if ltype == "csv":
        path = Path(cfg.get("path", "data/sample"))
        return CsvLedgerConnector(path if path.is_absolute() else ROOT / path, settings.var_dir,
                                  cfg.get("bank_account_no", "1000"))
    return _LEDGERS[ltype](**cfg)


__all__ = ["LedgerConnector", "build_ledger", "register_ledger_type"]
