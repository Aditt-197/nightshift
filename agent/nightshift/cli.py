"""Command line entry point.

    nightshift investigate INC-0001          # ticket id from agent/tickets/
    nightshift investigate path/to/ticket.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from openai import OpenAI

from .agent import investigate
from .audit import AuditLog
from .config import REPO_ROOT, Config
from .tickets import FileTicketSource
from .tools import Toolbox, kubectl_runner


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="nightshift")
    sub = p.add_subparsers(dest="cmd", required=True)
    inv = sub.add_parser("investigate", help="investigate a ticket and print a verdict")
    inv.add_argument("ticket", help="ticket id (from agent/tickets/) or path to a ticket JSON file")
    inv.add_argument("--json", action="store_true", help="print the verdict as JSON only")
    args = p.parse_args(argv)

    cfg = Config.from_env()
    ticket = FileTicketSource(REPO_ROOT / "agent" / "tickets").get(args.ticket)
    client = OpenAI(base_url=cfg.model_url, api_key=cfg.api_key)
    toolbox = Toolbox(kubectl_runner(cfg.kubeconfig), cfg.namespace)
    audit = AuditLog(cfg.audit_dir, ticket.id)

    if not args.json:
        print(f"Investigating {ticket.id} with {cfg.model} at {cfg.model_url} ...", file=sys.stderr)
    verdict = investigate(ticket, client, cfg.model, toolbox, audit, max_steps=cfg.max_steps)

    if args.json:
        print(verdict.model_dump_json(indent=2))
    else:
        print(f"\nVERDICT: {verdict.decision.upper()}"
              + (f" {verdict.deployment} to revision {verdict.rollback_to_revision}" if verdict.decision == "rollback" else "")
              + f"  (confidence: {verdict.confidence})")
        print(f"\n{verdict.summary}\n")
        for e in verdict.evidence:
            print(f"  - {e}")
        print(f"\nAudit log: {audit.path.relative_to(REPO_ROOT) if audit.path.is_relative_to(REPO_ROOT) else audit.path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
