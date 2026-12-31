#!/usr/bin/env bash
# UNSEEN FAULT: the backend's Service selects the wrong pods.
# The backend pod is healthy, but no traffic is sent to it.
#
# Correct diagnosis: the selector of Service payments/backend.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
kubectl -n payments patch service backend --type merge -p '{"spec":{"selector":{"app":"backend-v2"}}}'
kubectl -n demo wait pod -l app=web --for=condition=Ready=false --timeout=90s
