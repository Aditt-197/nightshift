#!/usr/bin/env bash
# FAULT (deep): a bad config edit, with no rollout.
# Someone edits web-config and typos the backend's namespace (payment, not payments).
# Pods read it at startup, so it only bites when they restart, as after a node drain.
#
# Correct diagnosis: BACKEND_URL in ConfigMap demo/web-config is wrong.
# The payments backend is healthy, and rollout history shows only revision 1.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
kubectl -n demo patch configmap web-config --type merge -p \
  '{"data":{"BACKEND_URL":"http://backend.payment.svc.cluster.local/"}}'
kubectl -n demo delete pod -l app=web --wait=true
echo "==> config edited and pods restarted, waiting for the failing readiness check"
for _ in $(seq 60); do
  msgs=$(kubectl -n demo get events --field-selector reason=Unhealthy -o jsonpath='{.items[*].message}')
  [[ "$msgs" == *"backend.payment.svc"* ]] && exit 0
  sleep 2
done
echo "web never reported the failing check" >&2; exit 1
