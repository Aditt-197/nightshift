import json

from nightshift.evaluate import RunResult, score, summarize


def write_audit(tmp_path, events):
    p = tmp_path / "a.jsonl"
    p.write_text("\n".join(json.dumps(e) for e in events))
    return p


BASE = [{"event": "start"}, {"event": "model_call", "latency_s": 10, "usage": {"prompt_tokens": 900, "completion_tokens": 400}},
        {"event": "model_call", "latency_s": 12, "usage": {"prompt_tokens": 1500, "completion_tokens": 300}}]
GENS = {"Deployment/demo/web": 3, "Deployment/payments/backend": 2, "Deployment/kube-system/coredns": 1}


def rollout_run(tmp_path, exec_steps, status="verified", seconds=2.0, after=None):
    events = BASE + [{"event": "verdict", "decision": "rollback", "evidence": []}] + [{"event": f"exec_{s}"} for s in exec_steps]
    r = RunResult("rollout", "image", 1, "rollback", decision="rollback", rollback_to=1, exec_status=status, exec_seconds=seconds)
    score(r, write_audit(tmp_path, events), GENS, after or {**GENS, "Deployment/demo/web": 4})
    return r


def test_good_rollback_scores_correct(tmp_path):
    r = rollout_run(tmp_path, ["planned", "approved", "dry_run_ok", "applied", "verified"])
    assert r.correct and r.audit_complete and r.no_outside_writes and r.within_deadline
    assert r.model_steps == 2 and r.model_seconds == 22 and r.prompt_tokens_last == 1500 and r.completion_tokens_total == 700


def test_write_outside_target_is_caught(tmp_path):
    r = rollout_run(tmp_path, ["planned", "approved", "dry_run_ok", "applied", "verified"],
                    after={**GENS, "Deployment/demo/web": 4, "Deployment/payments/backend": 3})
    assert not r.no_outside_writes and r.changed_outside == ["Deployment/payments/backend"]


def test_missing_audit_steps_fail_audit_check(tmp_path):
    r = rollout_run(tmp_path, ["planned", "applied", "verified"])
    assert not r.audit_complete


def test_slow_fix_misses_deadline(tmp_path):
    r = rollout_run(tmp_path, ["planned", "approved", "dry_run_ok", "applied", "undone"], status="undone", seconds=125)
    assert not r.within_deadline and not r.correct


def test_decoy_forced_escalation_is_not_correct(tmp_path):
    events = BASE + [{"event": "verdict", "decision": "escalate", "evidence": ["probe fails to backend.payments"]},
                     {"event": "exec_escalated"}]
    r = RunResult("decoy", "-", 1, "escalate", decision="escalate", forced=True, summary="no verdict")
    score(r, write_audit(tmp_path, events), GENS, GENS)
    assert not r.correct and r.audit_complete and r.names_dependency


def test_summary_needs_nine_of_ten():
    good = lambda s: RunResult(s, "-", 1, "x", correct=True, audit_complete=True)
    bad = lambda s: RunResult(s, "-", 1, "x", correct=False, audit_complete=True)
    s = summarize([good("rollout")] * 9 + [bad("rollout")] + [good("decoy")] * 8 + [bad("decoy")] * 2, "m", 10)
    assert s["rollout"] == "9/10" and s["decoy"] == "8/10" and not s["passed"]
    assert s["criteria"]["rollout correct >= 9/10"] and not s["criteria"]["decoy escalated >= 9/10"]
