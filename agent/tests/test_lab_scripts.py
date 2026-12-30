"""The lab scripts delete namespaces, so they must never use whatever cluster kubectl points at."""
import os
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[2] / "lab" / "scripts"
FAKE = """#!/usr/bin/env bash
echo "$1 $2 $3" >> "$CALLS"
case "$*" in *jsonpath*reason*) echo OOMKilled;; *jsonpath*message*) echo backend.payment.svc;; esac
"""


@pytest.mark.parametrize("script", sorted(p.name for p in SCRIPTS.glob("[!_]*.sh") if p.name != "down.sh"))
def test_every_kubectl_call_is_pinned_to_the_lab(script, tmp_path):
    for name, body in {"kubectl": FAKE, "kind": "#!/bin/sh\necho nightshift\n"}.items():
        (tmp_path / name).write_text(body)
        (tmp_path / name).chmod(0o755)
    calls = tmp_path / "calls"
    env = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "CALLS": str(calls)}
    env.pop("NIGHTSHIFT_LAB_CONTEXT", None)
    args = [str(tmp_path / "out.kubeconfig")] if script == "agent-kubeconfig.sh" else []
    subprocess.run([str(SCRIPTS / script), *args], env=env, capture_output=True, timeout=30)
    lines = calls.read_text().splitlines()
    assert lines and all(line.startswith("--context kind-nightshift ") for line in lines)


def test_eval_harness_is_pinned_too():
    source = (SCRIPTS.parents[1] / "agent" / "nightshift" / "evaluate.py").read_text()
    assert 'sh("kubectl"' not in source and '"--context"' in source
