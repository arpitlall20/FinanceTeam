"""Append-only, hash-chained audit log.

Every prompt, tool call, approval and output is written here. Each record carries the
hash of the previous record, so any edit or deletion breaks the chain and is detected by
`financeteam audit verify`. For production, also ship this log to write-once storage
(e.g. S3 Object Lock / Azure immutable blob) — see docs/IT_OPERATIONS.md.
"""

from __future__ import annotations

import hashlib
import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

GENESIS = "0" * 64
_LOCK = threading.Lock()   # the web app runs agents in background threads


def _hash(prev: str, body: dict[str, Any]) -> str:
    payload = prev + json.dumps(body, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode()).hexdigest()


class AuditLog:
    def __init__(self, var_dir: Path):
        self.path = Path(var_dir) / "audit" / "audit.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def _last_hash(self) -> str:
        if not self.path.exists() or self.path.stat().st_size == 0:
            return GENESIS
        with self.path.open("rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - 65536))
            last = f.read().decode().strip().splitlines()[-1]
        return json.loads(last)["hash"]

    def record(self, event: str, actor: str, data: dict[str, Any] | None = None,
               run_id: str | None = None) -> dict[str, Any]:
        with _LOCK:
            prev = self._last_hash()
            body = {
                "ts": datetime.now(timezone.utc).isoformat(),
                "event": event,
                "actor": actor,
                "run_id": run_id,
                "data": data or {},
                "prev_hash": prev,
            }
            rec = {**body, "hash": _hash(prev, body)}
            with self.path.open("a") as f:
                f.write(json.dumps(rec, default=str) + "\n")
            return rec

    def records(self) -> Iterator[dict[str, Any]]:
        if not self.path.exists():
            return
        with self.path.open() as f:
            for line in f:
                if line.strip():
                    yield json.loads(line)

    def verify(self) -> tuple[bool, str]:
        prev = GENESIS
        n = 0
        for n, rec in enumerate(self.records(), start=1):
            body = {k: v for k, v in rec.items() if k != "hash"}
            if rec.get("prev_hash") != prev:
                return False, f"Chain broken at record {n}: prev_hash mismatch"
            if _hash(prev, body) != rec.get("hash"):
                return False, f"Record {n} was modified (hash mismatch)"
            prev = rec["hash"]
        return True, f"{n} records, chain intact"

    def tail(self, n: int = 20) -> list[dict[str, Any]]:
        return list(self.records())[-n:]
