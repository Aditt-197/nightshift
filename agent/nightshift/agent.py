"""The investigation loop.

    ticket -> model picks a tool -> we run it -> output goes back to the model
           -> ... repeat ... -> model calls submit_verdict -> done

The model's final answer is itself a tool call (submit_verdict) with a fixed
schema, so we get structured data back instead of prose we'd have to parse.

Safety default: if anything goes wrong (step limit, model never answers, invalid
verdict), the result is ESCALATE. The agent only proposes a rollback when it
explicitly concludes one, with evidence.
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Literal

from openai import APIError, OpenAI
from pydantic import BaseModel, ValidationError, model_validator

from .audit import AuditLog
from .tickets import Ticket
from .tools import Toolbox

SYSTEM_PROMPT = """\
You are nightshift, a first-line on-call engineer for a Kubernetes cluster.
You investigate one ticket at a time, using only the read-only tools you are given.
You can only see the namespace "{namespace}". Other namespaces exist but are hidden from you.

Your job is to reach one of two verdicts:
- rollback: a recent rollout of a deployment introduced the problem, and an earlier
  revision of that same deployment was healthy. Rolling back would fix it.
- escalate: anything else. Including: the cause is outside this namespace, nothing
  changed recently, the evidence is unclear, or a rollback would not fix it.

Rules:
- Investigate before deciding. Look at pods, the deployment's status and rollout
  history, and pod details or events for the unhealthy pods.
- Base every claim on tool output. Quote the specific evidence.
- A rollback is only correct if the unhealthy pods belong to the newest revision
  and the previous revision's pods were healthy. If the current revision itself
  was healthy before and then became unhealthy with no new rollout, a rollback
  cannot help.
- When unsure, escalate. A wrong rollback is worse than waking a human.
- Finish by calling submit_verdict exactly once.
"""

VERDICT_TOOL = {"type": "function", "function": {
    "name": "submit_verdict",
    "description": "Submit your final verdict. Call this exactly once, when you have enough evidence.",
    "parameters": {
        "type": "object",
        "properties": {
            "decision": {"type": "string", "enum": ["rollback", "escalate"]},
            "deployment": {"type": "string", "description": "The affected deployment, e.g. web"},
            "rollback_to_revision": {"type": "integer",
                                     "description": "Required for rollback: the last healthy revision number"},
            "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
            "summary": {"type": "string", "description": "One or two sentences for the human reading the ticket"},
            "evidence": {"type": "array", "items": {"type": "string"},
                         "description": "Specific observations from tool output, each a short single line "
                                        "(quote the key part, not whole tables)"},
        },
        "required": ["decision", "confidence", "summary", "evidence"],
    },
}}


class Verdict(BaseModel):
    decision: Literal["rollback", "escalate"]
    deployment: str | None = None
    rollback_to_revision: int | None = None
    confidence: Literal["low", "medium", "high"]
    summary: str
    evidence: list[str]
    forced: bool = False   # True when the agent didn't decide and we escalated by default

    @model_validator(mode="after")
    def rollback_needs_target(self):
        if self.decision == "rollback" and (not self.deployment or not self.rollback_to_revision):
            raise ValueError("a rollback verdict needs both deployment and rollback_to_revision")
        if self.decision == "escalate":
            self.rollback_to_revision = None   # models sometimes fill it in anyway; it means nothing here
        return self

    @classmethod
    def forced_escalation(cls, reason: str) -> "Verdict":
        return cls(decision="escalate", confidence="low", summary=f"Agent could not reach a verdict: {reason}",
                   evidence=[], forced=True)


@dataclass
class RecoveredCall:
    """A tool call the model wrote as text instead of as a structured call."""
    id: str
    name: str
    arguments: str

    @property
    def function(self):
        return SimpleNamespace(name=self.name, arguments=self.arguments)

    def model_dump(self):
        return {"id": self.id, "type": "function", "function": {"name": self.name, "arguments": self.arguments}}


_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def recover_text_tool_call(content: str | None, tool_names: set[str]) -> RecoveredCall | None:
    """Small models sometimes write a tool call into their reply text instead of emitting a
    structured call (often when the arguments are long or contain odd characters, which can
    trip up the server's tool-call parser). Recover the two shapes seen in practice:

        <tool_call>{"name": "submit_verdict", "arguments": {...}}</tool_call>   (Qwen's native format)
        submit_verdict {...}   or   submit_verdict({...})
    """
    if not content:
        return None
    text = _THINK_RE.sub("", content)
    decoder = json.JSONDecoder()
    for m in re.finditer(r"\{", text):
        try:
            obj, _ = decoder.raw_decode(text, m.start())
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        if obj.get("name") in tool_names and isinstance(obj.get("arguments"), (dict, str)):
            args = obj["arguments"]
            return RecoveredCall("recovered_0", obj["name"], args if isinstance(args, str) else json.dumps(args))
        before = text[:m.start()].rstrip().rstrip("(").rstrip()
        name = re.search(r"([A-Za-z_]+)$", before)
        if name and name.group(1) in tool_names:
            return RecoveredCall("recovered_0", name.group(1), json.dumps(obj))
    return None


def investigate(ticket: Ticket, client: OpenAI, model: str, toolbox: Toolbox,
                audit: AuditLog, max_steps: int = 12, max_nudges: int = 2) -> Verdict:
    messages: list[dict] = [
        {"role": "system", "content": SYSTEM_PROMPT.format(namespace=toolbox.namespace)},
        {"role": "user", "content": f"Ticket {ticket.id}: {ticket.title}\n\n{ticket.description}"
                                    + (f"\n\nService named in ticket: {ticket.service}" if ticket.service else "")},
    ]
    tools = toolbox.schemas() + [VERDICT_TOOL]
    audit.write("start", ticket=ticket.model_dump(), model=model, tools=[t["function"]["name"] for t in tools])
    nudges = 0
    seen_calls: set[tuple[str, str]] = set()

    for step in range(1, max_steps + 1):
        # Budget awareness: small models will happily investigate forever.
        # Near the end we say so, and on the last step submit_verdict is the only tool offered.
        remaining = max_steps - step + 1
        step_tools = tools
        if remaining == 1:
            step_tools = [VERDICT_TOOL]
            messages.append({"role": "user", "content": "This is your last step. Call submit_verdict now, "
                             "based on the evidence you have. If unsure, escalate."})
        elif remaining == 3:
            messages.append({"role": "user", "content": "You have 3 steps left. Wrap up and call submit_verdict soon."})

        t0 = time.perf_counter()
        try:
            resp = client.chat.completions.create(model=model, messages=messages, tools=step_tools, temperature=0)
        except APIError as e:
            # The model server is down, overloaded or timed out. That's an outage, not a
            # decision: fail safe to escalation, and say why in the audit log.
            audit.write("model_error", step=step, error=f"{type(e).__name__}: {e}",
                        latency_s=round(time.perf_counter() - t0, 3))
            verdict = Verdict.forced_escalation(f"model unavailable ({type(e).__name__})")
            audit.write("verdict", **verdict.model_dump())
            return verdict
        latency = time.perf_counter() - t0
        msg = resp.choices[0].message
        usage = resp.usage.model_dump() if resp.usage else None
        audit.write("model_call", step=step, latency_s=round(latency, 3), usage=usage,
                    content=msg.content, tool_calls=[(c.function.name, c.function.arguments) for c in msg.tool_calls or []])

        calls = list(msg.tool_calls or [])
        if not calls:
            recovered = recover_text_tool_call(msg.content, {t["function"]["name"] for t in step_tools})
            if recovered:
                audit.write("recovered_tool_call", step=step, tool=recovered.name, arguments=recovered.arguments)
                calls = [recovered]

        if not calls:
            # Small models sometimes answer in prose. Nudge them back to the tools.
            nudges += 1
            if nudges > max_nudges:
                break
            messages.append({"role": "assistant", "content": msg.content or ""})
            messages.append({"role": "user", "content": "Use the tools to investigate, then call submit_verdict."})
            continue

        messages.append({"role": "assistant", "content": "" if not msg.tool_calls else (msg.content or ""),
                         "tool_calls": [c.model_dump() for c in calls]})

        for call in calls:
            name = call.function.name
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = None

            if name == "submit_verdict":
                try:
                    verdict = Verdict.model_validate(args or {})
                except ValidationError as e:
                    result = f"ERROR: invalid verdict, fix and resubmit: {e.errors()[0]['msg']}"
                    audit.write("verdict_rejected", args=args, error=result)
                else:
                    audit.write("verdict", **verdict.model_dump())
                    return verdict
            elif args is None:
                result = "ERROR: arguments were not valid JSON"
            elif (name, json.dumps(args, sort_keys=True)) in seen_calls:
                # Repeating a read-only call returns the same answer; don't waste a step or context on it.
                result = ("You already called this tool with the same arguments; the result above still applies. "
                          "Use a different tool, or call submit_verdict.")
                audit.write("duplicate_call", step=step, tool=name, args=args)
            else:
                seen_calls.add((name, json.dumps(args, sort_keys=True)))
                t0 = time.perf_counter()
                result = toolbox.call(name, args)
                audit.write("tool_call", step=step, tool=name, args=args,
                            duration_s=round(time.perf_counter() - t0, 3), output=result)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})

    verdict = Verdict.forced_escalation(f"no valid verdict within {max_steps} steps")
    audit.write("verdict", **verdict.model_dump())
    return verdict
