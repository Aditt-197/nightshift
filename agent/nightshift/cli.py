"""Command line entry point.

    nightshift investigate INC-0001          # ticket id from agent/tickets/
    nightshift investigate path/to/ticket.json
    nightshift run INC-0001                  # investigate, propose, ask you, execute with guardrails
    nightshift scan INC-0001                 # the facts, gathered by code: no model involved
    nightshift diagnose INC-0001             # find the root cause and list action items (read-only)
    nightshift trace [audit.jsonl]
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
from .diagnose import diagnose, scan
from .executor import Executor, Plan, kubectl_strict
from .report import render
from .tickets import FileTicketSource
from .tools import Toolbox, kubectl_runner


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="nightshift")
    sub = p.add_subparsers(dest="cmd", required=True)
    inv = sub.add_parser("investigate", help="investigate a ticket and print a verdict")
    inv.add_argument("ticket", help="ticket id (from agent/tickets/) or path to a ticket JSON file")
    inv.add_argument("--json", action="store_true", help="print the verdict as JSON only")
    run = sub.add_parser("run", help="investigate, then execute the proposed fix with guardrails")
    run.add_argument("ticket")
    run.add_argument("--yes", action="store_true",
                     help="auto-approve (for the eval harness); recorded in the audit log as such")
    ev = sub.add_parser("eval", help="run the POC eval: each scenario N times, scored against the criteria")
    ev.add_argument("--runs", type=int, default=10)
    ev.add_argument("--scenarios", default="rollout,decoy")
    sc = sub.add_parser("scan", help="list what the code finds in the cluster, without a model")
    sc.add_argument("ticket", nargs="?", default="INC-0001")
    dg = sub.add_parser("diagnose", help="find the root cause and list action items; changes nothing")
    dg.add_argument("ticket")
    dg.add_argument("--json", action="store_true", help="print the report as JSON only")
    ed = sub.add_parser("eval-diagnose", help="score the diagnosis on each deep fault, N times")
    ed.add_argument("--runs", type=int, default=10)
    ed.add_argument("--scenarios", default="seen", help="seen, unseen, or names separated by commas")
    tr = sub.add_parser("trace", help="print a readable step-by-step view of an audit log")
    tr.add_argument("file", nargs="?", help="audit log path (default: the newest one)")
    args = p.parse_args(argv)

    cfg = Config.from_env()
    if args.cmd == "trace":
        return trace(Path(args.file) if args.file else None, cfg.audit_dir)
    if args.cmd == "eval":
        from .evaluate import run_eval
        summary = run_eval(args.runs, [s.strip() for s in args.scenarios.split(",")])
        return 0 if summary["passed"] else 1
    if args.cmd == "eval-diagnose":
        from .evaluate_diagnosis import run_eval as run_diagnosis_eval
        summary = run_diagnosis_eval(args.runs, [s.strip() for s in args.scenarios.split(",")])
        return 0 if summary["passed"] else 1
    if args.cmd in ("scan", "diagnose"):
        return diagnose_command(args, cfg)

    ticket = FileTicketSource(REPO_ROOT / "agent" / "tickets").get(args.ticket)
    client = OpenAI(base_url=cfg.model_url, api_key=cfg.api_key, timeout=cfg.model_timeout_s, max_retries=1)
    toolbox = Toolbox(kubectl_runner(cfg.kubeconfig), cfg.namespace)
    audit = AuditLog(cfg.audit_dir, ticket.id)

    if not getattr(args, "json", False):
        print(f"Investigating {ticket.id} with {cfg.model} at {cfg.model_url} ...", file=sys.stderr)
    verdict = investigate(ticket, client, cfg.model, toolbox, audit, max_steps=cfg.max_steps)

    if getattr(args, "json", False):
        print(verdict.model_dump_json(indent=2))
    else:
        print(f"\nVERDICT: {verdict.decision.upper()}"
              + (f" {verdict.deployment} to revision {verdict.rollback_to_revision}" if verdict.decision == "rollback" else "")
              + f"  (confidence: {verdict.confidence})")
        print(f"\n{verdict.summary}\n")
        for e in verdict.evidence:
            print(f"  - {e}")
    if args.cmd == "run":
        executor = Executor(kubectl_strict(cfg.kubeconfig), cfg.namespace, audit)
        approver = "auto-approve flag (--yes)" if args.yes else "human at terminal"
        outcome = executor.execute(verdict, (lambda plan: True) if args.yes else ask_approval, approver)
        print(f"\nEXECUTION: {outcome.status.upper()}: {outcome.detail}"
              + (f" ({outcome.seconds}s)" if outcome.seconds else ""))
    if not getattr(args, "json", False):
        print(f"\nAudit log: {audit.path.relative_to(REPO_ROOT) if audit.path.is_relative_to(REPO_ROOT) else audit.path}")
    return 0


def diagnose_command(args: argparse.Namespace, cfg: Config) -> int:
    if not cfg.diagnose_kubeconfig.is_file():
        print(f"no kubeconfig at {cfg.diagnose_kubeconfig}; run `make agent-kubeconfig`", file=sys.stderr)
        return 1
    ticket = FileTicketSource(REPO_ROOT / "agent" / "tickets").get(args.ticket)
    kubectl = kubectl_strict(cfg.diagnose_kubeconfig)
    if args.cmd == "scan":
        snap, facts, _ = scan(kubectl, cfg.read_namespaces, ticket)
        if not snap.objects:        # don't let "found nothing wrong" and "couldn't look" read the same
            print("Couldn't read anything from the cluster. Is it running? If the login expired, run "
                  "`make agent-kubeconfig`.", file=sys.stderr)
            return 1
        print(facts.render())
        return 0

    client = OpenAI(base_url=cfg.model_url, api_key=cfg.api_key, timeout=cfg.model_timeout_s, max_retries=0)     # diagnose() retries
    audit = AuditLog(cfg.audit_dir, f"{ticket.id}-diagnose")
    say = (lambda s: None) if args.json else (lambda s: print(s, file=sys.stderr, flush=True))
    say(f"Diagnosing {ticket.id} with {cfg.diagnose_model} at {cfg.model_url} ...")
    report = diagnose(ticket, client, cfg.diagnose_model, kubectl, cfg.read_namespaces, audit,
                      max_steps=cfg.max_steps, say=say)
    cfg.report_dir.mkdir(parents=True, exist_ok=True)
    saved = cfg.report_dir / f"{audit.path.stem}.json"      # the console (phase 3) will read these
    saved.write_text(report.model_dump_json(indent=2))
    print(report.model_dump_json(indent=2) if args.json else render(report))
    if "NotFoundError" in report.root_cause:
        say(f"\nThe model server doesn't have {cfg.diagnose_model}. Run `make model`.")
    say(f"\nReport: {saved}\nAudit log: {audit.path}")
    return 0


def ask_approval(plan: Plan) -> bool:
    print("\n=== PROPOSED CHANGE ===")
    print(f"  rollback deployment {plan.namespace}/{plan.deployment}: "
          f"revision {plan.from_revision} -> {plan.to_revision}")
    print(f"  image: {', '.join(plan.from_images)} -> {', '.join(plan.to_images)}")
    print(f"  patch touches: {', '.join(op['path'] for op in plan.patch)}")
    print("  then: server dry run, apply, health check (120s), automatic undo if unhealthy")
    try:
        return input("Approve? [y/N] ").strip().lower() in ("y", "yes")
    except EOFError:
        return False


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
        elif ev == "model_error":
            print(f"  -> MODEL ERROR: {r['error']}")
        elif ev == "recovered_tool_call":
            print(f"  -> RECOVERED {r['tool']} from the model's text (it didn't use a structured tool call)")
        elif ev == "duplicate_call":
            print(f"  -> DUPLICATE {r['tool']} {r['args']} (not re-run)")
        elif ev == "verdict_rejected":
            print(f"  -> verdict rejected: {r['error']}")
        elif ev == "scan":
            print(f"  -> SCAN: {len(r['facts'])} facts in {r['duration_s']}s")
        elif ev == "hypotheses":
            for h in r["hypotheses"]:
                print(f"  -> IDEA: {h.get('cause')}\n     confirms: {h.get('would_confirm')}\n     rules out: {h.get('would_rule_out')}")
        elif ev == "report_rejected":
            print(f"  -> report sent back: {'; '.join(r['problems'])}")
        elif ev == "report_salvaged":
            print(f"  -> out of steps; kept the supported parts, dropped: {'; '.join(r['dropped'])}")
        elif ev == "report":
            print(f"\nREPORT {r['status'].upper()} {r.get('root_cause_object')} [{r['root_cause_category']}] "
                  f"confidence={r['confidence']}\n  {r['root_cause']}")
        elif ev.startswith("exec_"):
            extra = {k: v for k, v in r.items() if k not in ("ts", "event")}
            print(f"  EXEC {ev[5:]}: {_short(json.dumps(extra), 200) if extra else ''}")
        elif ev == "verdict":
            print(f"\nVERDICT {r['decision'].upper()} rev={r.get('rollback_to_revision')} "
                  f"confidence={r['confidence']} forced={r.get('forced')}\n  {r['summary']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
