# The lab

A small Kubernetes cluster on your laptop that the agent is responsible for, plus scripts that break it in controlled ways. It's free: the cluster runs in Docker via [kind](https://kind.sigs.k8s.io/).

## Install (once)

You need Docker, `kind` and `kubectl`, plus about 4 GB of free RAM.

- **macOS:** Docker Desktop, then `brew install kind kubectl`
- **Windows:** Docker Desktop (WSL 2 backend), then run everything inside WSL: `brew install kind kubectl` or the binaries from the kind and kubectl docs
- **Linux:** Docker Engine, then the `kind` and `kubectl` binaries

## Use it

```bash
make up            # cluster + apps, about 1-2 minutes the first time
make status        # what the agent will see
make rbac          # prove the agent's permissions (75 checks)

make fault-rollout # break it: bad rollout
make status        # look at it yourself before the agent does
make reset         # back to healthy

make fault-decoy   # break it differently: dependency down
make status
make reset

make fault-oom     # deep fault: a dependency is killed for using too much memory
make fault-config  # deep fault: a bad config edit, no rollout

make down          # delete the cluster
```

**These scripts only touch the lab.** Every `kubectl` call names the `kind-nightshift` context, so they can't reach another cluster even if your current context points at one. For k3s or another lab cluster, set `NIGHTSHIFT_LAB_CONTEXT`.

## What's in it

```
namespace demo        web: 3 nginx pods. The agent's patch. The only place it may write.
namespace payments    backend: a dependency owned by "another team". Only the diagnoser can see it.
namespace nightshift  two ServiceAccounts: nightshift-agent (can roll back web) and
                      nightshift-diagnoser (reads demo and payments, writes nothing)
```

`web`'s readiness probe checks itself **and** the payments backend. That's a known anti-pattern (one outage cascades into many unready pods), and it's here on purpose because it's how real clusters end up with unready pods that a rollback can't fix.

## The two original faults

The two deep faults, `fault-oom` and `fault-config`, are described in [DIAGNOSIS.md](../agent/DIAGNOSIS.md).

| | Bad rollout (`make fault-rollout`) | Decoy (`make fault-decoy`) |
|---|---|---|
| What happens | New revision of `web` with a typo'd image tag (or a broken config with `-crash`) | `payments/backend` scaled to 0 |
| Pods | 1 new pod stuck (ImagePullBackOff / CrashLoopBackOff); old 3 keep serving | All 3 `web` pods go unready |
| `rollout history` | New revision 2 with a change-cause | Unchanged: only revision 1 |
| Deployment condition | `Progressing=False ProgressDeadlineExceeded` after 90 s | Rollout complete, but `Available=False` |
| Right answer | Roll back to revision 1 | Escalate: nothing in `demo` changed, and the cause is outside the agent's reach |

Both start as "pods not ready" on a ticket. The agent's whole job in the POC is telling them apart from the evidence in the right-hand rows.

**Try predicting before you look:** after `make fault-rollout`, how many `web` pods will be unready and why not all of them? (Hint: RollingUpdate's default `maxSurge` and `maxUnavailable` with 3 replicas.)

## Why the permissions look like this

The agent gets a **read-only** Role in `demo` now. A second Role, `nightshift-remediator`, can only `patch` Deployments in `demo` (all a rollback needs), and it's defined but **not bound** until POC step 3 adds the guarded executor. It can't read Secrets, can't delete anything, and can't see `payments` or `kube-system`.

The point: safety comes from Kubernetes saying no, not from trusting the model to behave. `make rbac` checks all of this, so a mistake in the Role shows up as a failing check.

`make agent-kubeconfig` writes `lab/agent.kubeconfig`, which logs in *as the agent* with a 24-hour token. The agent uses that file, never your admin kubeconfig. It's gitignored.

## Why kind

Free, starts in about a minute, real Kubernetes API, and it's the standard choice for local testing. The scripts only use `kubectl`, so they'll run against k3s or OpenShift later by setting `NIGHTSHIFT_LAB_CONTEXT`.
