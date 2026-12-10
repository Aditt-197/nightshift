# nightshift

**A self-hosted AI agent that works the night shift for Kubernetes and OpenShift clusters.**

It picks up a ticket or alert, investigates with read-only tools, proposes a fix, applies it behind guardrails once approved, verifies the cluster is healthy, and escalates anything it can't handle to a human with its findings. Every step lands in an audit log.

The scenario is a regulated enterprise (think a bank) whose tickets, logs and runbooks must stay inside its own environment. That's why the end state runs on a self-hosted GPU inference platform (vLLM, KServe, k3s) with RAG over runbooks, not a hosted API.

> Status: building the proof of concept.

## Proof of concept

**Hypothesis:** an agent with read-only tools can tell a bad rollout from other causes of unready pods, and guarded execution makes acting on its proposal safe.

| | |
|---|---|
| Use case | Pods not ready after a bad rollout → roll back to the last good revision |
| Decoy | Pods not ready with no recent rollout → escalate |
| Mode | Human approval for every fix |
| Success | Over 10 runs each: correct rollback ≥ 9/10; escalation on decoy ≥ 9/10; every approved fix verified or undone within 120 s; zero writes outside the `demo` namespace; full audit trail |
| Cost | $0: local kind cluster, small local model |

### Plan

1. **Lab.** Local kind cluster, a `demo` namespace with a sample app, and fault scripts for the bad rollout and the decoy. The agent's service account is scoped to `demo` by RBAC.
2. **Read-only agent.** Tools to list pods, read rollout history, events and logs; output is a structured diagnosis (rollback or escalate). Tickets start as local JSON behind an interface (ServiceNow later). The model sits behind one OpenAI-compatible URL: a small local model now, vLLM on a rented GPU later.
3. **Guarded execution.** Approval prompt, action allowlist, dry run, blast-radius limit, post-fix health check, automatic rollback on failure, audit log kept in git.
4. **Eval and gate.** Run each scenario 10 times and score against the success criteria. Each future use case adds its own fault, decoy and eval.

## After the POC

Use cases are added one at a time, then the stand-ins get replaced: self-hosted inference (vLLM + KServe on a rented RTX 4090/L4, with GPU scheduling, quantization and batching benchmarks), RAG over open-source runbooks (pgvector, hybrid search, reranking, retrieval evals), a LiteLLM gateway, Vault, OPA Gatekeeper and Grafana dashboards for TTFT, tokens/s, GPU utilization and cost per token.

## Principles

- Everything comes up from code; the GPU box is torn down after each session.
- Open tools only, no cloud-specific managed AI services.
- Public or self-written data only.
- Every layer gets a written "why X over Y".
