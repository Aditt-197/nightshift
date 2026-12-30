#!/usr/bin/env bash
# UNSEEN FAULT: a NetworkPolicy blocks all traffic into payments.
# The backend is healthy, its Service has endpoints, and web still can't connect.
#
# Correct diagnosis: NetworkPolicy payments/default-deny.
# Needs a kind version whose network plugin enforces NetworkPolicy (v0.24 or later).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
kubectl apply -f - <<'Y'
apiVersion: networking.k8s.io/v1
kind: NetworkPolicy
metadata: {name: default-deny, namespace: payments}
spec: {podSelector: {}, policyTypes: [Ingress]}
Y
kubectl -n demo wait pod -l app=web --for=condition=Ready=false --timeout=90s || {
  echo "web stayed ready, so this cluster doesn't enforce NetworkPolicy. Upgrade kind, then make down && make up." >&2; exit 1; }
