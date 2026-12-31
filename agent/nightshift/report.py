"""The diagnosis report: what the agent hands to a person.

The model fills in a form. This module checks the form against the facts before
anyone sees it, and writes the parts that must not be guessed:

  - evidence      the model cites ids; the text shown is ours, not the model's
  - root cause    must name an object that really exists
  - commands      the model picks an action type and a target; we write the command
  - who and risk  come from a fixed table per action type
"""
from __future__ import annotations

import json
import re
import shlex
from typing import Literal

from pydantic import BaseModel, ValidationError

from .facts import Facts, Key, Snapshot, label, revision_of
from .redact import MASK, redact, redact_value

# Pick the label by what has to change to fix it. The model sees these definitions:
# without them, "someone lowered a limit" fits both memory_limit and bad_config.
CATEGORIES = {
    "scaled_down": "a workload was scaled to too few replicas",
    "memory_limit": "a container's memory limit is too low for what it needs, including when someone lowered it",
    "bad_config": "a wrong value in a ConfigMap, env var or argument (not a resource limit, replica count or image)",
    "service_routing": "a Service sends traffic to the wrong pods or port, because of its own selector or ports",
    "bad_image": "the image is wrong, missing or can't be pulled",
    "app_crash": "the application itself fails, with correct configuration and enough resources",
    "network_policy": "a NetworkPolicy blocks traffic that should be allowed",
    "quota": "a namespace quota stops pods from being created",
    "storage": "a volume is missing, stuck or full",
    "node": "a node is down or short of resources",
    "dependency_outside_view": "the evidence points to something in a namespace you can't read",
    "unknown": "the evidence doesn't show a cause",
}

# type -> (who can do it, risk). "level 2" is the approved-fix permission level.
ACTION_TYPES = {
    "scale_workload": ("Nightshift at level 2, or a person", "Low, easy to reverse"),
    "rollback_workload": ("Nightshift at level 2, or a person", "Low, easy to reverse"),
    "restart_workload": ("Nightshift at level 2, or a person", "Low, pods are replaced"),
    "set_memory_limit": ("A person", "Low, pods are replaced"),
    "edit_configmap": ("A person", "Medium, affects every pod that reads it"),
    "other": ("A person", "Not assessed"),
}

REPORT_TOOL = {"type": "function", "function": {
    "name": "submit_report",
    "description": "Submit the final diagnosis. Call once, when the evidence supports a root cause.",
    "parameters": {"type": "object", "properties": {
        "root_cause_object": {"type": "string", "description":
                              "The one object where the problem started, written exactly as in the facts, "
                              "e.g. \"Deployment shop/cart\". Not the object that shows the symptom, unless they are the same."},
        "root_cause_category": {"type": "string", "enum": list(CATEGORIES), "description":
                                "; ".join(f"{k}: {v}" for k, v in CATEGORIES.items())},
        "root_cause": {"type": "string", "description": "One or two plain sentences: what is wrong and what caused it."},
        "causal_chain": {"type": "array", "items": {"type": "string"},
                         "description": "Short steps from the root cause to the symptom in the ticket."},
        "evidence": {"type": "array", "description": "What proves it.", "items": {"type": "object", "properties": {
            "id": {"type": "string", "description": "Id of a fact (F1, L2, C3) or of a tool result (E1)."},
            "quote": {"type": "string", "description": "Only for E ids: words copied exactly from that result."}},
            "required": ["id"]}},
        "ruled_out": {"type": "array", "description": "Other causes you considered.", "items": {
            "type": "object", "properties": {
                "cause": {"type": "string"},
                "why_not": {"type": "string", "description": "Why it doesn't fit"},
                "evidence_id": {"type": "string", "description": "Id of the fact or tool result that shows this"}},
            "required": ["cause", "why_not"]}},
        "confidence": {"type": "string", "enum": ["low", "medium", "high"]},
        "actions": {"type": "array", "description":
                    "Best first. At least one fix_now, then one prevent_repeat if something could stop this happening again.",
                    "items": {
            "type": "object", "properties": {
                "purpose": {"type": "string", "enum": ["fix_now", "prevent_repeat"]},
                "type": {"type": "string", "enum": list(ACTION_TYPES), "description":
                         "Use other for a change to anything else, such as a Service, NetworkPolicy, ResourceQuota or "
                         "resource request, and say in the title what to change. edit_configmap is only for ConfigMaps."},
                "target": {"type": "string", "description": "The object to change, written like root_cause_object."},
                "value": {"type": "string", "description":
                          "scale_workload: number of replicas. rollback_workload: revision number. "
                          "set_memory_limit: e.g. 256Mi. edit_configmap: KEY=new value. Otherwise leave out."},
                "title": {"type": "string", "description": "What to do, in one short sentence."},
                "why": {"type": "string"}},
            "required": ["purpose", "type", "target", "title", "why"]}},
    }, "required": ["root_cause_object", "root_cause_category", "root_cause", "causal_chain", "evidence",
                    "ruled_out", "confidence", "actions"]}}}


class Evidence(BaseModel):
    id: str
    text: str


class Action(BaseModel):
    purpose: Literal["fix_now", "prevent_repeat"]
    type: str
    target: str
    value: str | None = None
    title: str
    why: str
    who: str = ""
    risk: str = ""
    command: str | None = None
    check: str | None = None


class Report(BaseModel):
    ticket: str
    status: Literal["diagnosed", "inconclusive"]
    root_cause_object: str | None = None
    root_cause_category: str = "unknown"
    root_cause: str
    causal_chain: list[str] = []
    evidence: list[Evidence] = []
    ruled_out: list[str] = []
    confidence: Literal["low", "medium", "high"] = "low"
    actions: list[Action] = []
    could_not_see: list[str] = []
    model: str = ""

    @classmethod
    def inconclusive(cls, ticket: str, reason: str, facts: Facts, model: str) -> "Report":
        """The fail-safe. Even with no diagnosis, the person gets what the scan found."""
        return cls(ticket=ticket, status="inconclusive", root_cause=f"No diagnosis: {reason}", model=model,
                   evidence=[Evidence(id=f.id, text=f.text) for f in facts.findings], could_not_see=facts.blind_spots)


class _Form(BaseModel):
    """What the model may send. Extra fields (such as its own command) are dropped."""
    class EvidenceRef(BaseModel):
        id: str
        quote: str | None = None
    root_cause_object: str
    root_cause_category: Literal[tuple(CATEGORIES)]  # type: ignore[valid-type]
    root_cause: str
    causal_chain: list[str]
    evidence: list[EvidenceRef]
    ruled_out: list[dict | str] = []
    confidence: Literal["low", "medium", "high"]
    actions: list[dict]


def _squash(text: str) -> str:
    return " ".join(text.split()).lower()


def _ruled_out(item: dict | str, known: set[str]) -> str:
    """A ruled-out cause never blocks a report, but one with nothing behind it is labelled as such."""
    if isinstance(item, str):
        item = {"cause": item}
    text = redact(": ".join(str(item[k]) for k in ("cause", "why_not") if item.get(k)))
    rid = str(item.get("evidence_id") or "").strip("[] ")
    return f"{text} [{rid}]" if rid in known else f"{text} (model's opinion, no evidence cited)"


def find_object(snap: Snapshot, text: str) -> Key | None:
    m = re.fullmatch(r"\s*(\w+)[\s/]+(?:([\w.-]+)/)?([\w.-]+)\s*", text or "")
    if not m:
        return None
    wanted = (m[1].lower(), m[2] or "", m[3])
    return next((k for k in snap.objects if (k[0].lower(), k[1], k[2]) == wanted), None)


def build_action(raw: dict, snap: Snapshot, symptom: Key | None) -> Action:
    """Check one proposed action and write its command. Raises ValueError with a reason the model can act on."""
    try:
        a = Action.model_validate({**{k: raw.get(k) for k in ("purpose", "type", "target", "title", "why")},
                                   "value": None if raw.get("value") in (None, "") else str(raw["value"])})
    except ValidationError as e:
        raise ValueError(f"{e.errors()[0]['loc'][0]}: {e.errors()[0]['msg']}") from e
    if a.type not in ACTION_TYPES:
        raise ValueError(f"unknown action type {a.type!r}")
    a.who, a.risk = ACTION_TYPES[a.type]
    a.title, a.why = redact(a.title), redact(a.why)
    if a.type == "edit_configmap" and not re.match(r"\s*ConfigMap\b", a.target, re.I) and find_object(snap, a.target):
        # "Change this Service's selector" filed under the wrong type is still good advice. We have no
        # safe command for it, so it becomes written advice instead of going back to the model.
        a.type, (a.who, a.risk) = "other", ACTION_TYPES["other"]
    if a.type == "other":
        a.value = redact(a.value) if a.value else None
        return a

    key = find_object(snap, a.target)
    if key is None:
        raise ValueError(f"target {a.target!r} is not an object in the facts")
    kind, ns, name = key
    obj, value = snap.objects[key], a.value or ""
    needs = {"edit_configmap": ("ConfigMap",), "rollback_workload": ("Deployment",),
             "scale_workload": ("Deployment", "StatefulSet")}.get(a.type, ("Deployment", "StatefulSet", "DaemonSet"))
    if kind not in needs:
        raise ValueError(f"{a.type} needs a {' or '.join(needs)} as target, not {label(key)}")
    ref, a.target = f"{kind.lower()}/{name}", label(key)

    if a.type == "scale_workload":
        if not re.fullmatch(r"\d{1,3}", value):
            raise ValueError("scale_workload needs value = the number of replicas")
        if int(value) == obj["spec"].get("replicas", 1):
            raise ValueError(f"{label(key)} already has {value} replicas, so that changes nothing")
        cmd = ["scale", ref, f"--replicas={value}"]
    elif a.type == "rollback_workload":
        current = revision_of(obj)
        have = [r for r in map(revision_of, snap.replicasets_of(key)) if r != current]
        if not have:
            raise ValueError(f"{label(key)} has no earlier revision to roll back to")
        if not value.isdigit() or int(value) not in have:
            raise ValueError(f"rollback_workload needs value = one of the earlier revisions {have}")
        cmd = ["rollout", "undo", ref, f"--to-revision={value}"]
    elif a.type == "restart_workload":
        cmd = ["rollout", "restart", ref]
    elif a.type == "set_memory_limit":
        if not re.fullmatch(r"\d+(Ki|Mi|Gi)", value):
            raise ValueError("set_memory_limit needs value like 256Mi")
        now = {c.get("resources", {}).get("limits", {}).get("memory") for c in obj["spec"]["template"]["spec"]["containers"]}
        if now == {value}:
            raise ValueError(f"the memory limit of {label(key)} is already {value}, so that changes nothing")
        cmd = ["set", "resources", ref, f"--limits=memory={value}"]
    else:
        k, eq, v = value.partition("=")
        if not eq or k not in obj.get("data", {}):
            raise ValueError(f"edit_configmap needs value = KEY=new value, with KEY one of {sorted(obj.get('data', {}))}")
        if "\n" in v and "\n" not in obj["data"][k]:
            raise ValueError(f"{k} is a single-line value. Change one KEY per action")
        if re.fullmatch(r"\d+", obj["data"][k]) and not re.fullmatch(r"\d+", v):
            raise ValueError(f"{k} is a plain number now ({obj['data'][k]}), so the new value must be one too")
        if obj["data"][k] == v:
            raise ValueError(f"{k} already has that value, so that changes nothing")
        if redact_value(k, v) != v:         # never print a secret into a command
            a.value = f"{k}={MASK}"
            return a
        cmd = ["patch", "configmap", name, "--type=merge", "-p", json.dumps({"data": {k: v}})]
    a.command = shlex.join(["kubectl", "-n", ns, *cmd])
    if a.type == "edit_configmap":          # pods read env vars from a ConfigMap only when they start
        users = sorted({k for k, w in snap.of("Deployment", "StatefulSet", "DaemonSet")
                        if k[1] == ns and f'"{name}"' in json.dumps(w["spec"]["template"]["spec"])})
        a.command += "".join(f"\nkubectl -n {ns} rollout restart {u[0].lower()}/{u[2]}" for u in users)
    if a.purpose == "fix_now":
        watch = symptom or key
        if watch[0] in ("Deployment", "StatefulSet", "DaemonSet"):
            a.check = f"kubectl -n {watch[1]} rollout status {watch[0].lower()}/{watch[2]} --timeout=120s"
    return a


def check_report(args: dict, ticket: str, snap: Snapshot, facts: Facts, tool_results: dict[str, str],
                 symptom: Key | None, model: str, salvage: bool = False) -> tuple[Report | None, list[str]]:
    """Validate the model's form. Returns (report, problems).

    Normally any problem means no report, and the problems go back to the model to fix.
    With salvage=True (it's out of steps), unsupported evidence and bad actions are
    dropped instead, as long as the root cause and some evidence still stand.
    """
    try:
        form = _Form.model_validate(args)
    except ValidationError as e:
        return None, [f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:4]]
    problems: list[str] = []
    root = find_object(snap, form.root_cause_object)
    fatal = False
    if root is None and form.root_cause_category not in ("unknown", "dependency_outside_view"):
        problems.append(f"root_cause_object {form.root_cause_object!r} is not an object in the facts. "
                        "Write it like \"Deployment namespace/name\".")
        fatal = True

    known, evidence = facts.by_id(), []
    for ref in form.evidence:
        rid, quote = ref.id.strip("[] "), ref.quote or ""
        if any(e.id == rid and e.text == known.get(rid) for e in evidence):
            continue
        if rid in known:
            evidence.append(Evidence(id=rid, text=known[rid]))
        elif rid not in tool_results:
            problems.append(f"evidence id {rid!r} does not exist")
        elif len(_squash(quote)) < 4 or _squash(quote) not in _squash(tool_results[rid]):
            problems.append(f"evidence {rid}: the quote must be copied exactly from that result")
        else:
            evidence.append(Evidence(id=rid, text=" ".join(quote.split())))
    if not evidence:
        problems.append("cite at least one piece of evidence by its id")
        fatal = True

    actions = []
    for i, raw in enumerate(form.actions, 1):
        try:
            actions.append(build_action(raw, snap, symptom))
        except ValueError as e:
            problems.append(f"action {i}: {e}")
    if not any(a.purpose == "fix_now" for a in actions):
        problems.append("include at least one action with purpose fix_now")
    if fatal or (problems and not salvage):
        return None, problems
    unknown = form.root_cause_category == "unknown"
    return Report(
        ticket=ticket, status="inconclusive" if unknown else "diagnosed", model=model,
        root_cause_object=label(root) if root else form.root_cause_object, root_cause_category=form.root_cause_category,
        root_cause=redact(form.root_cause), causal_chain=[redact(s) for s in form.causal_chain], evidence=evidence,
        ruled_out=[_ruled_out(x, {*known, *tool_results}) for x in form.ruled_out], confidence="low" if problems else form.confidence,
        actions=sorted(actions, key=lambda a: a.purpose != "fix_now"), could_not_see=facts.blind_spots), problems


def render(r: Report) -> str:
    out = ["", f"ROOT CAUSE  ({r.confidence} confidence)" if r.status == "diagnosed" else "INCONCLUSIVE", f"  {r.root_cause}"]
    if r.root_cause_object:
        out.append(f"  Started at: {r.root_cause_object} [{r.root_cause_category}]")
    if r.causal_chain:
        out += ["", "HOW IT HAPPENED", *(f"  {i}. {s}" for i, s in enumerate(r.causal_chain, 1))]
    if r.actions:
        out += ["", "ACTION ITEMS  (before running one, check `kubectl config current-context`)"]
        for i, a in enumerate(r.actions, 1):
            out += [f"  {i}. {a.title}  ({'fixes it now' if a.purpose == 'fix_now' else 'prevents a repeat'})",
                    f"     Why:  {a.why}", f"     Who:  {a.who}", f"     Risk: {a.risk}"]
            out += [f"     Set:  {a.value}"] if a.type == "other" and a.value else []
            out += [f"     {'Run:  ' if n == 0 else '      '}{line}" for n, line in enumerate((a.command or "").splitlines())]
            out += [f"     Check: {a.check}"] if a.check else []
    out += ["", "EVIDENCE", *(f"  [{e.id}] {e.text}" for e in r.evidence)]
    if r.ruled_out:
        out += ["", "RULED OUT", *(f"  - {s}" for s in r.ruled_out)]
    out += ["", "COULD NOT SEE", *(f"  - {s}" for s in r.could_not_see or ["nothing was denied"])]
    return "\n".join(out)
