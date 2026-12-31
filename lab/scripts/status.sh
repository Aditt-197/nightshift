#!/usr/bin/env bash
# Quick look at the lab: the same evidence the agent will look at.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
echo "--- pods (demo)";            kubectl -n demo get pods -o wide
echo; echo "--- rollout history";   kubectl -n demo rollout history deploy/web
echo; echo "--- deployment conditions"
kubectl -n demo get deploy web -o jsonpath='{range .status.conditions[*]}{.type}={.status} {.reason}: {.message}{"\n"}{end}'
echo; echo "--- recent events (demo)"; kubectl -n demo get events --sort-by=.lastTimestamp | tail -n 10
echo; echo "--- payments backend";    kubectl -n payments get deploy backend
