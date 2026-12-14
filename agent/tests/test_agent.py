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


ROLLBACK_ARGS = {"decision": "rollback", "deployment": "web", "rollback_to_revision": 1, "confidence": "high",
                 "summary": "rev 2 has a bad image", "evidence": ["web-86f5 rev 2 image nginx:1.27.9-alpinee {not found}"]}


def test_verdict_written_as_text_is_recovered(tmp_path):
    # The exact shape seen from qwen3:8b on Ollama: "submit_verdict {json}" in the reply text.
    v, events, _ = run(["submit_verdict " + json.dumps(ROLLBACK_ARGS)], tmp_path)
    assert v.decision == "rollback" and v.rollback_to_revision == 1 and not v.forced
    assert "recovered_tool_call" in events


def test_qwen_native_tool_call_tags_with_thinking_are_recovered(tmp_path):
    text = ("<think>Rev 2 {the new one} is broken, so roll back.</think>\n<tool_call>\n"
            + json.dumps({"name": "submit_verdict", "arguments": ROLLBACK_ARGS}) + "\n</tool_call>")
    v, _, _ = run([text], tmp_path)
    assert v.decision == "rollback" and not v.forced


def test_recovered_read_tool_runs_too(tmp_path):
    v, events, _ = run(['get_rollout_history({"deployment": "web"})',
                        [C("submit_verdict", {"decision": "escalate", "confidence": "low", "summary": "s",
                                              "evidence": []})]], tmp_path)
    assert events.count("tool_call") == 1


def test_json_that_is_not_a_tool_call_still_nudges(tmp_path):
    v, events, _ = run(['The status is {"ready": 3}', "hmm", "hmm"], tmp_path)
    assert v.forced and "recovered_tool_call" not in events


def test_model_outage_fails_safe_to_escalation(tmp_path):
    from openai import APIError

    class FakeTimeout(APIError):
        def __init__(self):
            Exception.__init__(self, "Request timed out.")

    class Down(FakeClient):
        def _create(self, **kwargs):
            raise FakeTimeout()
    client = Down([])
    client.chat.completions.create = client._create
    tb = Toolbox(lambda args: "x", "demo")
    audit = AuditLog(tmp_path, "T")
    v = investigate(TICKET, client, "fake", tb, audit)
    events = [json.loads(l)["event"] for l in audit.path.read_text().splitlines()]
    assert v.decision == "escalate" and v.forced and "model unavailable" in v.summary
    assert events == ["start", "model_error", "verdict"]


def test_escalate_drops_meaningless_revision():
    from nightshift.agent import Verdict
    v = Verdict(decision="escalate", rollback_to_revision=1, confidence="low", summary="s", evidence=[])
    assert v.rollback_to_revision is None
