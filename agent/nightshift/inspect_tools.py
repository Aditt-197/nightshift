"""The read-only tools the model uses to test its hypotheses.

Same rules as tools.py: the model picks a tool and fills in names, we build the
command, every name is validated. Two differences:

  - It may choose the namespace, but only from the configured list (and RBAC enforces
    the same list again on the cluster side).
  - It names workloads, not pods. Pod names are random strings that small models
    mistype, so the code finds the right pod: an unready one if there is one.

Every result gets an id (E1, E2 ...) that the final report can cite.
"""
from __future__ import annotations

import json
import subprocess
from typing import Callable

from .executor import KubectlError
from .facts import (WORKLOADS, Key, Snapshot, _event_time, _live, container_problems, diff, events_for, is_ready, label,
                    revision_of)
from .redact import redact, redact_value
from .tools import NAME_RE, ToolError

MAX_CHARS = 3500


def _tool(tool_name: str, description: str, /, **props: dict) -> dict:
    optional = {"previous"}
    return {"type": "function", "function": {"name": tool_name, "description": description, "parameters": {
        "type": "object", "properties": props, "required": [p for p in props if p not in optional],
        "additionalProperties": False}}}


class InspectTools:
    def __init__(self, kubectl: Callable[[list[str]], str], snap: Snapshot):
        self.kubectl, self.snap = kubectl, snap
        self.results: dict[str, str] = {}
        ns = {"type": "string", "enum": snap.namespaces}
        wl = {"type": "string", "description": "Deployment, StatefulSet or DaemonSet name, not a pod name"}
        self._tools = {
            "inspect_workload": (self.inspect_workload, _tool(
                "inspect_workload", "One workload in detail: its spec (image, limits, env, probes), the state of each "
                "pod, and its recent events.", namespace=ns, workload=wl)),
            "get_logs": (self.get_logs, _tool(
                "get_logs", "Last 40 log lines from one of the workload's pods (an unready one if there is one). "
                "previous=true reads the container that crashed before this one.",
                namespace=ns, workload=wl, previous={"type": "boolean"})),
            "get_configmap": (self.get_configmap, _tool(
                "get_configmap", "The current contents of a ConfigMap.",
                namespace=ns, name={"type": "string"})),
            "compare_revisions": (self.compare_revisions, _tool(
                "compare_revisions", "What changed between each revision of a Deployment.", namespace=ns, workload=wl)),
            "list_workloads": (self.list_workloads, _tool(
                "list_workloads", "Every workload and Service in a namespace, with its health.", namespace=ns)),
        }

    def schemas(self) -> list[dict]:
        return [schema for _, schema in self._tools.values()]

    def names(self) -> set[str]:
        return set(self._tools)

    def call(self, name: str, args: dict) -> tuple[str | None, str]:
        """Returns (evidence id, output). Errors have no id: they aren't evidence."""
        if name not in self._tools:
            return None, f"ERROR: unknown tool {name!r}. Available: {', '.join(self._tools)}"
        fn, schema = self._tools[name]
        allowed = schema["function"]["parameters"]["properties"]
        args = {k: v for k, v in args.items() if k in allowed}
        try:
            for k in schema["function"]["parameters"]["required"]:
                if not isinstance(args.get(k), str) or not NAME_RE.match(args[k]):
                    raise ToolError(f"invalid {k}: {args.get(k)!r}")
            if args["namespace"] not in self.snap.namespaces:
                raise ToolError(f"namespace {args['namespace']!r} is not one you can read. "
                                f"You can read: {', '.join(self.snap.namespaces)}")
            out = redact(fn(**args)).strip() or "(empty)"
        except (ToolError, KubectlError) as e:
            return None, f"ERROR: {redact(str(e))[:400]}"
        except subprocess.TimeoutExpired:
            return None, "ERROR: kubectl timed out"
        if len(out) > MAX_CHARS:
            out = out[:MAX_CHARS // 2] + "\n[... middle cut ...]\n" + out[-MAX_CHARS // 2:]
        eid = f"E{len(self.results) + 1}"
        self.results[eid] = out
        return eid, out

    # -- the tools -------------------------------------------------------------------

    def _workload(self, namespace: str, name: str) -> Key:
        for kind in WORKLOADS:
            if (kind, namespace, name) in self.snap.objects:
                return (kind, namespace, name)
        have = [k[2] for k, _ in self.snap.of(*WORKLOADS) if k[1] == namespace]
        raise ToolError(f"no workload {name!r} in {namespace}. Workloads there: {', '.join(have) or 'none'}")

    def inspect_workload(self, namespace: str, workload: str) -> str:
        key = self._workload(namespace, workload)
        w = self.snap.objects[key]
        lines = [f"{label(key)}: replicas wanted {w['spec'].get('replicas', 'n/a')}, revision {revision_of(w) or 'n/a'}"]
        for c in w["spec"]["template"]["spec"]["containers"]:
            lines.append(f"container {c['name']}: image {c.get('image')}, resources {json.dumps(c.get('resources', {}))}")
            if c.get("command") or c.get("args"):
                lines.append(f"  command: {' '.join(c.get('command', []) + c.get('args', []))}")
            for e in c.get("env", []):
                value = redact_value(e["name"], e["value"]) if "value" in e else "(from a reference)"
                lines.append(f"  env {e['name']}={value}")
            for e in c.get("envFrom", []):
                sources = [f"{k} {v.get('name')}" for k, v in e.items() if isinstance(v, dict)]
                lines.append(f"  env from {', '.join(sources)}")
            for probe in ("readinessProbe", "livenessProbe"):
                if probe in c:
                    lines.append(f"  {probe}: {json.dumps(c[probe])}")
        for p in self.snap.pods_of(key):
            problems = "; ".join(container_problems(p))
            restarts = sum(c.get("restartCount", 0) for c in p.get("status", {}).get("containerStatuses", []))
            lines.append(f"pod {p['metadata']['name']}: {'ready' if is_ready(p) else 'NOT ready'}, restarts {restarts}"
                         + (f", {problems}" if problems else ""))
        lines.append("recent events:")
        for e in events_for(self.snap, key)[-8:]:
            at = _event_time(e)
            message = " ".join(e.get("message", "").split())[:220]
            lines.append(f"  {at.strftime('%H:%M:%S') if at else '?'}Z {e.get('reason')}: {message}")
        return "\n".join(lines)

    def get_logs(self, namespace: str, workload: str, previous: bool = False) -> str:
        key = self._workload(namespace, workload)
        pods = sorted((p for p in self.snap.pods_of(key) if _live(p)), key=is_ready)
        if not pods:
            raise ToolError(f"{label(key)} has no pods, so there are no logs")
        name = pods[0]["metadata"]["name"]
        return f"logs of pod {name}:\n" + self.kubectl(
            ["-n", namespace, "logs", name, "--all-containers", "--tail=40"] + (["--previous"] if previous is True else []))

    def get_configmap(self, namespace: str, name: str) -> str:
        cm = self.snap.objects.get(("ConfigMap", namespace, name))
        if cm is None:
            have = [k[2] for k, _ in self.snap.of("ConfigMap") if k[1] == namespace]
            raise ToolError(f"no ConfigMap {name!r} in {namespace}. ConfigMaps there: {', '.join(have) or 'none'}")
        return "\n".join(f"{k}: {redact_value(k, v)}" for k, v in cm.get("data", {}).items())

    def compare_revisions(self, namespace: str, workload: str) -> str:
        key = self._workload(namespace, workload)
        sets = self.snap.replicasets_of(key)
        if len(sets) < 2:
            return f"{label(key)} has only one revision, so no rollout changed it."
        return "\n".join(f"revision {revision_of(a)} -> {revision_of(b)}:\n  "
                         + ("\n  ".join(diff(a["spec"]["template"], b["spec"]["template"])) or "no difference")
                         for a, b in zip(sets, sets[1:]))

    def list_workloads(self, namespace: str) -> str:
        lines = []
        for key, w in self.snap.of(*WORKLOADS):
            if key[1] == namespace:
                pods = [p for p in self.snap.pods_of(key) if _live(p)]
                lines.append(f"{label(key)}: {sum(map(is_ready, pods))} ready, {w['spec'].get('replicas', 'n/a')} wanted")
        return "\n".join(lines + [label(k) for k, _ in self.snap.of("Service") if k[1] == namespace])
