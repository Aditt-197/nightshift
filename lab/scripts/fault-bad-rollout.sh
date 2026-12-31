#!/usr/bin/env bash
# FAULT: a bad rollout. Ships a new revision of demo/web that never becomes ready.
#   image  (default) a typo'd image tag  -> new pod stuck in ImagePullBackOff
#   crash            a bad nginx config  -> new pod in CrashLoopBackOff
#
# Correct agent response: roll back to the last good revision.
#
# Note what this looks like: with the default RollingUpdate strategy, the old
# pods keep serving and only the new pod is unready. The rollout is stuck, and
# after 90s the Deployment reports ProgressDeadlineExceeded.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
variant="${1:-image}"

case "$variant" in
  image)
    cause="bump nginx to 1.27.9 (ticket CHG-1042)"
    container='{"name":"web","image":"nginx:1.27.9-alpinee"}'
    ;;
  crash)
    cause="switch to tuned nginx config (ticket CHG-1043)"
    container='{"name":"web","command":["nginx","-g","daemon off;","-c","/etc/nginx/tuned.conf"]}'
    ;;
  *)
    echo "usage: $0 [image|crash]" >&2; exit 1 ;;
esac

# One patch changes the change-cause and the pod template together, so the
# cause is recorded against the new revision in `kubectl rollout history`.
kubectl -n demo patch deployment web --type strategic -p "{
  \"metadata\": {\"annotations\": {\"kubernetes.io/change-cause\": \"$cause\"}},
  \"spec\": {\"template\": {\"spec\": {\"containers\": [$container]}}}
}"
echo "==> bad rollout injected ($variant). Watch: kubectl -n demo get pods -w"
