#!/usr/bin/env bash
# Apply the lab manifests to the lab cluster and wait until healthy.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
cd "$(dirname "$0")/.."

echo "==> applying manifests"
kubectl apply -f manifests/
echo "==> waiting for apps to be ready"
kubectl -n payments rollout status deploy/backend --timeout=120s
kubectl -n demo rollout status deploy/web --timeout=120s
echo "==> lab is healthy"
