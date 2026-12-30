# nightshift lab shortcuts. Run `make help` to list them.
.PHONY: help up down reset status rbac agent-kubeconfig fault-rollout fault-rollout-crash fault-decoy fault-oom fault-config agent-setup model scan diagnose eval-diagnose eval-unseen investigate run trace eval test bench-laptop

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
agent-kubeconfig: ## write kubeconfigs for the agent's and the diagnoser's identities
	lab/scripts/agent-kubeconfig.sh
	lab/scripts/agent-kubeconfig.sh diagnoser.kubeconfig nightshift-diagnoser
fault-rollout:   ## FAULT: bad rollout (typo'd image tag)
	lab/scripts/fault-bad-rollout.sh image
fault-rollout-crash: ## FAULT: bad rollout (broken config, crashloop)
	lab/scripts/fault-bad-rollout.sh crash
fault-decoy:     ## DECOY: dependency down, no rollout
	lab/scripts/fault-decoy.sh
fault-oom:       ## DEEP FAULT: a dependency is killed for using too much memory
	lab/scripts/fault-oom.sh
fault-config:    ## DEEP FAULT: a bad config edit, no rollout
	lab/scripts/fault-config.sh

# --- agent ---------------------------------------------------------------
VENV ?= .venv
MODEL ?= qwen3:8b

agent-setup:     ## create .venv and install the agent
	python3 -m venv $(VENV) && $(VENV)/bin/pip install -q -e './agent[dev]'
model:           ## download the local model (~5 GB, once) and save it with a bigger context window
	ollama pull $(MODEL)
	ollama create nightshift-qwen3:8b -f agent/Modelfile
scan:            ## list what the code finds, no model: make scan TICKET=INC-0001
	$(VENV)/bin/nightshift scan $(or $(TICKET),INC-0001)
diagnose:        ## find the root cause and list action items (read-only)
	$(VENV)/bin/nightshift diagnose $(or $(TICKET),INC-0001)
eval-diagnose:   ## score the diagnosis on the 3 deep faults: make eval-diagnose RUNS=10
	$(VENV)/bin/nightshift eval-diagnose --runs $(or $(RUNS),10)
eval-unseen:     ## score it on faults it wasn't built on: make eval-unseen RUNS=5
	$(VENV)/bin/nightshift eval-diagnose --scenarios unseen --runs $(or $(RUNS),5)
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
