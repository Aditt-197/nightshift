from nightshift.tools import Toolbox


def make_toolbox():
    seen = []
    tb = Toolbox(lambda args: seen.append(args) or "ok", "demo")
    return tb, seen


def test_namespace_is_fixed_not_chosen_by_model():
    tb, seen = make_toolbox()
    tb.call("list_pods", {"namespace": "kube-system"})   # extra arg is ignored
    assert seen == [["-n", "demo", "get", "pods", "-o", "wide"]]


def test_rejects_injection_in_names():
    tb, seen = make_toolbox()
    for bad in ["web; rm -rf /", "--all-namespaces", "web --kubeconfig=/etc/x", "../secrets", "", None, 42]:
        out = tb.call("describe_pod", {"pod": bad})
        assert out.startswith("ERROR"), bad
    assert seen == []


def test_unknown_tool_is_an_error_not_a_crash():
    tb, _ = make_toolbox()
    assert "unknown tool" in tb.call("delete_pod", {"pod": "web-1"})


def test_previous_logs_flag_only_when_true():
    tb, seen = make_toolbox()
    tb.call("get_pod_logs", {"pod": "web-abc"})
    tb.call("get_pod_logs", {"pod": "web-abc", "previous": "true"})   # string, not bool: ignored
    tb.call("get_pod_logs", {"pod": "web-abc", "previous": True})
    assert ["--previous" in s for s in seen] == [False, False, True]


def test_long_output_keeps_the_end():
    tb = Toolbox(lambda args: "old\n" * 5000 + "NEWEST LINE", "demo")
    out = tb.call("get_events", {})
    assert out.endswith("NEWEST LINE") and "truncated" in out
