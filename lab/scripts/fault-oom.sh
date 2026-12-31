#!/usr/bin/env bash
# FAULT (deep): out-of-memory kills in a dependency.
# Someone "right-sizes" payments/backend from 256Mi to 32Mi. Its cache no longer fits,
# so it is OOMKilled on every start, and web (in demo) goes unready.
#
# Correct diagnosis: the memory limit on payments/backend is too low since revision 2.
# Symptom and cause are in different namespaces.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
kubectl -n payments patch deployment backend --type strategic -p '{
  "metadata": {"annotations": {"kubernetes.io/change-cause": "right-size memory to save cost (ticket CHG-2031)"}},
  "spec": {"template": {"spec": {"containers": [
    {"name": "backend", "resources": {"limits": {"memory": "32Mi"}}}]}}}
}'
echo "==> memory limit lowered, waiting for an OOM kill (~10-40s)"
for _ in $(seq 60); do
  reasons=$(kubectl -n payments get pods -l app=backend -o \
    jsonpath='{.items[*].status.containerStatuses[*].state.terminated.reason} {.items[*].status.containerStatuses[*].lastState.terminated.reason}')
  [[ "$reasons" == *OOMKilled* ]] && break
  sleep 2
done
[[ "$reasons" == *OOMKilled* ]] || { echo "no OOM kill seen; pod states: $reasons" >&2; exit 1; }
kubectl -n demo wait pod -l app=web --for=condition=Ready=false --timeout=60s
