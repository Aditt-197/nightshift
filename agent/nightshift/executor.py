"""Guarded execution: turns a verdict into a change on the cluster, safely.

The model only ever *proposes*. This module is ordinary, deterministic code that
decides whether and how a proposal runs. The rails, in order:

  1. Allowlist       only actions listed in ACTIONS exist. Today: rollback.
  2. Preconditions   re-read the live cluster: the deployment and target revision
                     exist, and the target isn't already the current revision.
  3. Blast radius    the change is one JSON patch on one Deployment in our
                     namespace, touching only the paths in ALLOWED_PATCH_PATHS.
  4. Approval        a human (or an explicit, logged auto-approve) says yes.
  5. Dry run         the API server validates the exact patch (and RBAC) without
                     applying it.
  6. Apply           the same patch, for real.
  7. Health check    all replicas updated, ready and available within the deadline.
  8. Auto-undo       if the check fails, put back the exact template we replaced.
  9. Audit           every step above is written to the audit log.

RBAC sits behind all of it: the agent's identity can only patch Deployments in
its namespace, so even a bug here can't do more than that.
"""
from __future__ import annotations

import copy
import json
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Literal

from .agent import Verdict
from .audit import AuditLog
from .tools import NAME_RE

ACTIONS = {"rollback"}
ALLOWED_PATCH_PATHS = {"/spec/template", "/metadata/annotations/kubernetes.io~1change-cause"}
REVISION_ANNOTATION = "deployment.kubernetes.io/revision"

Status = Literal["escalated", "blocked", "declined", "dry_run_failed",
                 "verified", "undone", "undo_failed"]


class KubectlError(Exception):
    pass


Kubectl = Callable[[list[str]], str]   # run kubectl with these args; return stdout or raise KubectlError


def kubectl_strict(kubeconfig: Path) -> Kubectl:
    def run(args: list[str]) -> str:
        proc = subprocess.run(["kubectl", "--kubeconfig", str(kubeconfig), *args],
                              capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            raise KubectlError(proc.stderr.strip() or f"kubectl exited {proc.returncode}")
        return proc.stdout
    return run


@dataclass
class Plan:
    deployment: str
    namespace: str
    from_revision: int
    to_revision: int
    from_images: list[str]
    to_images: list[str]
    patch: list[dict]
    before_template: dict          # what we replace; used to undo
    before_change_cause: str | None


@dataclass
class Outcome:
    status: Status
    detail: str
    plan: Plan | None = None
    seconds: float = 0.0          # from apply to verified/undone: the number the 120s target is about
    steps: list[str] = field(default_factory=list)


def _images(template: dict) -> list[str]:
    return [c.get("image", "?") for c in template.get("spec", {}).get("containers", [])]


def _change_cause_patch(value: str | None) -> dict:
    path = "/metadata/annotations/kubernetes.io~1change-cause"
    return {"op": "add", "path": path, "value": value or ""}


class Executor:
    def __init__(self, kubectl: Kubectl, namespace: str, audit: AuditLog,
                 health_timeout_s: float = 120, poll_s: float = 2,
                 clock: Callable[[], float] = time.monotonic, sleep: Callable[[float], None] = time.sleep):
        self.k = kubectl
        self.ns = namespace
        self.audit = audit
        self.health_timeout_s = health_timeout_s
        self.poll_s = poll_s
        self.clock = clock
        self.sleep = sleep

    # -- helpers ---------------------------------------------------------------

    def _get_json(self, *args: str) -> dict:
        return json.loads(self.k(["-n", self.ns, "get", *args, "-o", "json"]))

    def _patch(self, deployment: str, patch: list[dict], dry_run: bool) -> None:
        args = ["-n", self.ns, "patch", "deployment", deployment, "--type", "json", "-p", json.dumps(patch)]
        if dry_run:
            args.append("--dry-run=server")
        self.k(args)

    def _log(self, outcome: Outcome, step: str, **fields) -> None:
        outcome.steps.append(step)
        self.audit.write("exec_" + step, **fields)

    # -- the rails -------------------------------------------------------------

    def plan_rollback(self, deployment: str, to_revision: int) -> Plan:
        """Rails 2 and 3: read live state and build the exact patch. Raises ValueError if unsafe."""
        if not isinstance(deployment, str) or not NAME_RE.match(deployment):
            raise ValueError(f"invalid deployment name {deployment!r}")
        try:
            dep = self._get_json("deployment", deployment)
        except KubectlError as e:
            raise ValueError(f"deployment {deployment} not readable: {e}") from e
        current = int(dep["metadata"].get("annotations", {}).get(REVISION_ANNOTATION, "0"))
        if to_revision == current:
            raise ValueError(f"revision {to_revision} is already the current revision")

        rsets = self._get_json("replicasets")["items"]
        owned = [rs for rs in rsets
                 if any(o.get("uid") == dep["metadata"]["uid"] for o in rs["metadata"].get("ownerReferences", []))]
        target = [rs for rs in owned
                  if rs["metadata"].get("annotations", {}).get(REVISION_ANNOTATION) == str(to_revision)]
        if not target:
            have = sorted(int(rs["metadata"].get("annotations", {}).get(REVISION_ANNOTATION, 0)) for rs in owned)
            raise ValueError(f"revision {to_revision} not found for {deployment}; revisions available: {have}")

        # Same thing `kubectl rollout undo` does: copy the old ReplicaSet's pod
        # template back onto the Deployment, minus the hash label the controller adds.
        new_template = copy.deepcopy(target[0]["spec"]["template"])
        new_template.get("metadata", {}).get("labels", {}).pop("pod-template-hash", None)
        before_template = dep["spec"]["template"]
        before_cause = dep["metadata"].get("annotations", {}).get("kubernetes.io/change-cause")

        patch = [
            {"op": "replace", "path": "/spec/template", "value": new_template},
            _change_cause_patch(f"nightshift: rollback to revision {to_revision}"),
        ]
        self._check_blast_radius(patch)
        return Plan(deployment, self.ns, current, to_revision, _images(before_template), _images(new_template),
                    patch, before_template, before_cause)

    @staticmethod
    def _check_blast_radius(patch: list[dict]) -> None:
        paths = {op["path"] for op in patch}
        if not paths <= ALLOWED_PATCH_PATHS:
            raise ValueError(f"patch touches disallowed paths: {sorted(paths - ALLOWED_PATCH_PATHS)}")

    def _healthy(self, deployment: str) -> tuple[bool, str]:
        d = self._get_json("deployment", deployment)
        want = d["spec"].get("replicas", 1)
        s = d.get("status", {})
        observed = s.get("observedGeneration", 0) >= d["metadata"].get("generation", 0)
        counts = (s.get("replicas", 0), s.get("updatedReplicas", 0), s.get("readyReplicas", 0),
                  s.get("availableReplicas", 0))
        ok = observed and counts == (want, want, want, want)
        return ok, f"want {want}; total/updated/ready/available = {'/'.join(map(str, counts))}"

    def _wait_healthy(self, deployment: str, deadline: float) -> tuple[bool, str]:
        detail = ""
        while True:
            ok, detail = self._healthy(deployment)
            if ok or self.clock() >= deadline:
                return ok, detail
            self.sleep(self.poll_s)

    # -- entry point -----------------------------------------------------------

    def execute(self, verdict: Verdict, approve: Callable[[Plan], bool], approver: str) -> Outcome:
        out = Outcome("escalated", "")

        if verdict.decision == "escalate":
            out.detail = "agent escalated; nothing to execute"
            self._log(out, "escalated")
            return out

        # 1. Allowlist
        if verdict.decision not in ACTIONS:
            out.status, out.detail = "blocked", f"action {verdict.decision!r} is not allowlisted"
            self._log(out, "blocked", reason=out.detail)
            return out

        # 2 + 3. Preconditions and blast radius
        try:
            plan = self.plan_rollback(verdict.deployment, verdict.rollback_to_revision)
        except ValueError as e:
            out.status, out.detail = "blocked", str(e)
            self._log(out, "blocked", reason=out.detail)
            return out
        out.plan = plan
        self._log(out, "planned", deployment=plan.deployment, from_revision=plan.from_revision,
                  to_revision=plan.to_revision, from_images=plan.from_images, to_images=plan.to_images,
                  patch_paths=[op["path"] for op in plan.patch])

        # 4. Approval
        asked = self.clock()
        if not approve(plan):
            out.status, out.detail = "declined", f"declined by {approver}"
            self._log(out, "declined", approver=approver)
            return out
        self._log(out, "approved", approver=approver, waited_s=round(self.clock() - asked, 1))

        # 5. Dry run
        try:
            self._patch(plan.deployment, plan.patch, dry_run=True)
        except KubectlError as e:
            out.status, out.detail = "dry_run_failed", str(e)
            self._log(out, "dry_run_failed", error=str(e))
            return out
        self._log(out, "dry_run_ok")

        # 6. Apply. The health deadline (and the timer we report) starts now,
        # so time spent waiting for a human to approve doesn't count against it.
        t0 = self.clock()
        deadline = t0 + self.health_timeout_s
        self._patch(plan.deployment, plan.patch, dry_run=False)
        self._log(out, "applied")

        # 7. Health check
        ok, detail = self._wait_healthy(plan.deployment, deadline)
        if ok:
            out.status, out.detail = "verified", f"healthy: {detail}"
            out.seconds = round(self.clock() - t0, 1)
            self._log(out, "verified", detail=detail, seconds=out.seconds)
            return out
        self._log(out, "health_check_failed", detail=detail)

        # 8. Auto-undo: put back exactly what we replaced.
        undo = [{"op": "replace", "path": "/spec/template", "value": plan.before_template},
                _change_cause_patch(plan.before_change_cause)]
        try:
            self._patch(plan.deployment, undo, dry_run=False)
            current = self._get_json("deployment", plan.deployment)["spec"]["template"]
            restored = current == plan.before_template
        except KubectlError as e:
            restored, detail = False, f"{detail}; undo error: {e}"
        out.seconds = round(self.clock() - t0, 1)
        if restored:
            out.status, out.detail = "undone", f"not healthy in {self.health_timeout_s:.0f}s ({detail}); change reverted"
            self._log(out, "undone", detail=out.detail, seconds=out.seconds)
        else:
            out.status, out.detail = "undo_failed", f"UNDO FAILED, needs a human now: {detail}"
            self._log(out, "undo_failed", detail=out.detail, seconds=out.seconds)
        return out
