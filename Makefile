# nightshift lab shortcuts. Run `make help` to list them.
.PHONY: help up down reset status rbac agent-kubeconfig fault-rollout fault-rollout-crash fault-decoy

help:            ## list targets
	@grep -E '^[a-z-]+:.*##' $(MAKEFILE_LIST) | awk -F':.*## ' '{printf "  %-20s %s\n", $$1, $$2}'

up:              ## create the kind cluster and deploy the lab
	lab/scripts/up.sh
down:            ## delete the cluster
	lab/scripts/down.sh
reset:           ## back to a clean, healthy lab
	lab/scripts/reset.sh
status:          ## show pods, rollout history, conditions, events
	lab/scripts/status.sh
rbac:            ## prove the agent's permissions
	lab/scripts/check-rbac.sh
agent-kubeconfig: ## write lab/agent.kubeconfig for the agent's identity
	lab/scripts/agent-kubeconfig.sh
fault-rollout:   ## FAULT: bad rollout (typo'd image tag)
	lab/scripts/fault-bad-rollout.sh image
fault-rollout-crash: ## FAULT: bad rollout (broken config, crashloop)
	lab/scripts/fault-bad-rollout.sh crash
fault-decoy:     ## DECOY: dependency down, no rollout
	lab/scripts/fault-decoy.sh
