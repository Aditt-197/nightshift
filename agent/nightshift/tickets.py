"""Tickets: what the agent is asked to look at.

For the POC they're JSON files. TicketSource is the seam where ServiceNow plugs in
later: anything with a .get(ticket_id) method works.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel


class Ticket(BaseModel):
    id: str
    title: str
    description: str
    namespace: str = "demo"
    service: str | None = None   # e.g. "web", if the reporter named one


class TicketSource(Protocol):
    def get(self, ticket_id: str) -> Ticket: ...


class FileTicketSource:
    """Reads tickets from a directory of <id>.json files, or a direct path."""

    def __init__(self, directory: Path):
        self.directory = directory

    def get(self, ticket_id: str) -> Ticket:
        path = Path(ticket_id)
        if not path.is_file():
            path = self.directory / f"{ticket_id}.json"
        return Ticket.model_validate(json.loads(path.read_text()))
