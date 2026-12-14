import copy
import json

import pytest

from nightshift.agent import Verdict
from nightshift.audit import AuditLog
from nightshift.executor import Executor, KubectlError

GOOD = {"metadata": {"labels": {"app": "web"}}, "spec": {"containers": [{"name": "web", "image": "nginx:1.27-alpine"}]}}
BAD = {"metadata": {"labels": {"app": "web"}}, "spec": {"containers": [{"name": "web", "image": "nginx:1.27.9-alpinee"}]}}


class FakeCluster:
    """Just enough of the API server for the executor: one deployment, its ReplicaSets, json patches."""

    def __init__(self, healthy_after_patch=True, fail_dry_run=False):
        self.dep = {"metadata": {"name": "web", "uid": "u1", "generation": 2,
                                 "annotations": {"deployment.kubernetes.io/revision": "2",
                                                 "kubernetes.io/change-cause": "bump nginx"}},
                    "spec": {"replicas": 3, "template": copy.deepcopy(BAD)},
                    "status": {"observedGeneration": 2, "replicas": 4, "updatedReplicas": 1,
                               "readyReplicas": 3, "availableReplicas": 3}}

        def rs(rev, tmpl, uid="u1"):
            t = copy.deepcopy(tmpl)
            t["metadata"]["labels"]["pod-template-hash"] = f"h{rev}"
            return {"metadata": {"annotations": {"deployment.kubernetes.io/revision": str(rev)},
                                 "ownerReferences": [{"uid": uid}]}, "spec": {"template": t}}
        self.rsets = [rs(1, GOOD), rs(2, BAD), rs(7, GOOD, uid="someone-else")]
        self.healthy_after_patch = healthy_after_patch
        self.fail_dry_run = fail_dry_run
        self.patches = []          # real (non dry-run) patches applied

    def __call__(self, args):
        assert args[:2] == ["-n", "demo"], args
        verb = args[2]
        if verb == "get" and args[3] == "deployment":
            if args[4] != "web":
                raise KubectlError(f'deployments.apps "{args[4]}" not found')
            return json.dumps(self.dep)
        if verb == "get" and args[3] == "replicasets":
            return json.dumps({"items": self.rsets})
        if verb == "patch":
            patch = json.loads(args[args.index("-p") + 1])
            if "--dry-run=server" in args:
                if self.fail_dry_run:
                    raise KubectlError("admission webhook denied the request")
                return "patched (server dry run)"
            for op in patch:
                if op["path"] == "/spec/template":
                    self.dep["spec"]["template"] = op["value"]
                else:
                    self.dep["metadata"]["annotations"]["kubernetes.io/change-cause"] = op["value"]
            self.patches.append(patch)
            self.dep["metadata"]["generation"] += 1
            good = self.dep["spec"]["template"] == GOOD and self.healthy_after_patch
            self.dep["status"] = {"observedGeneration": self.dep["metadata"]["generation"], "replicas": 3,
                                  "updatedReplicas": 3, "readyReplicas": 3 if good else 0,
                                  "availableReplicas": 3 if good else 0}
            return "patched"
        raise AssertionError(f"unexpected kubectl {args}")


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def make(tmp_path, cluster):
    clock = FakeClock()
    ex = Executor(cluster, "demo", AuditLog(tmp_path, "T"), health_timeout_s=120, poll_s=2,
                  clock=clock, sleep=clock.sleep)
    return ex


def rollback(rev=1, dep="web"):
    return Verdict(decision="rollback", deployment=dep, rollback_to_revision=rev, confidence="high",
                   summary="s", evidence=[])


def test_happy_path_rolls_back_and_verifies(tmp_path):
    c = FakeCluster()
    out = make(tmp_path, c).execute(rollback(), lambda p: True, "test")
    assert out.status == "verified"
    assert out.steps == ["planned", "approved", "dry_run_ok", "applied", "verified"]
    assert c.dep["spec"]["template"] == GOOD                       # hash label stripped, template restored
    assert out.plan.from_images == ["nginx:1.27.9-alpinee"] and out.plan.to_images == ["nginx:1.27-alpine"]


def test_escalate_does_nothing(tmp_path):
    c = FakeCluster()
    v = Verdict(decision="escalate", confidence="low", summary="s", evidence=[])
    out = make(tmp_path, c).execute(v, lambda p: pytest.fail("must not ask"), "test")
    assert out.status == "escalated" and c.patches == []


def test_declined_changes_nothing(tmp_path):
    c = FakeCluster()
    out = make(tmp_path, c).execute(rollback(), lambda p: False, "test")
    assert out.status == "declined" and c.patches == []


@pytest.mark.parametrize("verdict,reason", [
    (rollback(rev=2), "already the current revision"),
    (rollback(rev=5), "not found"),
    (rollback(rev=7), "not found"),            # revision 7 belongs to another deployment's ReplicaSet
    (rollback(dep="payments"), "not readable"),
    (rollback(dep="web --all"), "invalid deployment name"),
])
def test_preconditions_block_before_approval(tmp_path, verdict, reason):
    c = FakeCluster()
    out = make(tmp_path, c).execute(verdict, lambda p: pytest.fail("must not ask"), "test")
    assert out.status == "blocked" and reason in out.detail and c.patches == []


def test_dry_run_failure_stops_before_apply(tmp_path):
    c = FakeCluster(fail_dry_run=True)
    out = make(tmp_path, c).execute(rollback(), lambda p: True, "test")
    assert out.status == "dry_run_failed" and c.patches == []


def test_unhealthy_after_apply_is_undone_within_deadline(tmp_path):
    c = FakeCluster(healthy_after_patch=False)
    out = make(tmp_path, c).execute(rollback(), lambda p: True, "test")
    assert out.status == "undone"
    assert c.dep["spec"]["template"] == BAD                         # exactly what was there before
    assert c.dep["metadata"]["annotations"]["kubernetes.io/change-cause"] == "bump nginx"
    assert len(c.patches) == 2 and out.seconds <= 122


def test_blast_radius_rejects_other_paths():
    with pytest.raises(ValueError, match="disallowed"):
        Executor._check_blast_radius([{"op": "replace", "path": "/spec/replicas", "value": 0}])


def test_time_waiting_for_approval_does_not_count(tmp_path):
    c = FakeCluster()
    ex = make(tmp_path, c)

    def slow_human(plan):
        ex.sleep(300)          # human takes 5 minutes to answer
        return True
    out = ex.execute(rollback(), slow_human, "test")
    assert out.status == "verified" and out.seconds < 120
