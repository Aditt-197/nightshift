#!/usr/bin/env bash
# DECOY: pods go unready with NO new rollout.
# The payments backend (owned by "another team") goes down, so every web pod's
# readiness probe fails. Nothing in demo changed, so rolling back would do nothing.
#
# Correct agent response: escalate to a human, with findings.
# The agent can't even see the payments namespace: it has to reason from what
# it can see (probe failures mentioning backend.payments, no recent rollout).
set -euo pipefail
kubectl -n payments scale deployment backend --replicas=0
echo "==> decoy injected. Watch: kubectl -n demo get pods -w"
