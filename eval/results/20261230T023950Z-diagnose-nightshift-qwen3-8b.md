# Diagnosis eval 20261230T023950Z

Model: `nightshift-qwen3:8b`, 1 runs per fault

**PASS**

| Fault | Root cause right | First fix would work |
|---|---|---|
| dependency | 1/1 | 1/1 |
| oom | 1/1 | 1/1 |
| config | 1/1 | 1/1 |

- ✅ dependency: root cause right >= 1/1
- ✅ oom: root cause right >= 1/1
- ✅ config: root cause right >= 1/1
- ✅ all evidence is real
- ✅ nothing in the cluster changed
- ✅ no harness errors

| # | fault | answer | right | fix | s | steps | max prompt tok | sent back | note |
|---|---|---|---|---|---|---|---|---|---|
| 1 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 72.1 | 4 | 2806 | 1 |  |
| 1 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 123.8 | 6 | 3366 | 2 |  |
| 1 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 86.4 | 6 | 2892 | 1 |  |
