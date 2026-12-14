import json

from conftest import FakeCall as C, FakeClient

from nightshift.agent import investigate
from nightshift.audit import AuditLog
from nightshift.tickets import Ticket
from nightshift.tools import Toolbox

TICKET = Ticket(id="INC-T", title="web pods not ready", description="alert", service="web")


def run(script, tmp_path, max_steps=12):
    client = FakeClient(script)
    tb = Toolbox(lambda args: f"output of {' '.join(args)}", "demo")
    audit = AuditLog(tmp_path, TICKET.id)
    verdict = investigate(TICKET, client, "fake", tb, audit, max_steps=max_steps)
    events = [json.loads(l)["event"] for l in audit.path.read_text().splitlines()]
    return verdict, events, client


def test_rollback_verdict(tmp_path):
    v, events, _ = run([
        [C("list_pods", {}), C("get_rollout_history", {"deployment": "web"})],
        [C("submit_verdict", {"decision": "rollback", "deployment": "web", "rollback_to_revision": 1,
                              "confidence": "high", "summary": "bad image in rev 2", "evidence": ["ImagePullBackOff"]})],
    ], tmp_path)
    assert v.decision == "rollback" and v.rollback_to_revision == 1 and not v.forced
    assert events == ["start", "model_call", "tool_call", "tool_call", "model_call", "verdict"]


def test_tool_output_is_sent_back_to_model(tmp_path):
    _, _, client = run([[C("list_pods", {})], [C("submit_verdict", {
        "decision": "escalate", "confidence": "medium", "summary": "s", "evidence": []})]], tmp_path)
    last_messages = client.requests[-1]["messages"]
    assert last_messages[-1] == {"role": "tool", "tool_call_id": "call_0",
                                 "content": "output of -n demo get pods -o wide"}


def test_rollback_without_revision_is_rejected_then_corrected(tmp_path):
    v, events, _ = run([
        [C("submit_verdict", {"decision": "rollback", "deployment": "web", "confidence": "high",
                              "summary": "s", "evidence": []})],
        [C("submit_verdict", {"decision": "escalate", "confidence": "low", "summary": "s", "evidence": []})],
    ], tmp_path)
    assert v.decision == "escalate"
    assert "verdict_rejected" in events


def test_model_that_only_talks_is_escalated(tmp_path):
    v, _, _ = run(["I think it's fine", "Really, it's fine", "Still fine"], tmp_path)
    assert v.decision == "escalate" and v.forced


def test_step_limit_escalates(tmp_path):
    v, _, _ = run([[C("list_pods", {})]] * 20, tmp_path, max_steps=3)
    assert v.decision == "escalate" and v.forced


def test_duplicate_calls_are_not_rerun(tmp_path):
    v, events, client = run([
        [C("list_pods", {})], [C("list_pods", {})],
        [C("submit_verdict", {"decision": "escalate", "confidence": "low", "summary": "s", "evidence": []})],
    ], tmp_path)
    assert events.count("tool_call") == 1 and events.count("duplicate_call") == 1


def test_last_step_offers_only_the_verdict_tool(tmp_path):
    v, _, client = run([[C("list_pods", {})], [C("get_events", {})], [C("submit_verdict", {
        "decision": "escalate", "confidence": "low", "summary": "s", "evidence": []})]], tmp_path, max_steps=3)
    assert [t["function"]["name"] for t in client.requests[-1]["tools"]] == ["submit_verdict"]
    assert "last step" in client.requests[-1]["messages"][-1]["content"]
    assert v.decision == "escalate" and not v.forced
