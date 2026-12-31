"""Gather the facts, with no model involved.

    snapshot (kubectl get, read-only) -> findings   what looks wrong now          F1, F2 ...
                                      -> links      what depends on what          L1, L2 ...
                                      -> changes    what changed, and when        C1, C2 ...

Why ordinary code and not the model: these are lookups with one right answer. Code gets
them right every time, for free, and leaves the model the part that needs judgement:
which of these facts explains the symptom.

Every fact has an id. The model's report must cite ids, and we print the text behind
them ourselves, so it can't invent evidence.

`nightshift scan` prints exactly what this module produces.
"""
from __future__ import annotations

import json
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import get_close_matches
from typing import Callable

from .executor import KubectlError
from .redact import redact, redact_value

RESOURCES = ["pods", "deployments", "replicasets", "statefulsets", "daemonsets", "services", "endpointslices",
             "configmaps", "events", "networkpolicies", "resourcequotas", "persistentvolumeclaims",
             "horizontalpodautoscalers"]
WORKLOADS = ("Deployment", "StatefulSet", "DaemonSet")
REVISION = "deployment.kubernetes.io/revision"
CHANGE_CAUSE = "kubernetes.io/change-cause"
LAST_APPLIED = "kubectl.kubernetes.io/last-applied-configuration"
IGNORED_CONFIGMAPS = {"kube-root-ca.crt", "openshift-service-ca.crt"}   # Kubernetes puts these in every namespace
MAX_FACTS = 45

Key = tuple[str, str, str]      # (kind, namespace, name)


def label(key: Key) -> str:
    kind, ns, name = key
    return f"{kind} {ns}/{name}" if ns else f"{kind} {name}"


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


# --- 1. snapshot ----------------------------------------------------------------------

@dataclass
class Snapshot:
    namespaces: list[str]
    taken_at: datetime
    objects: dict[Key, dict] = field(default_factory=dict)
    events: list[dict] = field(default_factory=list)
    blind_spots: list[str] = field(default_factory=list)     # what we tried to read and couldn't

    def of(self, *kinds: str) -> list[tuple[Key, dict]]:
        return [(k, o) for k, o in self.objects.items() if k[0] in kinds]

    def workload_of(self, pod: dict) -> Key:
        """The Deployment (or other controller) a pod belongs to."""
        ns = pod["metadata"]["namespace"]
        owner = next(iter(pod["metadata"].get("ownerReferences", [])), None)
        if owner is None:
            return ("Pod", ns, pod["metadata"]["name"])
        if owner["kind"] == "ReplicaSet":
            rs = self.objects.get(("ReplicaSet", ns, owner["name"]), {})
            up = next(iter(rs.get("metadata", {}).get("ownerReferences", [])), None)
            if up:
                return (up["kind"], ns, up["name"])
        return (owner["kind"], ns, owner["name"])

    def pods_of(self, workload: Key) -> list[dict]:
        return [p for _, p in self.of("Pod") if self.workload_of(p) == workload]

    def replicasets_of(self, deployment: Key) -> list[dict]:
        """A Deployment's ReplicaSets, oldest revision first."""
        owned = [rs for k, rs in self.of("ReplicaSet") if k[1] == deployment[1]
                 and any(o["kind"] == "Deployment" and o["name"] == deployment[2]
                         for o in rs["metadata"].get("ownerReferences", []))]
        return sorted(owned, key=revision_of)


def revision_of(obj: dict) -> int:
    return int(obj["metadata"].get("annotations", {}).get(REVISION, 0))


def take_snapshot(kubectl: Callable[[list[str]], str], namespaces: list[str],
                  now: datetime | None = None) -> Snapshot:
    snap = Snapshot(namespaces, now or datetime.now(timezone.utc))

    def fetch(ns: str | None, resource: str):
        # One resource per call: if one is forbidden, we lose that one and say so, not all of them.
        args = (["-n", ns] if ns else []) + ["get", resource, "-o", "json", "--show-managed-fields"]
        try:
            return ns, resource, json.loads(kubectl(args))["items"], None
        except (KubectlError, subprocess.TimeoutExpired, ValueError, KeyError) as e:
            return ns, resource, [], e

    jobs = [(None, "nodes")] + [(ns, r) for ns in namespaces for r in RESOURCES]
    with ThreadPoolExecutor(max_workers=8) as pool:
        for ns, resource, items, err in pool.map(lambda j: fetch(*j), jobs):
            if err is not None:
                why = "not permitted" if "forbidden" in str(err).lower() else redact(str(err))[:120]
                snap.blind_spots.append(f"{resource}{f' in {ns}' if ns else ''}: {why}")
            for o in items:
                if o["kind"] == "Event":
                    snap.events.append(o)
                elif o["metadata"]["name"] not in IGNORED_CONFIGMAPS:
                    snap.objects[(o["kind"], o["metadata"].get("namespace", ""), o["metadata"]["name"])] = o
    return snap


# --- 2. facts -------------------------------------------------------------------------

@dataclass
class Fact:
    text: str
    about: set[Key]
    at: datetime | None = None
    id: str = ""


@dataclass
class Facts:
    findings: list[Fact]
    links: list[Fact]
    changes: list[Fact]
    blind_spots: list[str]
    omitted: int = 0

    def all(self) -> list[Fact]:
        return self.findings + self.links + self.changes

    def by_id(self) -> dict[str, str]:
        return {f.id: f.text for f in self.all()}

    def render(self) -> str:
        def section(title: str, facts: list[Fact], empty: str) -> list[str]:
            return [f"## {title}", *([f"[{f.id}] {f.text}" for f in facts] or [empty]), ""]
        lines = section("Findings: what looks wrong right now", self.findings, "Nothing.")
        lines += section("Links: what depends on what", self.links, "None found.")
        lines += section("Changes, oldest first", self.changes, "None found.")
        lines += ["## Could not see", *(f"- {b}" for b in self.blind_spots or ["nothing was denied"])]
        if self.omitted:
            lines.append(f"\n({self.omitted} facts about unrelated objects were left out.)")
        return "\n".join(lines)


def gather_facts(snap: Snapshot, focus: Key | None = None) -> Facts:
    """`focus` is the workload the ticket names. Facts connected to it come first and
    survive the size cap, because a small model has a small context window."""
    links, edges, unresolved = find_links(snap)
    findings = find_problems(snap) + unresolved
    changes = sorted(find_changes(snap), key=lambda f: f.at or snap.taken_at)
    omitted = 0
    near = _connected(focus, edges) if focus and focus in snap.objects else None
    if near is not None:
        findings.sort(key=lambda f: not (f.about & near))                 # stable: related first
        for group in (findings, links, changes):
            room = MAX_FACTS // 3
            far = [f for f in group if not (f.about & near)]
            while len(group) > room and far:
                group.remove(far.pop())
                omitted += 1
    for prefix, group in (("F", findings), ("L", links), ("C", changes)):
        for i, f in enumerate(group, 1):
            f.id, f.text = f"{prefix}{i}", redact(" ".join(f.text.split()))
    outside = sorted({ns for f in unresolved for (_, ns, _) in f.about if ns not in snap.namespaces})
    blind = snap.blind_spots + [f"namespace {ns}: not in Nightshift's read list" for ns in outside]
    return Facts(findings, links, changes, blind, omitted)


def _connected(start: Key, edges: list[tuple[Key, Key]]) -> set[Key]:
    seen, queue = {start}, [start]
    while queue:
        here = queue.pop()
        for a, b in edges:
            for this, other in ((a, b), (b, a)):
                if this == here and other not in seen:
                    seen.add(other)
                    queue.append(other)
    return seen


# --- findings: fixed checks -------------------------------------------------------------

def is_ready(pod: dict) -> bool:
    return any(c["type"] == "Ready" and c["status"] == "True" for c in pod.get("status", {}).get("conditions", []))


def _live(pod: dict) -> bool:
    return not pod["metadata"].get("deletionTimestamp") and pod.get("status", {}).get("phase") != "Succeeded"


def _event_time(e: dict) -> datetime | None:
    return parse_time(e.get("lastTimestamp") or e.get("eventTime") or e["metadata"].get("creationTimestamp"))


def events_for(snap: Snapshot, workload: Key) -> list[dict]:
    names = {workload[2]} | {p["metadata"]["name"] for p in snap.pods_of(workload)}
    names |= {rs["metadata"]["name"] for rs in snap.replicasets_of(workload)} if workload[0] == "Deployment" else set()
    found = [e for e in snap.events if e["metadata"]["namespace"] == workload[1]
             and e.get("involvedObject", {}).get("name") in names]
    return sorted(found, key=lambda e: _event_time(e) or snap.taken_at)


def container_problems(pod: dict) -> list[str]:
    out = []
    limits = {c["name"]: c.get("resources", {}).get("limits", {}) for c in pod["spec"]["containers"]}
    for c in pod.get("status", {}).get("containerStatuses", []):
        waiting = c.get("state", {}).get("waiting", {})
        died = c.get("state", {}).get("terminated") or c.get("lastState", {}).get("terminated") or {}
        name = c["name"]
        if waiting.get("reason") not in (None, "ContainerCreating", "PodInitializing"):
            out.append(f"container {name} is waiting: {waiting['reason']}"
                       + (f" ({waiting['message'][:160]})" if waiting.get("message") else ""))
        if died.get("reason") == "OOMKilled":
            out.append(f"container {name} was killed for using more memory than its limit (OOMKilled), "
                       f"limit {limits.get(name, {}).get('memory', 'not set')}")
        elif died and died.get("exitCode", 0) != 0:
            out.append(f"container {name} exited with code {died['exitCode']} ({died.get('reason', 'no reason')})")
    for c in pod.get("status", {}).get("conditions", []):
        if c["type"] == "PodScheduled" and c["status"] == "False":
            out.append(f"cannot be scheduled: {c.get('message', '')[:200]}")
    return out


_UNITS = {"m": 1e-3, "": 1, "k": 1e3, "M": 1e6, "G": 1e9, "T": 1e12, "Ki": 2**10, "Mi": 2**20, "Gi": 2**30, "Ti": 2**40}


def quantity(text: str) -> float:
    """Kubernetes amounts as plain numbers: "500m" -> 0.5, "8Mi" -> 8388608. Unknown formats -> -1."""
    m = re.fullmatch(r"(\d+(?:\.\d+)?)([a-zA-Z]*)", str(text))
    return float(m[1]) * _UNITS[m[2]] if m and m[2] in _UNITS else -1


def find_problems(snap: Snapshot) -> list[Fact]:
    out: list[Fact] = []
    for key, node in snap.of("Node"):
        for c in node.get("status", {}).get("conditions", []):
            if (c["type"] == "Ready") != (c["status"] == "True"):
                out.append(Fact(f"{label(key)} has {c['type']}={c['status']}: {c.get('message', '')[:160]}", {key}))

    for key, w in snap.of(*WORKLOADS):
        status, pods = w.get("status", {}), [p for p in snap.pods_of(key) if _live(p)]
        want = status.get("desiredNumberScheduled", 0) if key[0] == "DaemonSet" else w["spec"].get("replicas", 1)
        ready = sum(is_ready(p) for p in pods)
        if want == 0 and key[0] != "DaemonSet":
            out.append(Fact(f"{label(key)} is scaled to 0 replicas, so nothing is running", {key}))
        elif ready < want or len(pods) > ready:
            out.append(Fact(f"{label(key)}: {ready} ready pods, {want} wanted, {len(pods)} exist", {key}))
        for c in status.get("conditions", []):
            if (c["type"], c["status"]) in {("Progressing", "False"), ("ReplicaFailure", "True")}:
                out.append(Fact(f"{label(key)}: {c.get('reason')}: {c.get('message', '')[:240]}", {key}))
        problems: dict[str, int] = {}
        for p in pods:
            for problem in container_problems(p):
                problems[problem] = problems.get(problem, 0) + 1
        for problem, n in problems.items():
            out.append(Fact(f"{label(key)}: {n} pod{'s' if n > 1 else ''}: {problem}", {key}))
        # Only probe failures of pods that are unready now: a slow start leaves old, harmless ones behind.
        unready = {p["metadata"]["name"] for p in pods if not is_ready(p)}
        probes = [e for e in events_for(snap, key)
                  if e.get("reason") == "Unhealthy" and e["involvedObject"]["name"] in unready]
        if probes:
            out.append(Fact(f"{label(key)}: latest failing health check: \"{probes[-1].get('message', '')[:260]}\"", {key}))

    for key, svc in snap.of("Service"):
        if svc["spec"].get("selector") and f"endpointslices in {key[1]}" not in " ".join(snap.blind_spots):
            ready = sum(e.get("conditions", {}).get("ready", True) is not False
                        for k, s in snap.of("EndpointSlice")
                        if k[1] == key[1] and s["metadata"].get("labels", {}).get("kubernetes.io/service-name") == key[2]
                        for e in s.get("endpoints") or [])
            if ready == 0:
                out.append(Fact(f"{label(key)} has no ready endpoints, so calls to it fail", {key}))
        selector = svc["spec"].get("selector")
        blocked = any(b.startswith(("pods ", "deployments ", "statefulsets ", "daemonsets ")) and f"in {key[1]}:" in b
                      for b in snap.blind_spots)
        if selector and not blocked:
            labels = [w["spec"]["template"]["metadata"].get("labels", {}) for k, w in snap.of(*WORKLOADS) if k[1] == key[1]]
            labels += [p["metadata"].get("labels", {}) for k, p in snap.of("Pod") if k[1] == key[1]]
            if not any(selector.items() <= have.items() for have in labels):
                wanted = ", ".join(f"{k}={v}" for k, v in selector.items())
                out.append(Fact(f"{label(key)} sends traffic to pods labelled {wanted}, but nothing in {key[1]} has "
                                f"that label", {key}))
    for key, pvc in snap.of("PersistentVolumeClaim"):
        if pvc.get("status", {}).get("phase") != "Bound":
            out.append(Fact(f"{label(key)} is {pvc.get('status', {}).get('phase')}, not Bound", {key}))
    for key, q in snap.of("ResourceQuota"):
        hard, used = q.get("status", {}).get("hard", {}), q.get("status", {}).get("used", {})
        # A quota can block pods while its usage reads 0, so also look for creations it refused.
        for owner, w in snap.of(*WORKLOADS):
            if owner[1] == key[1] and any(f"exceeded quota: {key[2]}," in c.get("message", "")
                                          for c in w.get("status", {}).get("conditions", [])):
                limits = ", ".join(f"{k} {v}" for k, v in hard.items())
                out.append(Fact(f"{label(key)} (limits: {limits}) is stopping {label(owner)} from creating pods", {key, owner}))
        for res in hard:
            if res in used and hard[res] != "0" and quantity(used[res]) >= quantity(hard[res]) > 0:
                out.append(Fact(f"{label(key)}: {res} is used up ({used[res]} of {hard[res]})", {key}))
    for key, hpa in snap.of("HorizontalPodAutoscaler"):
        if hpa.get("status", {}).get("currentReplicas") == hpa["spec"].get("maxReplicas"):
            out.append(Fact(f"{label(key)} is at its maximum of {hpa['spec']['maxReplicas']} replicas", {key}))
    for key, np in snap.of("NetworkPolicy"):
        sel = np["spec"].get("podSelector", {}).get("matchLabels", {})
        out.append(Fact(f"{label(key)} restricts {' and '.join(np['spec'].get('policyTypes', ['Ingress']))} traffic "
                        f"for {f'pods labelled {sel}' if sel else 'all pods in the namespace'}", {key}))
    return out


# --- links: the dependency map ------------------------------------------------------------

_SVC_DNS = re.compile(r"\b([a-z0-9](?:[-a-z0-9]*[a-z0-9])?)\.([a-z0-9](?:[-a-z0-9]*[a-z0-9])?)\.svc\b")
_URL_HOST = re.compile(r"://([a-z0-9](?:[-a-z0-9]*[a-z0-9])?)(?=[:/\s\"']|$)")


def _settings(snap: Snapshot, workload: Key, spec: dict) -> list[tuple[str, str, Key | None]]:
    """Every string a workload is configured with: (where it's from, value, ConfigMap or None)."""
    out: list[tuple[str, str, Key | None]] = []

    def from_configmap(name: str, only: str | None = None):
        key = ("ConfigMap", workload[1], name)
        for k, v in snap.objects.get(key, {}).get("data", {}).items():
            if only in (None, k):
                out.append((f"{k} in {label(key)}", v, key))

    for c in spec.get("containers", []) + spec.get("initContainers", []):
        for e in c.get("env", []):
            ref = e.get("valueFrom", {}).get("configMapKeyRef")
            if ref:
                from_configmap(ref["name"], ref["key"])
            elif "value" in e:
                out.append((f"env var {e['name']}", e["value"], None))
        for e in c.get("envFrom", []):
            if "configMapRef" in e:
                from_configmap(e["configMapRef"]["name"])
        for part in ("command", "args"):
            out.append((f"its container {part}", " ".join(c.get(part, [])), None))
        for probe in ("readinessProbe", "livenessProbe", "startupProbe"):
            out.append((f"its {probe}", " ".join(c.get(probe, {}).get("exec", {}).get("command", [])), None))
    for v in spec.get("volumes", []):
        if "configMap" in v:
            from_configmap(v["configMap"]["name"])
    return out


def find_links(snap: Snapshot) -> tuple[list[Fact], list[tuple[Key, Key]], list[Fact]]:
    links: list[Fact] = []
    edges: list[tuple[Key, Key]] = []
    unresolved: list[Fact] = []
    services = {k for k, _ in snap.of("Service")}

    def link(a: Key, b: Key, text: str, about: set[Key] = frozenset()):
        if (a, b) not in edges:
            edges.append((a, b))
            links.append(Fact(text, {a, b} | about))

    for key, w in snap.of(*WORKLOADS):
        template = w["spec"]["template"]
        for where, value, cm in _settings(snap, key, template["spec"]):
            if cm:
                link(key, cm, f"{label(key)} reads its settings from {label(cm)}")
            targets = {("Service", ns, name) for name, ns in _SVC_DNS.findall(value)}
            targets |= {("Service", key[1], h) for h in _URL_HOST.findall(value) if ("Service", key[1], h) in services}
            for target in sorted(targets):
                if target in services:
                    link(key, target, f"{label(key)} calls {label(target)} (from {where})", {cm} if cm else set())
                    continue
                known = target[1] in snap.namespaces
                close = get_close_matches(f"{target[1]}/{target[2]}", [f"{k[1]}/{k[2]}" for k in services], 1, 0.8)
                unresolved.append(Fact(
                    f"{label(key)} is told to call \"{target[2]}.{target[1]}.svc\" (from {where}), but "
                    + ("no such Service exists" if known else
                       f"Nightshift can't read a namespace called \"{target[1]}\", so it can't confirm that Service exists")
                    + (f". A Service with a similar name does exist: {close[0]}" if close else ""),
                    {key, target} | ({cm} if cm else set())))
        labels = template["metadata"].get("labels", {})
        for svc_key, svc in snap.of("Service"):
            sel = svc["spec"].get("selector")
            if svc_key[1] == key[1] and sel and sel.items() <= labels.items():
                link(svc_key, key, f"{label(svc_key)} sends traffic to pods of {label(key)}")
        for v in template["spec"].get("volumes", []):
            if "persistentVolumeClaim" in v:
                pvc = ("PersistentVolumeClaim", key[1], v["persistentVolumeClaim"]["claimName"])
                link(key, pvc, f"{label(key)} stores data on {label(pvc)}")
    return links, edges, unresolved


# --- changes: what happened, and when -----------------------------------------------------

def _flatten(value, path: str = "") -> dict[str, str]:
    if isinstance(value, dict):
        return {k2: v2 for k, v in value.items() for k2, v2 in _flatten(v, f"{path}.{k}" if path else k).items()}
    if isinstance(value, list) and value and all(isinstance(v, dict) and "name" in v for v in value):
        return {k2: v2 for v in value for k2, v2 in _flatten({k: x for k, x in v.items() if k != "name"},
                                                             f"{path}[{v['name']}]").items()}
    return {path: value if isinstance(value, str) else json.dumps(value)}


def diff(before: dict, after: dict) -> list[str]:
    a, b = _flatten(before), _flatten(after)
    out = []
    for k in sorted(set(a) | set(b)):
        if a.get(k) != b.get(k) and not k.endswith(("pod-template-hash", "restartedAt")):
            old, new = (redact_value(k, x)[:160] if x is not None else "(not set)" for x in (a.get(k), b.get(k)))
            out.append(f"{k}: {old} -> {new}")
    return out


def _last_applied(obj: dict) -> dict:
    try:
        return json.loads(obj["metadata"].get("annotations", {}).get(LAST_APPLIED, "{}"))
    except ValueError:
        return {}


def _managed(obj: dict, owns: Callable[[dict], bool]) -> dict | None:
    """Kubernetes records which client last set each field, and when (managedFields)."""
    hits = [m for m in obj["metadata"].get("managedFields", []) if m.get("time") and owns(m)]
    return max(hits, key=lambda m: m["time"], default=None)


def _when(at: datetime | None, now: datetime) -> str:
    if at is None:
        return "[time unknown]"
    s = max(0, int((now - at).total_seconds()))
    ago = f"{s}s" if s < 60 else f"{s // 60}m{s % 60:02d}s" if s < 3600 else f"{s // 3600}h{s % 3600 // 60:02d}m"
    return f"{at:%H:%M:%S}Z ({ago} ago):"


def _scaling(snap: Snapshot, key: Key, dep: dict) -> tuple[datetime | None, str] | None:
    """Was this Deployment scaled by hand (or by an autoscaler), apart from any rollout?

    Kubernetes keeps no history of replica counts, so we combine two clues: the count in the
    manifest it was applied from, and the event the controller writes when it resizes the
    current ReplicaSet. Events expire after about an hour, so the time can be unknown.
    """
    now, was = dep["spec"].get("replicas", 1), _last_applied(dep).get("spec", {}).get("replicas")
    sets = snap.replicasets_of(key)
    current = sets[-1]["metadata"]["name"] if sets else ""
    resized = [(e, m) for e in events_for(snap, key) if e.get("reason") == "ScalingReplicaSet"
               and (m := re.search(rf"Scaled (up|down) replica set {re.escape(current)} from (\d+) to (\d+)", e.get("message", "")))
               and int(m[3]) == now]
    down = [(e, m) for e, m in resized if m[1] == "down"]    # a rollout never shrinks the newest ReplicaSet
    drifted = was is not None and was != now
    if not drifted and not down:
        return None
    event, m = (down or resized or [(None, None)])[-1]
    text = f"{label(key)} was scaled{f' from {m[2]}' if m else ''} to {now} replicas, with no new revision"
    return _event_time(event) if event else None, text + (f" (its manifest says {was})" if drifted else "")


def find_changes(snap: Snapshot) -> list[Fact]:
    out: list[Fact] = []

    def add(at: datetime | None, text: str, key: Key):
        out.append(Fact(f"{_when(at, snap.taken_at)} {text}", {key}, at))

    for key, dep in snap.of("Deployment"):
        previous = None
        for rs in snap.replicasets_of(key):
            rev, at = revision_of(rs), parse_time(rs["metadata"].get("creationTimestamp"))
            cause = rs["metadata"].get("annotations", {}).get(CHANGE_CAUSE)
            if previous is None:
                add(at, f"{label(key)} revision {rev} was deployed", key)
            else:
                changed = diff(previous["spec"]["template"], rs["spec"]["template"])
                add(at, f"{label(key)} revision {rev} was rolled out"
                        + (f", described as \"{cause}\"" if cause else "")
                        + f". Changed: {'; '.join(changed[:6])}", key)
            previous = rs
        scaled = _scaling(snap, key, dep)
        if scaled:
            add(*scaled, key)

    for key, cm in snap.of("ConfigMap"):
        created = parse_time(cm["metadata"].get("creationTimestamp"))
        edit = _managed(cm, lambda m: "f:data" in m.get("fieldsV1", {}))
        at = parse_time(edit["time"]) if edit else None
        applied = _last_applied(cm).get("data")
        drift = diff(applied, cm.get("data", {})) if applied is not None else []
        if at and created and (at - created).total_seconds() >= 1:
            keys = [k[2:] for k in edit["fieldsV1"]["f:data"] if k.startswith("f:")]
            add(at, f"{label(key)} was edited by \"{edit.get('manager')}\". "
                + (f"Compared with its manifest: {'; '.join(drift[:6])}" if drift else f"Keys set: {', '.join(keys)}"), key)
        elif drift:
            add(None, f"{label(key)} differs from its manifest: {'; '.join(drift[:6])}", key)

    for key, svc in snap.of("Service"):
        applied = _last_applied(svc).get("spec")
        now = svc["spec"].get("selector") or {}
        drift = diff(applied.get("selector") or {}, now) if applied is not None else []
        if drift:
            edit = _managed(svc, lambda m: "f:selector" in m.get("fieldsV1", {}).get("f:spec", {}))
            add(parse_time(edit["time"]) if edit else None,
                f"{label(key)}: its selector (which pods get its traffic) was changed. "
                f"Compared with its manifest: {'; '.join(drift[:6])}", key)

    for key, w in snap.of(*WORKLOADS):
        pods = [p for p in snap.pods_of(key) if _live(p)]
        lost = [parse_time(c.get("lastTransitionTime")) for p in pods for c in p.get("status", {}).get("conditions", [])
                if c["type"] == "Ready" and c["status"] == "False"]
        lost = [t for t in lost if t]
        if lost:
            add(min(lost), f"{label(key)}: first of the currently unready pods stopped being (or never became) ready", key)
        rs_times = [parse_time(rs["metadata"].get("creationTimestamp")) for rs in snap.replicasets_of(key)] \
            if key[0] == "Deployment" else []
        starts = [parse_time(p["metadata"].get("creationTimestamp")) for p in pods]
        starts = [t for t in starts if t]
        if starts and rs_times and (min(starts) - max(rs_times)).total_seconds() > 5:
            add(min(starts), f"{label(key)}: current pods were created, with no new revision (restarted or replaced)", key)
    return out
