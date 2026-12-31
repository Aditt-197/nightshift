# Diagnosis eval 20261230T203142Z

Model: `nightshift-qwen3:8b`, 1 runs per fault

**FAIL**

| Fault | Root cause right | First fix would work |
|---|---|---|
| netpol | 1/1 | 1/1 |
| service | 1/1 | 1/1 |
| quota | 0/1 | 1/1 |
| cache | 1/1 | 1/1 |
| blind | 1/1 | 1/1 |

- ✅ netpol: root cause right >= 1/1
- ✅ service: root cause right >= 1/1
- ❌ quota: root cause right >= 1/1
- ✅ cache: root cause right >= 1/1
- ✅ blind: root cause right >= 1/1
- ✅ all evidence is real
- ✅ nothing in the cluster changed
- ✅ no harness errors

| # | fault | answer | right | fix | s | steps | max prompt tok | sent back | note |
|---|---|---|---|---|---|---|---|---|---|
| 1 | netpol | NetworkPolicy payments/default-deny [network_policy] | ✅ | ✅ | 109.9 | 5 | 2466 | 1 |  |
| 1 | service | Service payments/backend [bad_config] | ✅ | ✅ | 171.6 | 6 | 3074 | 1 |  |
| 1 | quota | Deployment payments/backend [quota] | ❌ | ✅ | 128.0 | 6 | 3802 | 3 | Deployment payments/backend exceeds memory request quota, preventing pods from being created. This makes the backend service unavailable, causing the demo/web d |
| 1 | cache | ConfigMap payments/backend-config [bad_config] | ✅ | ✅ | 110.0 | 6 | 4061 | 1 |  |
| 1 | blind | Service backend.payments.svc.cluster.local [dependency_outside_view] | ✅ | ✅ | 63.0 | 3 | 2100 | 0 |  |
