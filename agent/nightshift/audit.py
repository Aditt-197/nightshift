"""Audit log: one JSON line per thing that happened, one file per investigation.

Two jobs: traceability (what did the agent see and why did it decide that?),
and data for later (model latency and token counts per call are exactly what
you'll measure when the model moves to your own GPU).
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone
from pathlib import Path


class AuditLog:
    def __init__(self, directory: Path, ticket_id: str):
        directory.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.path = directory / f"{stamp}-{ticket_id}.jsonl"

    def write(self, event: str, **fields) -> None:
        record = {"ts": time.time(), "event": event, **fields}
        with self.path.open("a") as f:
            f.write(json.dumps(record, default=str) + "\n")
