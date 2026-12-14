# The agent (POC step 2: read-only)

Reads a ticket, investigates the cluster with read-only tools, and returns a verdict: **rollback** (with the revision to go back to) or **escalate**. It can't change anything yet. That's step 3.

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
