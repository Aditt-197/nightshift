#!/usr/bin/env bash
# Back to a clean, healthy lab: wipe the app namespaces and redeploy.
# Used between eval runs so every run starts from the same state
# (one revision of web, backend up, nothing left over from the last fault).
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
cd "$(dirname "$0")/.."

echo "==> deleting demo and payments namespaces"
kubectl delete namespace demo payments --ignore-not-found --wait=true
./scripts/deploy.sh
