# Sherlog Phase 2 Baseline Report

- **Source checkpoint:** `evals/results/phase2_baseline_dev.jsonl`
- **Models used:** `unknown`
- **Scenarios evaluated:** `9`

## Overall Metrics

| Metric | Value |
| --- | ---: |
| Submission Rate | 77.8% |
| Service Accuracy | 22.2% |
| Fault Category Accuracy | 11.1% |
| Full Diagnosis Accuracy | 0.0% |
| Remediation Action Accuracy | 33.3% |
| Evidence Grounding Rate | 77.8% |
| Escalation Precision / Recall | N/A / 0.0% |
| Mean Steps | 7.33 |
| Mean Tokens | 17,811.0 |
| Median Latency | 54,462.3 ms |
| Total Truncations | 0 |

## Failure-Mode & Tool Telemetry

| Signal | Count / Rate |
| --- | ---: |
| Termination breakdown | `{'max_steps': 2, 'submitted': 7}` |
| Total tool calls (observability) | 66 (59) |
| Tool errors (duplicate-call errors) | 8 (0) |
| Empty `[]` observability responses | 22 |
| Zero-signal observability call rate | 50.8% |
| Scenarios calling `get_deploys` | 7/9 |

| Tool | Calls | Errors | Empty `[]` |
| --- | ---: | ---: | ---: |
| `get_deploys` | 8 | 0 | 4 |
| `query_logs` | 12 | 0 | 7 |
| `query_metrics` | 39 | 8 | 11 |
| `submit_report` | 7 | 0 | 0 |

## Breakdown by Difficulty

| Difficulty | N | Service Acc | Category Acc | Full Diag | Mean Tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| easy | 1 | 0.0% | 0.0% | 0.0% | 27,797.0 |
| hard | 6 | 16.7% | 16.7% | 0.0% | 15,646.5 |
| medium | 2 | 50.0% | 0.0% | 0.0% | 19,311.5 |

## Breakdown by Fault Type

| Fault Type | N | Service Acc | Category Acc | Full Diag | Mean Tokens |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bad deploy | 1 | 0.0% | 100.0% | 0.0% | 17,454.0 |
| Cascading failure | 1 | 100.0% | 0.0% | 0.0% | 13,372.0 |
| Config flip | 1 | 0.0% | 0.0% | 0.0% | 27,797.0 |
| Dependency outage | 1 | 0.0% | 0.0% | 0.0% | 13,373.0 |
| Insufficient evidence | 1 | 0.0% | 0.0% | 0.0% | 10,001.0 |
| Noisy red herring | 1 | 0.0% | 0.0% | 0.0% | 20,580.0 |
| Resource exhaustion | 1 | 100.0% | 0.0% | 0.0% | 25,250.0 |
| Resource leak | 1 | 0.0% | 0.0% | 0.0% | 22,567.0 |
| Slow dependency | 1 | 0.0% | 0.0% | 0.0% | 9,905.0 |

## Per-Scenario Ledger

| Scenario | Difficulty | Fault Type | Termination | Service (Pred / Exp) | Category (Pred / Exp) | Steps | Tokens |
| --- | --- | --- | --- | --- | --- | ---: | ---: |
| `scenario_001_dev` | hard | Resource leak | max_steps | FAIL (`None` / `recommendationservice`) | FAIL (`None` / `resource_leak`) | 12 | 22,567 |
| `scenario_002_dev` | hard | Cascading failure | submitted | OK (`frontend` / `frontend`) | FAIL (`bad_deploy` / `cascading_failure`) | 4 | 13,372 |
| `scenario_003_dev` | medium | Resource exhaustion | submitted | OK (`adservice` / `adservice`) | FAIL (`slow_dependency` / `resource_saturation`) | 10 | 25,250 |
| `scenario_004_dev` | hard | Slow dependency | submitted | FAIL (`frontend` / `adservice`) | FAIL (`bad_deploy` / `slow_dependency`) | 4 | 9,905 |
| `scenario_005_dev` | hard | Insufficient evidence | submitted | FAIL (`frontend` / `None`) | FAIL (`bad_deploy` / `no_determinable_cause`) | 4 | 10,001 |
| `scenario_006_dev` | hard | Bad deploy | submitted | FAIL (`frontend` / `paymentservice`) | OK (`bad_deploy` / `bad_deploy`) | 7 | 17,454 |
| `scenario_008_dev` | easy | Config flip | max_steps | FAIL (`None` / `productcatalogservice`) | FAIL (`None` / `config_change`) | 12 | 27,797 |
| `scenario_009_dev` | medium | Dependency outage | submitted | FAIL (`frontend` / `paymentservice`) | FAIL (`bad_deploy` / `dependency_outage`) | 5 | 13,373 |
| `scenario_023_dev` | hard | Noisy red herring | submitted | FAIL (`opentelemetry-demo/loadgenerator` / `adservice`) | FAIL (`resource_saturation` / `dependency_outage`) | 8 | 20,580 |
