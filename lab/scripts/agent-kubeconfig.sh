#!/usr/bin/env bash
# Write a kubeconfig that authenticates as one of nightshift's ServiceAccounts, not as you.
#   agent-kubeconfig.sh [output file] [service account]
# The agent runs on your laptop for the POC; this is how it gets a least-privilege identity.
# The token is short-lived (24h); re-run this script to refresh it.
set -euo pipefail
source "$(dirname "${BASH_SOURCE[0]}")/_lab.sh"
cd "$(dirname "$0")/.."
out="${1:-agent.kubeconfig}"
sa="${2:-nightshift-agent}"

server=$(kubectl config view --minify --raw -o jsonpath='{.clusters[0].cluster.server}')
ca=$(kubectl config view --minify --raw -o jsonpath='{.clusters[0].cluster.certificate-authority-data}')
token=$(kubectl -n nightshift create token "$sa" --duration=24h)

cat > "$out" <<KUBECONFIG
apiVersion: v1
kind: Config
clusters:
  - name: nightshift
    cluster: {server: "$server", certificate-authority-data: "$ca"}
users:
  - name: $sa
    user: {token: "$token"}
contexts:
  - name: $sa
    context: {cluster: nightshift, user: $sa, namespace: demo}
current-context: $sa
KUBECONFIG
chmod 600 "$out"
echo "==> wrote $out (try: KUBECONFIG=$out kubectl get pods)"
