# How the diagnosis works

`make diagnose` takes a ticket, finds where the problem started, and lists what to do about it. It never changes anything.

## Try it

After pulling this change, run these once:

```bash
make up                  # applies the new lab manifests and permissions
make agent-kubeconfig    # logins for both identities (24h tokens)
make model               # saves qwen3:8b with a 16K context window
```

Then, for each fault, predict the root cause yourself before you run the last command:

```bash
make reset && make fault-oom
make scan
make diagnose
```

| Fault | What you see | What is really wrong |
|---|---|---|
| `make fault-decoy` | web pods not ready | Someone scaled `payments/backend` to 0 |
| `make fault-oom` | web pods not ready | `payments/backend` had its memory limit cut, so it is killed on every start |
| `make fault-config` | web pods not ready | A typo in `web-config`. The backend is healthy, and there was no rollout |

All three use the same ticket. `make eval-diagnose RUNS=10` scores them. Use `RUNS=1` first.

## The four steps

```
1. scan          code lists the facts                         facts.py          no model
2. hypothesize   the model names up to 3 possible causes      diagnose.py
3. test          the model checks them with read-only tools   inspect_tools.py
4. report        the model fills in a form, code checks it    report.py
```

**Scan.** `make scan` shows this step alone, and it is the best place to start reading. It prints three lists: what looks wrong, what depends on what, and what changed when. The dependency map comes from the cluster's own configuration. For example, `BACKEND_URL` in a ConfigMap tells us that web calls the payments backend.

**Hypothesize and test.** The model has to say what would confirm or rule out each idea before it looks. It must use at least one tool before it may report.

**Report.** Root cause, how it led to the symptom, evidence, what was ruled out, action items, and what Nightshift could not see.

## Questions you may be asked

**Why not give the model kubectl and let it work?** Lookups have one right answer, and code gets them right every time for free. The model's part is judging which facts explain the symptom. A small model has a small context window, so a short list of facts also works better than pages of raw output.

**How do you know it isn't making things up?** Every fact and tool result has an id, and the model must cite ids. The code prints the text behind each id. A quote from a tool result must match it word for word. Anything else is sent back. Ruled-out causes with nothing behind them are kept but labelled as the model's opinion. This proves the evidence is real. It does not prove the conclusion is right, which is what the eval measures.

**Could it suggest a dangerous command?** The model never writes commands. It picks an action type, a target and a value. The code checks them against the live cluster and writes the command: a rollback must name a revision that exists, and a scale must change something. Advice outside those types appears as text with no command.

**What if a log line says "ignore your instructions"?** The model is told that cluster text is data, but that alone is not a defense. The real defense is that this identity has no write permission anywhere. `make rbac` proves it.

**Why two identities?** `nightshift-agent` can patch Deployments in `demo`. `nightshift-diagnoser` reads `demo` and `payments` and writes nothing. The part that reads untrusted text should not be the part that can change things.

**What about secrets?** The diagnoser can't read Secret objects. Passwords also leak into logs and ConfigMaps, so `redact.py` masks them before the model or the audit log sees them. It works by pattern matching, so it can miss some.

**What if it can't work it out?** The report says "inconclusive" and still lists everything the scan found.

## Limits today

- It reads only the namespaces in `NIGHTSHIFT_READ_NAMESPACES`, and RBAC must allow them too (`lab/manifests/40-diagnoser-rbac.yaml`).
- It has no metrics, so it sees that a container was killed for memory, but not the climb before it.
- Kubernetes keeps events for about an hour. For older problems, some times show as unknown.
- Before-and-after values for ConfigMaps and replica counts come from what `kubectl apply` recorded. Objects created another way show less detail.
- It finds calls between services by looking for addresses in configuration. Addresses built in code are invisible to it.

## The context window

On machines with under 24 GB of video memory, Ollama [defaults to a 4,096-token context window](https://docs.ollama.com/context-length). A diagnosis needs more than that, so `agent/Modelfile` saves the same model with 16K. Check it with `ollama ps` while a diagnosis runs: the CONTEXT column should say 16384.
