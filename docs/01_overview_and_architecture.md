# Sherlog: Overview, Architecture & Workspace Layout

## 1. Summary

**Sherlog** is an autonomous incident-investigation agent. When a production alert fires in a microservice system, Sherlog investigates across logs, metrics, traces, deploy history, and runbooks, identifies the root cause with verifiable evidence, proposes a remediation (for example, a rollback), and waits for human approval before executing anything. It is evaluated against a labeled benchmark of 60–100 injected-fault scenarios so every claim about its performance is measured.

> Project name: `sherlog` `[TENTATIVE: alternatives considered: Rootline, Tracewright, Culprit, Nightshift, Pager Zero. Check GitHub/PyPI for name clashes before committing.]`

---

## 2. The Problem & Solution

### The Problem
When an alert fires in production, an on-call engineer manually investigates:
1. Read the alert and identify the affected service.
2. Check dashboards to see what changed and when.
3. Search logs across services around the incident time.
4. Check for recent deploys, config changes, or feature-flag flips.
5. Trace the request path to find which dependency is actually failing.
6. Search runbooks and past incidents for *"have we seen this before?"*
7. Form a hypothesis, test it, often discard it, repeat.
8. Decide on a fix (`rollback`, `restart`, `scale`, `config change`) and get approval.

Most of the time goes into **navigating and correlating** data spread across five or six tools, not into the fix itself. The core business metric is **MTTR** (mean time to resolve).

### The Solution
An agent that receives an alert and, within minutes, produces an **investigation report** containing:
* **Root cause:** Which service, what failed, why.
* **Evidence:** Exact log lines, metric anomalies, and deploy IDs, each independently verifiable.
* **Confidence level** and the **alternative hypotheses it ruled out**.
* **Proposed remediation** with the exact command, gated by human approval.
* **Memory update:** The incident is stored so the next similar one is faster.

### The Four Project Parts
| Part | What It Is |
|---|---|
| **1. The target system** | A microservice app that breaks in controlled ways (the "patient") |
| **2. Fault injector & eval set** | Scripts that inject known faults and label each scenario (the "answer key") |
| **3. The agent** | The investigator itself |
| **4. The harness** | Eval runner, tracing, cost tracking, red-team suite |

---

## 3. The Environment ("The Patient")

* **Target system:** OpenTelemetry Demo ("Astronomy Shop") — 10+ services in multiple languages, shipping with OpenTelemetry, Prometheus, Grafana, Jaeger, a load generator, and feature flags (`flagd`) for fault injection. *(In this repo, patched under `infra/vendor/opentelemetry-demo/`.)*
* **Deploy history:** Synthetic versioned event log (`service`, `version`, `timestamp`, `change_summary`, `config_diff`) interleaved with benign background deploys.
* **Runbook corpus:** 10–20 markdown runbooks in `data/runbooks/` (13 currently written).
* **Alerting:** Prometheus alert rules route through Alertmanager to a webhook.

### Fault Catalog (8–10 Fault Types, 60–100 Scenarios)

| Fault Type | Example | Why It's Hard |
|---|---|---|
| **Bad deploy** | New version has a bug in checkout/payment | Needs deploy-history correlation |
| **Resource leak** | Memory leak in recommendation/cart | Slow-building, needs metric trends |
| **Slow dependency** | GC pauses / DB query latency spikes | Symptom appears in a different service than the cause |
| **Dependency outage** | Payment service returns errors | Errors cascade upstream |
| **Config change** | Wrong feature flag, timeout, or pool size | Needs config/deploy diff |
| **Resource exhaustion** | CPU throttling, disk full | Metrics-led |
| **Cascading failure** | One slow service/flood triggers retry storms | Multiple plausible "causes" |
| **Noisy red herring** | Unrelated alarming log/deploy on healthy service | Tests whether the agent is fooled |
| **Insufficient evidence** | Ambiguous glitch with no backend root cause | Tests whether the agent escalates instead of guessing |

### Replayability
Evals run against **recorded telemetry snapshots** (`data/snapshots/`), not the live Docker system, so the same scenario yields identical data every run and score changes come from the agent, not noise. Tools expose one unified `TelemetryBackend` interface with two backends (live and `SnapshotTelemetryBackend` replay).

---

## 4. End-to-End Flow of an Incident

**Control flows down** (alert, plan, delegated tasks, tool calls). **Data flows up**, condensed at every layer (raw logs $\rightarrow$ tool-processed summary $\rightarrow$ sub-agent finding $\rightarrow$ hypothesis $\rightarrow$ report). **Feedback loops flow back** (verifier rejects, human rejects, tool error, failed post-fix check).

```text
Prometheus / Alertmanager fires
   │ webhook
   ▼
[0. GATEWAY (FastAPI)]  dedupe alert, create incident ID + trace ID,
                        enqueue job, start budget (tokens / $ / time)
   ▼
[1. INTAKE]             READS: semantic memory (service graph),
                        episodic memory (top-3 similar incidents),
                        procedural memory (playbook)
                        -> small, high-signal starting context
   ▼
[2. PLANNER / ORCHESTRATOR]  strong model: writes investigation plan +
                             hypothesis board (working memory)
   │ delegates (explicit task, output schema, tool list)
   ├──────────────┬──────────────┐
   ▼              ▼              ▼
Metrics        Logs          Deploys    [3. SUB-AGENTS] cheap model, fresh
agent          agent         agent      contexts, each runs its own ReAct loop
   │              │              │
   ▼              ▼              ▼
[tool layer: query -> PROCESS (truncate / cluster / summarize) -> sanitize]
   │              │              │
   ▼              ▼              ▼
Prometheus    Log backend   Deploy history   (data backends)
   │              │              │
   └──────────────┴──────────────┘
   │ structured findings (not raw data) with evidence IDs
   ▼
[4. SYNTHESIS]          updates hypothesis board; dispatches another round
                        if gaps remain (capped loop)
   ▼
[5. VERIFIER]           deterministic: cited log lines exist? cause precedes symptom?
                        then LLM critic: alternatives ruled out?
   │ fail -> back to 4 (backtrack with failure reason)
   │ pass
   ▼
[6. REMEDIATION]        proposes exact command (e.g. rollback payment -> v2.4.0)
   ▼
[POLICY LAYER (code)]   auto / ask / deny, validates args, checks budget
   ▼
[7. HITL GATE]          human sees exact command + evidence: approve / reject / edit
   │ reject -> feedback to 4
   │ approve
   ▼
[8. EXECUTOR]           scoped credentials, runs the action
   ▼
[9. POST-FIX CHECK]     did the metric recover? if not, loop
   ▼
[10. REPORT + MEMORY WRITE]  episodic (outcome), procedural (what worked),
                             semantic (new topology facts)

Cross-cutting on every step: tracing spans, budget guard, loop detection,
injection defenses on all tool output.
```

### Key Design Decisions
1. **Raw data never travels up.** Sub-agents absorb messy logs in isolated contexts; the orchestrator only sees schema-constrained findings. This gives context engineering and a security property at once (the quarantined-LLM pattern: the layer that can act never reads attacker-influenced raw text).
2. **Processing happens in the tool layer, not the model.** `query_logs` returns clusters and counts with an ID to expand, not thousands of raw lines.
3. **Deterministic checks before the LLM critic.** Cheaper and more reliable.
4. **Every loop has a cap** (sub-agent steps, synthesis rounds, backtracks, total budget), with a graceful `"insufficient evidence, escalating"` exit.
5. **The orchestrator never executes.** It proposes; the policy layer decides; the executor acts with separate credentials.

---

## 5. Repository Structure & Workspace Layout

### Target Monorepo Layout
```text
sherlog/
├── README.md                  # Case study (assembled from RESULTS.md at the end)
├── RESULTS.md                 # Running experiment log, one row per run
├── pyproject.toml             # Root uv workspace definition + shared tooling
├── .python-version            # Pins Python 3.12
├── uv.lock                    # Committed lockfile
├── infra/                     # Containerized stack (OTel Demo, Langfuse, Postgres/pgvector, sandbox)
├── environment/               # Phase 1: "the patient and the answer key" (dist: sherlog-env, import: sherlog_env)
│   └── src/sherlog_env/
│       ├── faults/            # Fault catalog & injectors
│       ├── scenarios/         # Schema, generator, dev/held-out split
│       ├── recorder/          # Snapshot & replay telemetry
│       └── deploy_history/    # Synthetic deploy/config-change source
├── agent/                     # Phases 2–5: core library (dist: sherlog, import: sherlog)
│   └── src/sherlog/
│       ├── loop.py            # From-scratch ReAct loop
│       ├── tools/             # ~6 tools + processing (clustering, truncation)
│       ├── context/           # Clearing, compaction, caching, scratchpad
│       ├── memory/            # Working, episodic, semantic, procedural
│       ├── orchestration/     # Planner, sub-agents, synthesis
│       ├── verification/      # Deterministic checks + LLM critic
│       ├── policy/            # Auto/ask/deny, budgets, scoped creds
│       ├── langgraph_impl/    # Framework port, kept beside the raw loop
│       ├── models.py          # Pydantic schemas: findings, hypotheses, reports
│       └── tracing.py         # Langfuse/OTel instrumentation
├── backend/                   # Phase 6 (deferred): thin FastAPI shell (dist: sherlog-api, import: sherlog_api)
│   └── src/sherlog_api/       # webhook.py, hitl.py, executor.py
├── evals/                     # Eval harness (dist: sherlog-evals, import: sherlog_evals)
│   └── src/sherlog_evals/     # runner.py, graders/, redteam/, reports/
├── data/                      # runbooks/, scenarios/ (versioned), snapshots/ (artifacts)
└── docs/                      # Architecture docs, manual investigations, phase plans
```

### Dependency Direction Rules
```text
evals   --> agent
evals   --> environment
backend --> agent
agent   --> (nothing internal)
```
* **`agent` must never import from `evals`, `backend`, or `environment`.** If it needs scenario data, it gets it through its `TelemetryBackend` tools, exactly as it would in production.
* **Why `agent` is its own library:** Three consumers need it—the API server (`backend`), the eval harness (`evals`), and the red-team suite.
* **Side-by-side implementations:** The raw Python loop and the LangGraph version live side by side and must pass the same eval suite.

### Containerized vs. Host Execution
* **Docker:** OTel Demo, Prometheus, Alertmanager, Jaeger/Grafana; later Langfuse, Postgres + `pgvector`, and Phase 6 execution sandbox.
* **Host (`uv run`):** `agent/`, `evals/`, `environment/` fault injectors, and `backend/` during dev iteration.
* **Security caution:** Never mount the Docker socket into the agent or backend container.
