# nightshift lab shortcuts. Run `make help` to list them.
.PHONY: help up down reset status rbac agent-kubeconfig fault-rollout fault-rollout-crash fault-decoy agent-setup model investigate run trace eval test bench-laptop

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

# --- agent ---------------------------------------------------------------
VENV ?= .venv
MODEL ?= qwen3:8b

agent-setup:     ## create .venv and install the agent
	python3 -m venv $(VENV) && $(VENV)/bin/pip install -q -e './agent[dev]'
model:           ## download the local model into Ollama (~5 GB, once)
	ollama pull $(MODEL)
investigate:     ## run the agent on a ticket: make investigate TICKET=INC-0001
	$(VENV)/bin/nightshift investigate $(or $(TICKET),INC-0001)
run:             ## investigate + propose + ask you + execute with guardrails
	$(VENV)/bin/nightshift run $(or $(TICKET),INC-0001)
eval:            ## POC eval: make eval RUNS=10 (about 40 min for 10 runs each)
	$(VENV)/bin/nightshift eval --runs $(or $(RUNS),10)
trace:           ## readable view of the newest audit log
	$(VENV)/bin/nightshift trace
test:            ## run the agent's unit tests (no model or cluster needed)
	$(VENV)/bin/python -m pytest -q agent/tests

# --- gpu -----------------------------------------------------------------
bench-laptop:    ## benchmark the local Ollama model (baseline for the GPU)
	$(VENV)/bin/python gpu/bench.py --url http://localhost:11434/v1 --model $(MODEL) --label mac-ollama --skip-concurrency --prompt-lengths 256 1024 4096 8192
