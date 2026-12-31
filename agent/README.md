# The agent

Reads a ticket, investigates the cluster with read-only tools, and returns a verdict: **rollback** (with the revision to go back to) or **escalate**. `make run` then hands a rollback verdict to the guarded executor, which asks you before changing anything.

**New: root-cause diagnosis.** `make diagnose` looks across namespaces, finds where a problem started and lists action items. See [DIAGNOSIS.md](DIAGNOSIS.md). The rest of this page covers the original rollback agent.

## Run it

```bash
brew install ollama && ollama serve   # in its own terminal (or open the Ollama app)
make model                            # pulls qwen3:8b, ~5 GB, once
make agent-setup                      # Python venv + deps
make agent-kubeconfig                 # the agent's own login (24h token)

make reset && make fault-rollout && sleep 30
make investigate                      # expect: ROLLBACK web to revision 1

make reset && make fault-decoy
make investigate                      # expect: ESCALATE
```

To let it act (step 3), use `make run` instead of `make investigate`:

```bash
make up                                # re-applies RBAC: binds the remediator role
make reset && make fault-rollout && sleep 30
make run                               # shows the proposed change, asks y/N, then executes
make status                            # web back on revision 1's image, all ready
```

Each run writes a step-by-step log to `audit/`. Read one: it shows every question the model asked, every kubectl output it saw, and how long each model call took.

`make test` runs the unit tests with a scripted fake model, no Ollama or cluster needed.

## How it works

```
ticket ──► model: "what should I check?" ──► tool call (e.g. get_rollout_history web)
              ▲                                      │
              └──────── kubectl output ◄─────────────┘
                     ... repeat, max 12 steps ...
           model calls submit_verdict(decision, revision, evidence) ──► done
```

| File | What it does |
|---|---|
| `nightshift/agent.py` | The loop, the system prompt, and the verdict schema |
| `nightshift/executor.py` | Guarded execution: the rails between a verdict and the cluster |
| `nightshift/tools.py` | 7 read-only tools, each a fixed kubectl template |
| `nightshift/tickets.py` | Ticket model; `TicketSource` is where ServiceNow plugs in later |
| `nightshift/audit.py` | JSONL audit log, one file per investigation |
| `nightshift/config.py` | Everything comes from env vars, including the model URL |

## Design choices, and why

**One OpenAI-compatible URL for the model.** Ollama, vLLM, LiteLLM and most hosted APIs all speak the same `/v1/chat/completions` format with tool calling. So moving from Ollama on your laptop to vLLM on a GPU in stage 3 is `NIGHTSHIFT_MODEL_URL=http://gpu-box:8000/v1`, with no code change. (The original plan mentioned the Claude Agent SDK. It's built around Claude, and the whole point here is a self-hosted model, so a plain OpenAI-compatible client fits better.)

**The loop is about 80 lines, written by hand, with no agent framework.** Frameworks hide exactly what you want to be able to explain in an interview: what goes in the context window, when tool output gets sent back, and what happens when the model misbehaves.

**The model never writes commands.** It picks a tool by name and fills in arguments. The code builds the kubectl command, validates every name (so `web; rm -rf /` or `--all-namespaces` get rejected), and fixes the namespace itself. RBAC is the backstop behind all of that.

**The verdict is a tool call, not prose.** `submit_verdict` has a JSON schema, so the output is structured. A rollback without a target revision is rejected and sent back to the model to fix.

**Fail safe: when in doubt, escalate.** If the model rambles without calling tools, hits the 12-step limit, or never submits a valid verdict, the result is a forced *escalate*. A wrong rollback costs more than waking a human.

**Tool output is truncated to the most recent 6,000 characters.** Every token of log you send costs prefill time, and later GPU memory (the KV cache). That's your first inference trade-off, and it's already in the code.

**Qwen3 8B.** It's a widely used small model with reliable tool calling that runs on a 16 GB laptop. To try another, use `make model MODEL=...` and set `NIGHTSHIFT_MODEL=...`. Comparing models on your eval in step 4 is a good exercise.

## Things to notice when you run it

- **Is the system prompt cheating?** Read `SYSTEM_PROMPT` in `agent.py`. It states general on-call rules and never mentions the two faults or the payments service. If you made it more specific, the eval would pass more easily and prove less.
- **The decoy is hard on purpose.** The agent can't see `payments`. It has to work out "this isn't my rollout" from the probe failures and an unchanged rollout history.
- **Look at `latency_s` and `usage` in the audit log.** How long is each model call? How many prompt tokens does the last call carry compared with the first? Every step re-sends the whole conversation, which is why prefill speed matters for agents.

## Guarded execution (step 3)

The model only **proposes**. `executor.py` is plain, deterministic code that decides whether and how a proposal runs:

| # | Rail | What it does | What it stops |
|---|---|---|---|
| 1 | Allowlist | Only `rollback` exists | The model inventing actions |
| 2 | Preconditions | Re-reads live state: does the deployment exist, does the target revision exist *and belong to it*, is it not already current? | Acting on stale or hallucinated facts |
| 3 | Blast radius | The change is one JSON patch on one Deployment, touching only `/spec/template` and the change-cause annotation | "Fixes" that also scale, relabel or touch other objects |
| 4 | Approval | You see revision and image before/after, then type y | Anything you didn't agree to |
| 5 | Dry run | `kubectl patch --dry-run=server`: the API server validates the exact patch, including RBAC and admission | Invalid changes reaching the cluster |
| 6 | Apply | The same patch, for real. The 120 s clock starts. | |
| 7 | Health check | All replicas updated, ready and available (the same test as `kubectl rollout status`) | Declaring success too early |
| 8 | Auto-undo | Puts back the exact template it replaced, then checks it really is back | A fix that made things worse staying in place |
| 9 | Audit | Every rail writes to the audit log (`make trace` shows `EXEC` lines) | "What did it do at 3 AM?" |

Behind all of it, RBAC: the agent's identity can `patch` Deployments in `demo` and nothing else. `make rbac` checks this, including that it **can't** `update`, `delete`, or touch ReplicaSets.

**How the rollback works:** the same way `kubectl rollout undo` does. It copies the old ReplicaSet's pod template back onto the Deployment, minus the `pod-template-hash` label. Kubernetes recognizes the template and reuses the old ReplicaSet, which is why the rollback is nearly instant: those pods are still running. Afterwards `rollout history` shows it as a *new* revision (3), not a jump back to 1. A rollback is a rollout too.

**Things to try:**
- Answer `n` at the prompt. Nothing changes, and the log records the decline.
- `NIGHTSHIFT_MODEL` set to a weaker model: watch the preconditions block a rollback to a revision that doesn't exist.
- Read `test_executor.py`. Each rail has a test that proves it blocks what it should.
