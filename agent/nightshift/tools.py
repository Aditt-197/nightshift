"""Read-only tools the model can call.

Design rules:
- The model never writes a kubectl command. It picks a tool by name and fills in
  arguments; we build the command ourselves from a fixed template.
- Every argument is validated (Kubernetes names only), so nothing can be
  smuggled in as extra flags.
- The namespace is fixed by config, not chosen by the model.
- kubectl runs with the agent's own kubeconfig, so RBAC is the final backstop:
  even a bug here can't read Secrets or touch another namespace.
- Output is truncated: long logs would blow the model's context window (and
  later, your GPU's KV cache).
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

MAX_OUTPUT_CHARS = 6000
NAME_RE = re.compile(r"^[a-z0-9]([-a-z0-9.]{0,251}[a-z0-9])?$")  # DNS-1123 name

Runner = Callable[[list[str]], str]


class ToolError(Exception):
    pass


def kubectl_runner(kubeconfig: Path) -> Runner:
    """Runs kubectl as the agent. Returns stdout, or stderr if the command failed."""

    def run(args: list[str]) -> str:
        if not kubeconfig.is_file():
            raise ToolError(f"agent kubeconfig not found at {kubeconfig}; run `make agent-kubeconfig`")
        proc = subprocess.run(
            ["kubectl", "--kubeconfig", str(kubeconfig), *args],
            capture_output=True, text=True, timeout=30,
        )
        return proc.stdout if proc.returncode == 0 else f"ERROR (exit {proc.returncode}): {proc.stderr}"

    return run


def _name(value: object, what: str) -> str:
    if not isinstance(value, str) or not NAME_RE.match(value):
        raise ToolError(f"invalid {what}: {value!r}")
    return value


def _truncate(text: str) -> str:
    if len(text) <= MAX_OUTPUT_CHARS:
        return text
    # Keep the end: for logs and events, the most recent lines matter most.
    return f"[...truncated {len(text) - MAX_OUTPUT_CHARS} chars...]\n" + text[-MAX_OUTPUT_CHARS:]


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    build: Callable[[dict, str], list[str]]   # (args, namespace) -> kubectl args

    def schema(self) -> dict:
        """OpenAI-style tool definition, understood by Ollama, vLLM and LiteLLM alike."""
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters}}


NO_ARGS = {"type": "object", "properties": {}, "additionalProperties": False}


def _deployment_arg(desc: str = "Deployment name, e.g. web") -> dict:
    return {"type": "object", "properties": {"deployment": {"type": "string", "description": desc}},
            "required": ["deployment"], "additionalProperties": False}


READ_ONLY_TOOLS: list[Tool] = [
    Tool(
        "list_pods",
        "List pods in the namespace with status, readiness, restarts and age.",
        NO_ARGS,
        lambda a, ns: ["-n", ns, "get", "pods", "-o", "wide"],
    ),
    Tool(
        "describe_pod",
        "Detailed state of one pod: container states, probe config, and its recent events. "
        "Needs an exact pod name from list_pods.",
        {"type": "object", "properties": {"pod": {"type": "string"}}, "required": ["pod"],
         "additionalProperties": False},
        lambda a, ns: ["-n", ns, "describe", "pod", _name(a.get("pod"), "pod name")],
    ),
    Tool(
        "get_pod_logs",
        "Last 50 log lines of a pod's container (exact name from list_pods). "
        "Use previous=true for the last crashed container.",
        {"type": "object", "properties": {"pod": {"type": "string"}, "previous": {"type": "boolean"}},
         "required": ["pod"], "additionalProperties": False},
        lambda a, ns: ["-n", ns, "logs", _name(a.get("pod"), "pod name"), "--tail=50"]
        + (["--previous"] if a.get("previous") is True else []),
    ),
    Tool(
        "get_events",
        "Recent events in the namespace, oldest first (scheduling, image pulls, probe failures, scaling).",
        NO_ARGS,
        lambda a, ns: ["-n", ns, "get", "events", "--sort-by=.lastTimestamp"],
    ),
    Tool(
        "get_deployment_status",
        "A deployment's replica counts and conditions (Available, Progressing and their reasons).",
        _deployment_arg(),
        lambda a, ns: ["-n", ns, "get", "deployment", _name(a.get("deployment"), "deployment name"), "-o",
                       "jsonpath={'replicas: '}{.status.replicas}{' ready: '}{.status.readyReplicas}"
                       "{' updated: '}{.status.updatedReplicas}{' unavailable: '}{.status.unavailableReplicas}{'\\n'}"
                       "{range .status.conditions[*]}{.type}={.status} {.reason}: {.message}"
                       " (last update {.lastUpdateTime}){'\\n'}{end}"],
    ),
    Tool(
        "get_rollout_history",
        "A deployment's revision history with the change-cause of each revision.",
        _deployment_arg(),
        lambda a, ns: ["-n", ns, "rollout", "history", "deployment/" + _name(a.get("deployment"), "deployment name")],
    ),
    Tool(
        "list_replicasets",
        "ReplicaSets in the namespace with their revision number, image, desired/ready counts and age. "
        "Each rollout creates a new ReplicaSet.",
        NO_ARGS,
        lambda a, ns: ["-n", ns, "get", "replicasets", "-o",
                       "custom-columns=NAME:.metadata.name,REVISION:.metadata.annotations.deployment\\.kubernetes\\.io/revision,"
                       "DESIRED:.spec.replicas,READY:.status.readyReplicas,IMAGE:.spec.template.spec.containers[*].image,"
                       "CREATED:.metadata.creationTimestamp"],
    ),
]


class Toolbox:
    def __init__(self, runner: Runner, namespace: str, tools: list[Tool] = READ_ONLY_TOOLS):
        self.runner = runner
        self.namespace = _name(namespace, "namespace")
        self.tools = {t.name: t for t in tools}

    def schemas(self) -> list[dict]:
        return [t.schema() for t in self.tools.values()]

    def call(self, name: str, args: dict) -> str:
        """Run a tool. Errors come back as text so the model can see them and adjust."""
        tool = self.tools.get(name)
        if tool is None:
            return f"ERROR: unknown tool {name!r}. Available: {', '.join(self.tools)}"
        try:
            return _truncate(self.runner(tool.build(args or {}, self.namespace)))
        except ToolError as e:
            return f"ERROR: {e}"
        except subprocess.TimeoutExpired:
            return "ERROR: kubectl timed out after 30s"
