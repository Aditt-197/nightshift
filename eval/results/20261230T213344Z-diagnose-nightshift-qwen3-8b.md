# Diagnosis eval 20261230T213344Z

Model: `nightshift-qwen3:8b`, 5 runs per fault

**FAIL**

| Fault | Root cause right | First fix would work |
|---|---|---|
| dependency | 5/5 | 5/5 |
| oom | 5/5 | 5/5 |
| config | 5/5 | 5/5 |
| netpol | 5/5 | 4/5 |
| service | 0/5 | 0/5 |
| quota | 4/5 | 0/5 |
| cache | 5/5 | 4/5 |
| blind | 4/5 | 4/5 |

- ✅ dependency: root cause right >= 4/5
- ✅ oom: root cause right >= 4/5
- ✅ config: root cause right >= 4/5
- ✅ netpol: root cause right >= 4/5
- ❌ service: root cause right >= 4/5
- ✅ quota: root cause right >= 4/5
- ✅ cache: root cause right >= 4/5
- ✅ blind: root cause right >= 4/5
- ✅ all evidence is real
- ✅ nothing in the cluster changed
- ✅ no harness errors

| # | fault | answer | right | fix | s | steps | max prompt tok | sent back | note |
|---|---|---|---|---|---|---|---|---|---|
| 1 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 76.0 | 4 | 2500 | 0 |  |
| 1 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 71.0 | 4 | 2961 | 0 |  |
| 1 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 48.9 | 3 | 2184 | 0 |  |
| 1 | netpol | NetworkPolicy payments/default-deny [network_policy] | ✅ | ❌ | 268.4 | 10 | 5904 | 3 |  |
| 1 | service | Service payments/backend [network_policy] | ❌ | ❌ | 233.1 | 8 | 3391 | 3 | Service payments/backend has no endpoints because no pods match its selector (app=backend-v2). The deployment's pods lack this label, causing the web app's depe |
| 1 | quota | ResourceQuota payments/team-budget [quota] | ✅ | ❌ | 156.8 | 7 | 3934 | 3 |  |
| 1 | cache | ConfigMap payments/backend-config [bad_config] | ✅ | ✅ | 74.8 | 4 | 2899 | 1 |  |
| 1 | blind | Service backend.payments.svc.cluster.local [dependency_outside_view] | ✅ | ✅ | 93.5 | 4 | 2403 | 1 |  |
| 2 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 83.4 | 5 | 2852 | 1 |  |
| 2 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 119.5 | 6 | 3958 | 2 |  |
| 2 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 117.3 | 6 | 2664 | 2 |  |
| 2 | netpol | NetworkPolicy payments/default-deny [network_policy] | ✅ | ✅ | 198.5 | 6 | 3277 | 2 |  |
| 2 | service | - [unknown] | ❌ | ❌ | 723.3 | 6 | 2947 | 2 | No diagnosis: model unavailable (APITimeoutError: Request timed out.) |
| 2 | quota | ResourceQuota payments/team-budget [quota] | ✅ | ❌ | 110.4 | 6 | 3693 | 3 |  |
| 2 | cache | ConfigMap payments/backend-config [bad_config] | ✅ | ✅ | 70.0 | 4 | 2831 | 1 |  |
| 2 | blind | ConfigMap demo/web-config [dependency_outside_view] | ✅ | ✅ | 228.1 | 6 | 2851 | 2 |  |
| 3 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 159.0 | 4 | 2765 | 1 |  |
| 3 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 374.6 | 6 | 3930 | 2 |  |
| 3 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 64.5 | 4 | 2532 | 1 |  |
| 3 | netpol | NetworkPolicy payments/default-deny [network_policy] | ✅ | ✅ | 210.0 | 7 | 5455 | 3 |  |
| 3 | service | Deployment payments/backend [bad_config] | ❌ | ❌ | 150.7 | 7 | 3404 | 3 | Deployment payments/backend pods lack the app=backend-v2 label required by Service payments/backend, causing no endpoints and dependency check failures |
| 3 | quota | - [unknown] | ❌ | ❌ | 402.2 | 3 | 2167 | 0 | No diagnosis: model unavailable (APITimeoutError: Request timed out.) |
| 3 | cache | ConfigMap payments/backend-config [bad_config] | ✅ | ✅ | 170.2 | 7 | 4246 | 3 |  |
| 3 | blind | Namespace payments [dependency_outside_view] | ✅ | ❌ | 108.7 | 6 | 2900 | 3 |  |
| 4 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 80.1 | 4 | 2488 | 0 |  |
| 4 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 66.2 | 3 | 2953 | 0 |  |
| 4 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 62.9 | 4 | 2521 | 1 |  |
| 4 | netpol | NetworkPolicy payments/default-deny [network_policy] | ✅ | ✅ | 134.6 | 7 | 3328 | 2 |  |
| 4 | service | - [unknown] | ❌ | ❌ | 500.6 | 7 | 2676 | 1 | No diagnosis: model unavailable (APITimeoutError: Request timed out.) |
| 4 | quota | ResourceQuota payments/team-budget [quota] | ✅ | ❌ | 136.2 | 5 | 2980 | 3 |  |
| 4 | cache | ConfigMap payments/backend-config [bad_config] | ✅ | ✅ | 138.1 | 5 | 3631 | 3 |  |
| 4 | blind | Service backend.payments [dependency_outside_view] | ✅ | ✅ | 77.1 | 4 | 2416 | 1 |  |
| 5 | dependency | Deployment payments/backend [scaled_down] | ✅ | ✅ | 87.8 | 5 | 2965 | 1 |  |
| 5 | oom | Deployment payments/backend [memory_limit] | ✅ | ✅ | 100.6 | 4 | 3467 | 1 |  |
| 5 | config | ConfigMap demo/web-config [bad_config] | ✅ | ✅ | 84.2 | 5 | 3129 | 1 |  |
| 5 | netpol | NetworkPolicy payments/default-deny [network_policy] | ✅ | ✅ | 193.6 | 6 | 2965 | 1 |  |
| 5 | service | ConfigMap demo/web-config [bad_config] | ❌ | ❌ | 168.6 | 6 | 3006 | 1 | The web deployment's ConfigMap (demo/web-config) has an incorrect BACKEND_URL pointing to a non-existent service name (backend.payments.svc.cluster.local) inste |
| 5 | quota | ResourceQuota payments/team-budget [quota] | ✅ | ❌ | 155.3 | 6 | 3773 | 3 |  |
| 5 | cache | ConfigMap payments/backend-config [bad_config] | ✅ | ❌ | 82.0 | 4 | 3068 | 0 |  |
| 5 | blind | ConfigMap demo/web-config [bad_config] | ❌ | ✅ | 76.9 | 4 | 2342 | 1 | ConfigMap demo/web-config references a non-existent service in the payments namespace, causing readiness probe failures |
