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
    tr = sub.add_parser("trace", help="print a readable step-by-step view of an audit log")
    tr.add_argument("file", nargs="?", help="audit log path (default: the newest one)")
    args = p.parse_args(argv)

    cfg = Config.from_env()
    if args.cmd == "trace":
        return trace(Path(args.file) if args.file else None, cfg.audit_dir)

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


def _short(text: str | None, n: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= n else text[:n] + "..."


def trace(path: Path | None, audit_dir: Path) -> int:
    """Readable view of what the model saw, thought and did at each step."""
    if path is None:
        logs = sorted(audit_dir.glob("*.jsonl"))
        if not logs:
            print(f"no audit logs in {audit_dir}", file=sys.stderr)
            return 1
        path = logs[-1]
    print(f"== {path}")
    for line in path.read_text().splitlines():
        r = json.loads(line)
        ev = r["event"]
        if ev == "start":
            print(f"ticket {r['ticket']['id']}: {r['ticket']['title']}  (model {r['model']})")
        elif ev == "model_call":
            u = r.get("usage") or {}
            print(f"\n[step {r['step']}] model {r['latency_s']}s, prompt {u.get('prompt_tokens', '?')} tok, "
                  f"output {u.get('completion_tokens', '?')} tok")
            if r.get("content"):
                print(f"  says: {_short(r['content'], 400)}")
            for name, a in r.get("tool_calls") or []:
                print(f"  calls: {name} {a}")
        elif ev == "tool_call":
            out = (r.get("output") or "").strip().splitlines()
            print(f"  -> {r['tool']}: {len(out)} lines, first: {_short(out[0] if out else '', 150)}")
        elif ev == "recovered_tool_call":
            print(f"  -> RECOVERED {r['tool']} from the model's text (it didn't use a structured tool call)")
        elif ev == "duplicate_call":
            print(f"  -> DUPLICATE {r['tool']} {r['args']} (not re-run)")
        elif ev == "verdict_rejected":
            print(f"  -> verdict rejected: {r['error']}")
        elif ev == "verdict":
            print(f"\nVERDICT {r['decision'].upper()} rev={r.get('rollback_to_revision')} "
                  f"confidence={r['confidence']} forced={r.get('forced')}\n  {r['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
