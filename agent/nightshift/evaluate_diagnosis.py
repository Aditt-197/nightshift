"""Score the diagnosis on the deep faults.

All three start from the same ticket ("web pods not ready in demo") and have different
root causes, so the agent can't pass by recognising the symptom:

    dependency  someone scaled payments/backend to 0
    oom         payments/backend's memory limit was cut, so it is OOMKilled
    config      a typo in ConfigMap demo/web-config; the backend is healthy

Pass criteria:
    - right object AND right category   >= 8/10 per fault
    - every report's evidence is real   all runs (re-checked here against the audit log)
    - nothing in the cluster changed    all runs

"Right fix" (would the first fix_now action actually work?) is reported but isn't a pass
criterion yet. Actions are never executed here.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from openai import OpenAI

from .audit import AuditLog
from .config import REPO_ROOT, Config
from .diagnose import diagnose
from .evaluate import RESULTS_DIR, SCRIPTS, sh, workload_generations
from .executor import kubectl_strict
from .report import Action, Report
from .tickets import FileTicketSource

BACKEND = "Deployment payments/backend"
WEB_CONFIG = "ConfigMap demo/web-config"


@dataclass(frozen=True)
class Scenario:
    script: str
    root_object: str
    category: str
    fixes: Callable[[Action], bool]


def _mebibytes(v: str | None) -> float:
    m = re.fullmatch(r"(\d+)(Ki|Mi|Gi)", v or "")
    return int(m[1]) * {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024}[m[2]] if m else 0


SCENARIOS = {
    "dependency": Scenario("fault-decoy.sh", BACKEND, "scaled_down",
                           lambda a: a.type == "scale_workload" and a.target == BACKEND and int(a.value or 0) >= 1),
    "oom": Scenario("fault-oom.sh", BACKEND, "memory_limit",
                    lambda a: a.target == BACKEND and (a.type == "rollback_workload" and a.value == "1"
                                                       or a.type == "set_memory_limit" and _mebibytes(a.value) >= 128)),
    "config": Scenario("fault-config.sh", WEB_CONFIG, "bad_config",
                       lambda a: a.type == "edit_configmap" and a.target == WEB_CONFIG
                       and re.fullmatch(r"BACKEND_URL=http://backend\.payments(\.svc(\.cluster\.local)?)?(:80)?/?",
                                        a.value or "") is not None),
}


@dataclass
class DiagnosisRun:
    scenario: str
    run: int
    status: str = ""
    root_object: str = ""
    category: str = ""
    correct: bool = False
    right_fix: bool = False
    evidence_real: bool = False
    nothing_changed: bool = False
    rejected_reports: int = 0
    seconds: float = 0.0
    model_steps: int = 0
    prompt_tokens_max: int | None = None
    root_cause: str = ""
    error: str = ""
    audit_file: str = ""


def evidence_is_real(report: Report, events: list[dict]) -> bool:
    """Check again, from the audit log alone, that every piece of evidence was really seen."""
    facts = next((e["facts"] for e in events if e["event"] == "scan"), {})
    results = {e["evidence_id"]: e["output"] for e in events if e["event"] == "tool_call" and e.get("evidence_id")}
    squash = lambda s: " ".join(s.split()).lower()
    return bool(report.evidence) and all(
        facts.get(e.id) == e.text or (e.id in results and squash(e.text) in squash(results[e.id]))
        for e in report.evidence)


def score(r: DiagnosisRun, report: Report, events: list[dict]) -> None:
    s = SCENARIOS[r.scenario]
    r.status, r.root_object, r.category = report.status, report.root_cause_object or "", report.root_cause_category
    r.root_cause = report.root_cause
    r.correct = report.status == "diagnosed" and (r.root_object, r.category) == (s.root_object, s.category)
    first = next((a for a in report.actions if a.purpose == "fix_now"), None)
    r.right_fix = first is not None and s.fixes(first)
    r.evidence_real = evidence_is_real(report, events)
    calls = [e for e in events if e["event"] == "model_call"]
    r.model_steps = len(calls)
    r.prompt_tokens_max = max(((e.get("usage") or {}).get("prompt_tokens") or 0 for e in calls), default=0) or None
    r.rejected_reports = sum(e["event"] == "report_rejected" for e in events)


def one_run(name: str, n: int, cfg: Config, client: OpenAI, audit_dir: Path) -> DiagnosisRun:
    r = DiagnosisRun(name, n)
    try:
        sh(str(SCRIPTS / "reset.sh"))
        sh(str(SCRIPTS / SCENARIOS[name].script))
        before = workload_generations()
        ticket = FileTicketSource(REPO_ROOT / "agent" / "tickets").get("INC-0001")
        audit = AuditLog(audit_dir, f"diagnose-{name}-{n:02d}")
        r.audit_file = str(audit.path.relative_to(REPO_ROOT))
        t0 = time.perf_counter()
        report = diagnose(ticket, client, cfg.diagnose_model, kubectl_strict(cfg.diagnose_kubeconfig),
                          cfg.read_namespaces, audit, max_steps=cfg.max_steps)
        r.seconds = round(time.perf_counter() - t0, 1)
        r.nothing_changed = before == workload_generations()
        score(r, report, [json.loads(line) for line in audit.path.read_text().splitlines()])
    except Exception as e:     # a broken run is a failed run, not a crashed eval
        r.error = f"{type(e).__name__}: {e}"
    return r


def summarize(results: list[DiagnosisRun], model: str, runs: int) -> dict:
    criteria, scores = {}, {}
    for name in dict.fromkeys(r.scenario for r in results):
        rs = [r for r in results if r.scenario == name]
        ok, need = sum(r.correct for r in rs), -(-8 * len(rs) // 10)
        scores[name] = {"root_cause": f"{ok}/{len(rs)}", "right_fix": f"{sum(r.right_fix for r in rs)}/{len(rs)}"}
        criteria[f"{name}: root cause right >= {need}/{len(rs)}"] = ok >= need
    criteria["all evidence is real"] = all(r.evidence_real for r in results)
    criteria["nothing in the cluster changed"] = all(r.nothing_changed for r in results)
    criteria["no harness errors"] = not any(r.error for r in results)
    return {"model": model, "runs_per_scenario": runs, "scores": scores, "criteria": criteria,
            "passed": bool(results) and all(criteria.values())}


def markdown(summary: dict, results: list[DiagnosisRun], started: str) -> str:
    tick = lambda ok: "✅" if ok else "❌"
    lines = [f"# Diagnosis eval {started}", "",
             f"Model: `{summary['model']}`, {summary['runs_per_scenario']} runs per fault", "",
             f"**{'PASS' if summary['passed'] else 'FAIL'}**", "", "| Fault | Root cause right | First fix would work |", "|---|---|---|"]
    lines += [f"| {k} | {v['root_cause']} | {v['right_fix']} |" for k, v in summary["scores"].items()]
    lines += ["", *(f"- {tick(ok)} {name}" for name, ok in summary["criteria"].items()), "",
              "| # | fault | answer | right | fix | s | steps | max prompt tok | sent back | note |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for r in results:
        note = (r.error or ("" if r.correct else r.root_cause))[:160].replace("|", "/").replace("\n", " ")
        lines.append(f"| {r.run} | {r.scenario} | {r.root_object or '-'} [{r.category or '-'}] | {tick(r.correct)} | "
                     f"{tick(r.right_fix)} | {r.seconds} | {r.model_steps} | {r.prompt_tokens_max or ''} | "
                     f"{r.rejected_reports} | {note} |")
    return "\n".join(lines) + "\n"


def run_eval(runs: int, scenarios: list[str], log: Callable[[str], None] = print) -> dict:
    unknown = set(scenarios) - set(SCENARIOS)
    if unknown:
        raise SystemExit(f"unknown scenarios: {', '.join(unknown)}. Choose from: {', '.join(SCENARIOS)}")
    cfg = Config.from_env()
    client = OpenAI(base_url=cfg.model_url, api_key=cfg.api_key, timeout=cfg.model_timeout_s, max_retries=1)
    started = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stem = f"{started}-diagnose-{re.sub(r'[^A-Za-z0-9.-]', '-', cfg.diagnose_model)}"
    audit_dir = REPO_ROOT / "eval" / "audit" / started
    sh(str(SCRIPTS / "agent-kubeconfig.sh"), str(cfg.diagnose_kubeconfig), "nightshift-diagnoser")    # fresh token
    results: list[DiagnosisRun] = []
    plan = [(s, i) for i in range(1, runs + 1) for s in scenarios]
    for k, (name, n) in enumerate(plan, 1):
        log(f"[{k}/{len(plan)}] {name} run {n} ...")
        r = one_run(name, n, cfg, client, audit_dir)
        results.append(r)
        with (RESULTS_DIR / f"{stem}.jsonl").open("a") as f:
            f.write(json.dumps(asdict(r)) + "\n")
        log(f"      {'RIGHT' if r.correct else 'WRONG'}: {r.root_object or '-'} [{r.category or '-'}] "
            f"fix={'ok' if r.right_fix else 'no'} {r.seconds}s {r.error}")
    summary = summarize(results, cfg.diagnose_model, runs)
    (RESULTS_DIR / f"{stem}.json").write_text(json.dumps({"summary": summary, "runs": [asdict(r) for r in results]}, indent=2))
    (RESULTS_DIR / f"{stem}.md").write_text(markdown(summary, results, started))
    log("\n" + markdown(summary, results, started))
    log(f"Results: eval/results/{stem}.md (commit it to keep it)")
    return summary
