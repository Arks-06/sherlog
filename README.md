# Sherlog: Autonomous SRE & Automated Remediation Agent

Sherlog is an autonomous AI Site Reliability Engineering (SRE) agent designed to diagnose, isolate root causes, and propose/execute remediations across distributed microservice architectures.

---

## Workspace Architecture

The repository is organized as a multi-package `uv` workspace:

```
sherlog/
├── environment/      # Chaos injection, deployment history simulator & telemetry snapshot recorder
│   ├── src/sherlog_env/
│   │   ├── faults/          # 9 Chaos archetypes & healing engine
│   │   ├── recorder/        # Telemetry snapshot engine & single-command checkpoint CLI
│   │   ├── scenarios/       # Pydantic schema for incident scenarios
│   │   └── deploy_history/  # Simulated deployment history with benign background noise
├── agent/            # Phase 2: LangGraph agent graph, tools, memory, policy & verification
├── backend/          # Phase 3: FastAPI alert receiver & remediation engine
├── evals/            # Phase 4: Benchmark grading, red-teaming & evaluation reports
├── infra/            # Vendored OpenTelemetry Demo stack patched with Prometheus, Jaeger & flagd
├── data/
│   ├── runbooks/     # 13 Operational SRE runbooks
│   ├── scenarios/    # 67 Ground-truth incident definitions (dev & held-out)
│   └── snapshots/    # 67 Immutable multi-modal telemetry snapshots
└── docs/             # Manual incident walkthroughs & investigation guides
```

---

## Phase 1 Deliverables (Complete)

* **OpenTelemetry Demo Infrastructure:** 12 microservices instrumented with OpenTelemetry, Prometheus (`:4002`), Jaeger (`:8081`), Alertmanager (`:4003`), Grafana (`:4001`), and flagd feature flag management.
* **Alert Rules:** Production alert rules in [alert_rules.yml](file:///c:/Users/KIIT/sherlog/infra/vendor/opentelemetry-demo/alert_rules.yml) (`HighHttp500ErrorRate`, `ServiceLatencySpike`, `CpuSaturationWarning`, `MemoryGrowthAnomaly`).
* **9 Fault Archetypes:** Cataloged in [catalog.py](file:///c:/Users/KIIT/sherlog/environment/src/sherlog_env/faults/catalog.py) (`catalog_config_flip`, `payment_dependency_outage`, `bad_code_deploy`, `resource_leak`, `slow_dependency`, `resource_exhaustion`, `cascading_failure`, `noisy_red_herring`, `insufficient_evidence`).
* **Scenario Schema:** Pydantic schema in [schema.py](file:///c:/Users/KIIT/sherlog/environment/src/sherlog_env/scenarios/schema.py) defining fault types, root-cause service, key evidence, remediation actions, difficulty, and hard negative flags.
* **Benchmark Dataset:** 67 scenarios (`56 dev` and `11 held-out`) in [data/scenarios/](file:///c:/Users/KIIT/sherlog/data/scenarios/) with 67 corresponding multi-modal telemetry snapshots in [data/snapshots/](file:///c:/Users/KIIT/sherlog/data/snapshots/).
* **Runbook Corpus:** 13 operational runbooks located in [data/runbooks/](file:///c:/Users/KIIT/sherlog/data/runbooks/).
* **Manual Incident Walkthroughs:** Documented step-by-step query logs in [docs/manual_incident_investigations.md](file:///c:/Users/KIIT/sherlog/docs/manual_incident_investigations.md).
* **Single-Command CLI Checkpoint:** Executable via `uv run python -m sherlog_env.recorder`.

---

## CLI Usage (No External Task Runner Required)

All commands run directly through `uv` and standard Python modules:

### 1. Infrastructure Management
```bash
# Start OpenTelemetry microservices stack
docker compose -f infra/vendor/opentelemetry-demo/docker-compose.yml up -d

# Stop stack
docker compose -f infra/vendor/opentelemetry-demo/docker-compose.yml down

# Wipe volumes and reset state
docker compose -f infra/vendor/opentelemetry-demo/docker-compose.yml down -v
```

### 2. Single-Command Incident Checkpoint
Inject a fault archetype, await Prometheus alerts / telemetry bake, record snapshot JSON, and heal the environment in one command:
```bash
# List available archetypes
uv run python -m sherlog_env.recorder --list-archetypes

# Run checkpoint for a specific fault (e.g. config flip)
uv run python -m sherlog_env.recorder --archetype catalog_config_flip

# Run checkpoint with a custom scenario ID
uv run python -m sherlog_env.recorder --archetype resource_exhaustion --scenario-id incident_adservice_cpu_001

# Immediate environment heal (resets feature flags and clears container CPU limits)
uv run python -m sherlog_env.recorder --heal-only
```

### 3. Dataset Validation
```bash
# Validate all ground-truth scenarios against schema
uv run python -c "from sherlog_env.scenarios.schema import FaultScenario; from pathlib import Path; [FaultScenario.model_validate_json(p.read_text(encoding='utf-8')) for p in Path('data/scenarios').glob('*.json')]; print('All scenarios valid!')"
```

---

## Runbook Corpus Directory

| Runbook | Target Service / Trigger |
|---|---|
| [HighHttp500ErrorRate.md](file:///c:/Users/KIIT/sherlog/data/runbooks/HighHttp500ErrorRate.md) | Frontend HTTP 500 error spikes & downstream gRPC failures |
| [ServiceLatencySpike.md](file:///c:/Users/KIIT/sherlog/data/runbooks/ServiceLatencySpike.md) | p95 latency $>1500\text{ ms}$ anomaly investigation |
| [CpuSaturationWarning.md](file:///c:/Users/KIIT/sherlog/data/runbooks/CpuSaturationWarning.md) | Container CPU utilization $>80\%$ triage |
| [MemoryGrowthAnomaly.md](file:///c:/Users/KIIT/sherlog/data/runbooks/MemoryGrowthAnomaly.md) | Rapid monotonic memory growth & leak detection |
| [PaymentServiceFailure.md](file:///c:/Users/KIIT/sherlog/data/runbooks/PaymentServiceFailure.md) | Payment gateway charge rejection & gRPC error triage |
| [ProductCatalogFailure.md](file:///c:/Users/KIIT/sherlog/data/runbooks/ProductCatalogFailure.md) | Product catalog outage & feature flag rollback |
| [AdServiceHighCpu.md](file:///c:/Users/KIIT/sherlog/data/runbooks/AdServiceHighCpu.md) | AdService worker thread starvation & CPU limit scaling |
| [JvmGarbageCollectionThrashing.md](file:///c:/Users/KIIT/sherlog/data/runbooks/JvmGarbageCollectionThrashing.md) | Stop-the-world Full GC pauses & G1GC tuning |
| [RecommendationMemoryLeak.md](file:///c:/Users/KIIT/sherlog/data/runbooks/RecommendationMemoryLeak.md) | Python monotonically growing heap & cache failure |
| [CartServiceRedisExhaustion.md](file:///c:/Users/KIIT/sherlog/data/runbooks/CartServiceRedisExhaustion.md) | Cart service connection pool exhaustion & .NET errors |
| [CheckoutServiceUnavailable.md](file:///c:/Users/KIIT/sherlog/data/runbooks/CheckoutServiceUnavailable.md) | Transport-level connection refused & bad code rollback |
| [CascadingTrafficSurge.md](file:///c:/Users/KIIT/sherlog/data/runbooks/CascadingTrafficSurge.md) | Traffic floods, retry storms & rate limiting |
| [AmbiguousIncidentEscalation.md](file:///c:/Users/KIIT/sherlog/data/runbooks/AmbiguousIncidentEscalation.md) | Low confidence / insufficient evidence human escalation |

