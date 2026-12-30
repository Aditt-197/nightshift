# Sourced by every lab script. Pins kubectl to the lab cluster.
#
# These scripts delete namespaces and break workloads on purpose. Your current kubectl
# context might be a real cluster, so we never use it: every call names the lab's context,
# and kubectl fails if that context doesn't exist.
LAB_CONTEXT="${NIGHTSHIFT_LAB_CONTEXT:-kind-nightshift}"
kubectl() { command kubectl --context "$LAB_CONTEXT" "$@"; }
