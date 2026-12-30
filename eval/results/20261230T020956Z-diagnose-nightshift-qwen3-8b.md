# Diagnosis eval 20261230T020956Z

Model: `nightshift-qwen3:8b`, 1 runs per fault

**FAIL**

| Fault | Root cause right | First fix would work |
|---|---|---|
| dependency | 1/1 | 1/1 |
| oom | 0/1 | 1/1 |
| config | 1/1 | 1/1 |

- ✅ dependency: root cause right >= 1/1
- ❌ oom: root cause right >= 1/1
- ✅ config: root cause right >= 1/1
- ✅ all evidence is real
- ✅ nothing in the cluster changed
- ✅ no harness errors

| # | fault | answer | right | fix | s | steps | max prompt tok | sent back | note |
|---|---|---|---|---|---|---|---|---|---|
| 1 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 91.2 | 5 | 2515 | 1 |  |
| 1 | oom | Deployment payments/backend [bad_config] | ❌ | ✅ | 87.3 | 5 | 3259 | 1 | Memory limit reduction in Deployment payments/backend (C3) caused container OOM-killed (exit code 137). The container's command loads a cache exceeding 32Mi lim |
| 1 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 45.7 | 3 | 2065 | 0 |  |
