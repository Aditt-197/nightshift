#!/usr/bin/env bash
# UNSEEN FAULT, and a trap: it looks just like fault-oom, with a different cause.
# Someone sets CACHE_MB to 2400 instead of 24. The memory limit never changed.
#
# Correct diagnosis: ConfigMap payments/backend-config. Raising the limit is the wrong fix.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
kubectl -n payments patch configmap backend-config --type merge -p '{"data":{"CACHE_MB":"2400"}}'
kubectl -n payments delete pod -l app=backend --wait=true
kubectl -n demo wait pod -l app=web --for=condition=Ready=false --timeout=90s
