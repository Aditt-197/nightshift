#!/usr/bin/env bash
# Create the kind cluster (if it doesn't exist) and deploy the lab.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
cd "$(dirname "$0")/.."

if ! kind get clusters 2>/dev/null | grep -qx nightshift; then
  echo "==> creating kind cluster 'nightshift' (about a minute)"
  kind create cluster --config kind-config.yaml --wait 120s
fi
kubectl config use-context kind-nightshift >/dev/null
./scripts/deploy.sh
