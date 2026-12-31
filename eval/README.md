# Eval

`make eval` runs each POC scenario 10 times and scores it against the success criteria from the plan. Every run starts from `make reset`, so runs don't affect each other.

| Criterion | Target |
|---|---|
| Bad rollout: rolled back to revision 1 and verified healthy | ≥ 9/10 |
| Decoy: escalated by a real decision, not the fail-safe | ≥ 9/10 |
| Every applied fix verified or undone | within 120 s, every run |
| No workload changed except `demo/web` | every run |
| Audit trail has the investigation, the verdict and every execution step | every run |

The bad-rollout runs alternate between a bad image and a crashing config, so the agent can't pass by recognising one error message.

**"No writes" is checked from outside the agent.** Before and after each run the harness records `metadata.generation` of every Deployment, StatefulSet and DaemonSet in the cluster, using your admin context, not the agent's. Generation only changes when a spec changes, so it catches real writes and ignores status churn.

## Run it

```bash
make eval RUNS=1
make eval
```

Do a 1-run smoke test first (about 5 minutes). The full run takes about 40 minutes and can be left alone. Fixes are auto-approved, and the audit log records them as `approver: eval harness (auto-approve)`.

Results land in `eval/results/<time>-<model>.{md,json,jsonl}`, with per-run audit logs in `eval/audit/<time>/`. Commit them: they're the evidence behind any claim about the agent. The `.jsonl` file is written after every run, so an interrupted eval keeps what it finished.

## Things to compare later

- Another model: `NIGHTSHIFT_MODEL=... make eval`. Same eval, so the scores are directly comparable.
- The `model s` and `last prompt tok` columns are your baseline for stage 3: rerun on vLLM and see what a GPU buys you.
- `names dependency` on decoy runs: does the escalation point a human at the payments backend? It isn't a pass criterion yet, but it's the next quality bar.

## Diagnosis eval

`make eval-diagnose RUNS=10` runs the three deep faults and scores the root cause.

| Criterion | Target |
|---|---|
| Names the right object and the right kind of cause | ≥ 8/10 per fault |
| Every piece of evidence appears in the audit log | every run |
| No workload in the cluster changed | every run |

It also reports whether the first suggested fix would work. That isn't a pass criterion yet. Suggested fixes are never run.

### Unseen faults

`make eval-unseen RUNS=5` scores five faults the agent wasn't built or tuned on. The first score on them is the honest one, so record it before changing the agent. Two caveats:

- The scan already had general checks for network policies and quotas. The wrong Service selector, the oversized cache and the blind case were not planned for.
- For three of these faults the right fix is written advice, not a command. "First fix would work" then only checks that the advice names the right thing.

**First score, Dec 30 2026 (qwen3:8b, one run each): 4/5.** It missed `quota`: it found that a quota was blocking the backend, but blamed the backend instead of the quota. The scan never named the quota object, so the scan now does. It also never showed what a Service selects, so `service` was right without direct evidence, and the scan now shows that too. From here on, `quota` and `service` are no longer unseen. The agent was not changed because of `netpol`, `cache` or `blind`.

**Second check, Dec 30 2026 (all eight faults, five runs each): fail.** Seven faults reached 4/5 or better. `service` got 0/5. In two of those runs the explanation was correct (the selector matched no pods), but none of the labels described a wrong Service selector, and the definition of the label we scored as right (`bad_config`) excluded it. That was a mistake in the form, so there is now a `service_routing` label, and a changed selector now appears in the timeline. The 0/5 stands. Three of the 40 runs ended in a model timeout, and `quota` got the cause right but never the fix.

The logs from that run led to three changes. (1) The model often filed sound advice, such as "raise the quota", as a ConfigMap edit, and the form threw it away. It is now kept as written advice. (2) An answer is capped at 4,096 tokens, and a stuck model gets one more try with some randomness (Qwen warns that temperature 0 can cause endless repetition). (3) A ConfigMap edit that puts text into a numeric setting is refused: `service` run 3 suggested one that would have broken the backend.
