#!/usr/bin/env bash
# Prove the agent's permissions are what we think they are.
# Each line prints the expected answer and the real one; any mismatch fails.
set -uo pipefail
as="system:serviceaccount:nightshift:nightshift-agent"
fail=0

check() { # expected verb resource namespace
  local want="$1" verb="$2" res="$3" ns="$4" got
  got=$(kubectl auth can-i "$verb" "$res" -n "$ns" --as="$as" 2>/dev/null)
  local mark="ok"; [[ "$got" == "$want" ]] || { mark="MISMATCH"; fail=1; }
  printf '%-9s want=%-3s got=%-3s %s %s -n %s\n' "$mark" "$want" "$got" "$verb" "$res" "$ns"
}

# What it should be able to do
check yes list  pods          demo
check yes get   pods/log      demo
check yes list  events        demo
check yes get   deployments   demo
check yes list  replicasets   demo
check yes patch deployments   demo      # the one write permission (POC step 3)
# What it must never do
check no  update deployments  demo
check no  delete deployments  demo
check no  patch  replicasets  demo
check no  delete pods         demo
check no  create pods         demo
check no  get    secrets      demo
check no  list   pods         payments
check no  list   pods         kube-system
check no  patch  deployments  payments
check no  list   nodes        ""

exit $fail
