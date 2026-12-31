import copy
import json

import pytest
from conftest import CUT_OFF, FakeCall as C, FakeClient
from test_facts import WEB, fake_kubectl

from nightshift.audit import AuditLog
from nightshift.diagnose import diagnose, scan
from nightshift.evaluate_diagnosis import DiagnosisRun, evidence_is_real, score
from nightshift.inspect_tools import InspectTools
from nightshift.report import build_action, render
from nightshift.tickets import Ticket

TICKET = Ticket(id="INC-T", title="web pods not ready", description="alert", namespace="demo", service="web")
NS = ["demo", "payments"]
IDEAS = [C("propose_hypotheses", {"hypotheses": [{"cause": "backend down", "would_confirm": "a", "would_rule_out": "b"}]})]
LOOK = [C("inspect_workload", {"namespace": "payments", "workload": "backend"})]


def fact_id(name, needle):
    _, facts, _ = scan(fake_kubectl(name), NS, TICKET)
    return next(f.id for f in facts.all() if needle in f.text)


def form(**changes):
    base = {"root_cause_object": "Deployment payments/backend", "root_cause_category": "scaled_down",
            "root_cause": "Someone scaled payments/backend to 0.", "causal_chain": ["scaled to 0", "web unready"],
            "evidence": [{"id": fact_id("dependency", "was scaled from 1 to 0")}],
            "ruled_out": ["Bad rollout: web has one revision"], "confidence": "high",
            "actions": [{"purpose": "fix_now", "type": "scale_workload", "target": "Deployment payments/backend",
                         "value": "1", "title": "Scale it back", "why": "web needs it"}]}
    return {**copy.deepcopy(base), **changes}


def run(script, tmp_path, name="dependency", **kw):
    client, audit = FakeClient(script), AuditLog(tmp_path, "T")
    report = diagnose(TICKET, client, "fake", fake_kubectl(name), NS, audit, **kw)
    return report, [json.loads(line) for line in audit.path.read_text().splitlines()], client


def names(events):
    return [e["event"] for e in events]


def test_full_diagnosis(tmp_path):
    report, events, client = run([IDEAS, LOOK, [C("submit_report", form())]], tmp_path)
    assert report.status == "diagnosed" and report.root_cause_object == "Deployment payments/backend"
    action = report.actions[0]
    assert action.command == "kubectl -n payments scale deployment/backend --replicas=1"
    assert action.check.startswith("kubectl -n demo rollout status deployment/web") and "level 2" in action.who
    assert "was scaled from 1 to 0" in report.evidence[0].text       # our text, not the model's
    assert names(events) == ["start", "scan", "model_call", "hypotheses", "model_call", "tool_call", "model_call", "report"]
    assert [t["function"]["name"] for t in client.requests[0]["tools"]] == ["propose_hypotheses"]
    assert "ROOT CAUSE" in render(report)
    r = DiagnosisRun("dependency", 1)
    score(r, report, events)
    assert r.correct and r.right_fix and r.evidence_real


def test_must_check_something_before_reporting(tmp_path):
    report, events, _ = run([IDEAS, [C("submit_report", form())], LOOK, [C("submit_report", form())]], tmp_path)
    assert report.status == "diagnosed" and names(events).count("report_rejected") == 1


@pytest.mark.parametrize("evidence", [
    [{"id": "F99"}], [{"id": "E1", "quote": "the backend was hacked"}], [{"id": "E1"}], []])
def test_made_up_evidence_is_sent_back(tmp_path, evidence):
    report, events, _ = run([IDEAS, LOOK, [C("submit_report", form(evidence=evidence))], [C("submit_report", form())]], tmp_path)
    assert "report_rejected" in names(events) and report.status == "diagnosed" and evidence_is_real(report, events)


def test_exact_quote_from_a_tool_result_is_accepted(tmp_path):
    good = form(evidence=[{"id": "E1", "quote": "Deployment payments/backend: replicas wanted 0"}])
    report, events, _ = run([IDEAS, LOOK, [C("submit_report", good)]], tmp_path)
    assert report.evidence[0].id == "E1" and evidence_is_real(report, events)


def test_unknown_object_never_becomes_a_diagnosis(tmp_path):
    bad = [C("submit_report", form(root_cause_object="Deployment payments/database"))]
    report, events, _ = run([IDEAS, LOOK, bad, bad, bad], tmp_path)
    assert report.status == "inconclusive" and report.evidence      # still hands over what the scan found


def test_out_of_steps_keeps_only_what_is_supported(tmp_path):
    messy = [C("submit_report", form(evidence=[{"id": form()["evidence"][0]["id"]}, {"id": "F99"}]))]
    report, events, _ = run([IDEAS, LOOK, messy, messy, messy], tmp_path)
    assert report.status == "diagnosed" and report.confidence == "low" and "F99" not in [e.id for e in report.evidence]
    assert "report_salvaged" in names(events)


def test_last_two_steps_offer_only_the_report(tmp_path):
    _, _, client = run([IDEAS, LOOK, "hm", [C("submit_report", form())]], tmp_path, max_steps=4)
    assert [[t["function"]["name"] for t in r["tools"]] for r in client.requests[2:]] == [["submit_report"]] * 2


def _timeout():
    from types import SimpleNamespace

    from openai import APITimeoutError
    return APITimeoutError(request=SimpleNamespace(headers={}))


@pytest.mark.parametrize("stuck", [lambda: CUT_OFF, _timeout])
def test_a_stuck_model_gets_one_different_try(tmp_path, stuck):
    report, events, client = run([IDEAS, stuck(), LOOK, [C("submit_report", form())]], tmp_path)
    assert report.status == "diagnosed" and names(events).count("model_error") == 1
    assert [r["temperature"] for r in client.requests] == [0, 0, 0.6, 0]
    report, _, _ = run([IDEAS, stuck(), stuck()], tmp_path)
    assert report.status == "inconclusive" and report.root_cause.startswith("No diagnosis:")


def test_unreadable_cluster_is_inconclusive(tmp_path):
    from nightshift.executor import KubectlError

    def broken(args):
        raise KubectlError("connection refused")
    report = diagnose(TICKET, FakeClient([]), "fake", broken, NS, AuditLog(tmp_path, "T"))
    assert report.status == "inconclusive" and "could be read" in report.root_cause


def test_ruled_out_causes_show_whether_anything_backs_them(tmp_path):
    items = [{"cause": "Bad rollout", "why_not": "one revision", "evidence_id": "C1"},
             {"cause": "DNS", "why_not": "seems fine", "evidence_id": "F99"}, "Network"]
    report, _, _ = run([IDEAS, LOOK, [C("submit_report", form(ruled_out=items))]], tmp_path)
    assert report.ruled_out == ["Bad rollout: one revision [C1]",
                                "DNS: seems fine (model's opinion, no evidence cited)",
                                "Network (model's opinion, no evidence cited)"]


def test_blind_case_rewards_admitting_it_and_not_giving_up():
    from nightshift.facts import Facts
    from nightshift.report import Report
    honest = Report(ticket="T", status="diagnosed", root_cause="Cause is in payments", root_cause_object="payments",
                    root_cause_category="dependency_outside_view")
    guess = honest.model_copy(update={"root_cause_category": "bad_config"})
    gave_up = Report.inconclusive("T", "no steps left", Facts([], [], [], []), "m")
    results = []
    for report in (honest, guess, gave_up):
        r = DiagnosisRun("blind", 1)
        score(r, report, [])
        results.append(r.correct)
    assert results == [True, False, False]


# --- actions: the model picks, the code writes the command ---

def action(name, **raw):
    snap, _, symptom = scan(fake_kubectl(name), NS, TICKET)
    return build_action({"purpose": "fix_now", "title": "t", "why": "w", **raw}, snap, symptom)


def test_rollback_and_config_commands():
    assert action("oom", type="rollback_workload", target="Deployment payments/backend", value="1").command == \
        "kubectl -n payments rollout undo deployment/backend --to-revision=1"
    cmd = action("config", type="edit_configmap", target="ConfigMap demo/web-config",
                 value="BACKEND_URL=http://backend.payments.svc.cluster.local/").command
    assert "patch configmap web-config" in cmd and cmd.endswith("kubectl -n demo rollout restart deployment/web")


@pytest.mark.parametrize("raw", [
    dict(type="rollback_workload", target="Deployment payments/backend", value="7"),       # no such revision
    dict(type="rollback_workload", target="Deployment demo/web", value="1"),               # already current
    dict(type="scale_workload", target="Deployment payments/backend", value="1; rm -rf /"),
    dict(type="scale_workload", target="Deployment payments/backend", value="1"),          # already 1
    dict(type="scale_workload", target="Service payments/backend", value="1"),
    dict(type="set_memory_limit", target="Deployment payments/backend", value="lots"),
    dict(type="set_memory_limit", target="Deployment payments/backend", value="32Mi"),      # already 32Mi
    dict(type="edit_configmap", target="ConfigMap demo/web-config", value="NEW_KEY=x"),
    dict(type="edit_configmap", target="ConfigMap payments/backend-config", value="CACHE_MB=256\nlabel=x"),
    dict(type="edit_configmap", target="ConfigMap payments/backend-config", value="CACHE_MB=8; MEMORY=2Gi"),
    dict(type="delete_namespace", target="Deployment demo/web")])
def test_bad_actions_are_refused(raw):
    with pytest.raises(ValueError):
        action("oom", **raw)


def test_command_values_are_shell_safe():
    import shlex
    cmd = action("config", type="edit_configmap", target="ConfigMap demo/web-config", value="BACKEND_URL=x'; rm -rf / #").command
    assert json.loads(shlex.split(cmd.splitlines()[0])[-1]) == {"data": {"BACKEND_URL": "x'; rm -rf / #"}}


def test_advice_filed_as_a_configmap_edit_becomes_written_advice():
    a = action("oom", type="edit_configmap", target="Service payments/backend", value="selector: app=backend")
    assert (a.type, a.command, a.value) == ("other", None, "selector: app=backend")
    with pytest.raises(ValueError):         # a made-up object is still refused
        action("oom", type="edit_configmap", target="Service payments/nope", value="a=b")


def test_model_written_commands_are_ignored():
    a = action("oom", type="other", target="anything", command="kubectl delete ns demo")
    assert a.command is None


# --- the read tools ---

def tools(name="oom", seen=None):
    kubectl = fake_kubectl(name)

    def spy(args):
        if seen is not None:
            seen.append(args)
        return kubectl(args)
    snap, _, _ = scan(kubectl, NS, TICKET)
    return InspectTools(spy, snap)


def test_tools_only_read_allowed_namespaces():
    seen = []
    t = tools(seen=seen)
    for args in ({"namespace": "kube-system", "workload": "coredns"}, {"namespace": "--all-namespaces", "workload": "x"},
                 {"namespace": "demo", "workload": "web; rm -rf /"}, {"namespace": "demo"}):
        eid, out = t.call("get_logs", args)
        assert eid is None and out.startswith("ERROR")
    assert seen == []


def test_logs_pick_the_unready_pod_and_results_get_ids():
    seen = []
    t = tools(seen=seen)
    eid, out = t.call("get_logs", {"namespace": "payments", "workload": "backend", "previous": True})
    assert eid == "E1" and seen[0][3].startswith("backend-") and seen[0][-1] == "--previous"
    assert "256Mi -> 32Mi" in t.call("compare_revisions", {"namespace": "payments", "workload": "backend"})[1]
    assert "BACKEND_URL" in t.call("get_configmap", {"namespace": "demo", "name": "web-config"})[1]
    assert "OOMKilled" in t.call("inspect_workload", {"namespace": "payments", "workload": "backend"})[1]
    assert WEB[2] in t.call("list_workloads", {"namespace": "demo"})[1]
