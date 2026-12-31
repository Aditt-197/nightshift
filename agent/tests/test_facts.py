"""The fixtures are `kubectl get` output captured from a real API server after running each
fault script (pod statuses were simulated, since no kubelet ran there)."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from nightshift.executor import KubectlError
from nightshift.facts import gather_facts, take_snapshot

WEB, BACKEND = ("Deployment", "demo", "web"), ("Deployment", "payments", "backend")
NOW = datetime(2026, 12, 30, 1, 5, tzinfo=timezone.utc)


def fake_kubectl(name, change=lambda objects: None, deny=()):
    objects = json.loads((Path(__file__).parent / "fixtures" / f"{name}.json").read_text())
    change(objects)

    def run(args):
        if args[0] == "get" or args[2] == "get":
            ns, res = ("", args[1]) if args[0] == "get" else (args[1], args[3])
            if res in deny:
                raise KubectlError(f'{res} is forbidden: User "x" cannot list')
            return json.dumps({"items": objects[f"{ns}/{res}"]})
        return f"output of {' '.join(args)}"
    return run


def facts_for(name, **kw):
    snap = take_snapshot(fake_kubectl(name, **kw), ["demo", "payments"], now=NOW)
    return gather_facts(snap, WEB)


def texts(facts):
    return "\n".join(f.text for f in facts)


def test_dependency_outage_shows_who_scaled_what():
    f = facts_for("dependency")
    assert "Deployment payments/backend is scaled to 0 replicas" in texts(f.findings)
    assert "Deployment demo/web calls Service payments/backend" in texts(f.links)
    assert "payments/backend was scaled from 1 to 0 replicas" in texts(f.changes)


def test_oom_shows_the_kill_and_the_limit_change():
    f = facts_for("oom")
    assert "OOMKilled), limit 32Mi" in texts(f.findings)
    assert "limits.memory: 256Mi -> 32Mi" in texts(f.changes) and "CHG-2031" in texts(f.changes)
    assert "was scaled" not in texts(f.changes)          # a rollout is not a manual scale


def test_config_edit_is_found_without_a_rollout():
    f = facts_for("config")
    assert "web-config was edited" in texts(f.changes)
    assert "backend.payments.svc.cluster.local/ -> http://backend.payment.svc" in texts(f.changes)
    assert "revision 2" not in texts(f.changes)
    assert "payments/backend" not in "".join(x.text for x in f.findings if "ready pods" in x.text)
    assert any("namespace payment:" in b for b in f.blind_spots)


def test_changes_are_in_time_order_and_ids_are_unique():
    for name in ("dependency", "oom", "config"):
        f = facts_for(name)
        times = [c.at for c in f.changes if c.at]
        assert times == sorted(times)
        assert len(f.by_id()) == len(f.all())


def test_denied_resources_become_blind_spots_not_crashes():
    f = facts_for("oom", deny=("configmaps", "endpointslices", "nodes"))
    assert "configmaps in payments: not permitted" in f.blind_spots and "nodes: not permitted" in f.blind_spots
    assert "no ready endpoints" not in texts(f.findings)      # can't see them, so don't claim they're missing


def test_secrets_in_config_never_reach_the_facts():
    def leak(objects):
        d = objects["demo/configmaps"][0]
        d["data"]["DB_PASSWORD"] = "hunter2-very-secret"
        d["data"]["BACKEND_URL"] = "http://admin:hunter2-very-secret@backend.payment.svc/"
    assert "hunter2" not in facts_for("config", change=leak).render()


def test_unrelated_facts_are_dropped_first_when_there_are_too_many():
    def crowd(objects):
        dep = objects["payments/deployments"][0]
        for i in range(60):
            other = json.loads(json.dumps(dep))
            other["metadata"]["name"] = f"other-{i}"
            other["spec"]["template"]["metadata"]["labels"] = {"app": f"other-{i}"}
            other["spec"]["template"]["spec"]["containers"][0].pop("envFrom", None)
            objects["payments/deployments"].append(other)
    f = facts_for("dependency", change=crowd)
    assert f.omitted > 0 and len(f.all()) < 60
    assert "payments/backend was scaled from 1 to 0" in texts(f.changes)


@pytest.mark.parametrize("condition,expected", [
    ({"type": "MemoryPressure", "status": "True", "message": "low"}, True),
    ({"type": "Ready", "status": "Unknown", "message": "no heartbeat"}, True),
    ({"type": "Ready", "status": "True", "message": "ok"}, False)])
def test_node_health(condition, expected):
    def set_node(objects):
        objects["/nodes"][0]["status"]["conditions"] = [condition]
    assert ("Node sim has" in texts(facts_for("oom", change=set_node).findings)) is expected


def test_quota_that_refused_a_pod_is_named_even_when_its_usage_is_zero():
    def add(objects):
        objects["payments/resourcequotas"] = [{"kind": "ResourceQuota", "metadata": {"name": "budget", "namespace": "payments"},
                                               "status": {"hard": {"requests.memory": "8Mi"}, "used": {"requests.memory": "0"}}}]
        objects["payments/deployments"][0]["status"]["conditions"] = [
            {"type": "ReplicaFailure", "status": "True", "reason": "FailedCreate",
             "message": 'pods "x" is forbidden: exceeded quota: budget, requested: requests.memory=16Mi'}]
    assert "ResourceQuota payments/budget (limits: requests.memory 8Mi) is stopping Deployment payments/backend" \
        in texts(facts_for("dependency", change=add).findings)


@pytest.mark.parametrize("used,flagged", [("16Mi", True), ("8Mi", True), ("4Mi", False), ("8388608", True)])
def test_quota_usage_is_compared_as_amounts_not_text(used, flagged):
    def add(objects):
        objects["payments/resourcequotas"] = [{"kind": "ResourceQuota", "metadata": {"name": "budget", "namespace": "payments"},
                                               "status": {"hard": {"requests.memory": "8Mi"}, "used": {"requests.memory": used}}}]
    assert ("is used up" in texts(facts_for("dependency", change=add).findings)) is flagged


def test_service_with_a_selector_that_matches_nothing():
    def retarget(objects):
        objects["payments/services"][0]["spec"]["selector"] = {"app": "backend-v2"}
    f = facts_for("dependency", change=retarget)
    assert "Service payments/backend sends traffic to pods labelled app=backend-v2, but nothing in payments" in texts(f.findings)
    assert "but nothing in" not in texts(facts_for("dependency").findings)       # scaled to 0 is not a wrong selector
    assert "but nothing in" not in texts(facts_for("dependency", change=retarget, deny=("deployments",)).findings)


def test_a_changed_service_selector_is_in_the_timeline():
    def retarget(objects):
        svc = objects["payments/services"][0]
        svc["spec"]["selector"] = {"app": "backend-v2"}
        svc["metadata"]["managedFields"] = [{"manager": "kubectl-patch", "time": "2026-12-30T01:00:00Z",
                                             "fieldsV1": {"f:spec": {"f:selector": {}}}}]
    changes = texts(facts_for("dependency", change=retarget).changes)
    assert "01:00:00Z" in changes and "app: backend -> backend-v2" in changes
    assert "its selector" not in texts(facts_for("dependency").changes)
