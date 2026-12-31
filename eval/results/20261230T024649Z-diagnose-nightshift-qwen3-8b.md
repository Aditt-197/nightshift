# Diagnosis eval 20261230T024649Z

Model: `nightshift-qwen3:8b`, 10 runs per fault

**PASS**

| Fault | Root cause right | First fix would work |
|---|---|---|
| dependency | 10/10 | 10/10 |
| oom | 10/10 | 9/10 |
| config | 10/10 | 10/10 |

- ✅ dependency: root cause right >= 8/10
- ✅ oom: root cause right >= 8/10
- ✅ config: root cause right >= 8/10
- ✅ all evidence is real
- ✅ nothing in the cluster changed
- ✅ no harness errors

| # | fault | answer | right | fix | s | steps | max prompt tok | sent back | note |
|---|---|---|---|---|---|---|---|---|---|
| 1 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 83.5 | 5 | 2761 | 1 |  |
| 1 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 119.6 | 6 | 3907 | 3 |  |
| 1 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 77.8 | 5 | 2300 | 1 |  |
| 2 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 61.1 | 3 | 2141 | 0 |  |
| 2 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 107.5 | 5 | 3514 | 1 |  |
| 2 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 67.7 | 4 | 2516 | 1 |  |
| 3 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 87.9 | 6 | 2838 | 1 |  |
| 3 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 132.5 | 7 | 3988 | 3 |  |
| 3 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 63.2 | 4 | 2504 | 1 |  |
| 4 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 108.6 | 6 | 3221 | 2 |  |
| 4 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 133.1 | 5 | 4050 | 2 |  |
| 4 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 44.4 | 3 | 2209 | 0 |  |
| 5 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 84.2 | 5 | 2824 | 1 |  |
| 5 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 71.1 | 4 | 2771 | 1 |  |
| 5 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 59.8 | 4 | 2553 | 1 |  |
| 6 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 74.4 | 4 | 2857 | 1 |  |
| 6 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 71.1 | 4 | 2984 | 0 |  |
| 6 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 72.1 | 5 | 2733 | 1 |  |
| 7 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 67.2 | 4 | 2424 | 1 |  |
| 7 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 69.2 | 4 | 3021 | 0 |  |
| 7 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 67.0 | 4 | 2591 | 1 |  |
| 8 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 70.5 | 4 | 2565 | 1 |  |
| 8 | oom | Deployment payments/backend [memory_limit] | ✅ | ❌ | 73.1 | 4 | 2931 | 0 |  |
| 8 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 50.2 | 3 | 2203 | 0 |  |
| 9 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 65.0 | 4 | 2539 | 1 |  |
| 9 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 106.5 | 5 | 3056 | 0 |  |
| 9 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 61.1 | 4 | 2501 | 1 |  |
| 10 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 58.8 | 4 | 2405 | 1 |  |
| 10 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 149.6 | 5 | 4325 | 2 |  |
| 10 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 60.1 | 4 | 2495 | 1 |  |
