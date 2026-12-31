#!/usr/bin/env bash
# UNSEEN FAULT: a namespace quota too small for the backend.
# Running pods aren't affected by a new quota. It only bites when a pod is replaced.
#
# Correct diagnosis: ResourceQuota payments/team-budget.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
kubectl -n payments create quota team-budget --hard=requests.memory=8Mi
kubectl -n payments delete pod -l app=backend --wait=true
kubectl -n demo wait pod -l app=web --for=condition=Ready=false --timeout=90s
