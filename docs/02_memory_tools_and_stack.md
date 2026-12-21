# Sherlog: Memory Architecture, Tool Design & Tech Stack

## 1. Memory Architecture (All Four Types)

| Type | Meaning in Sherlog | Contents | Implementation | Lifetime |
|---|---|---|---|---|
| **Working** | State of the current investigation | Hypothesis board (`open`/`supported`/`refuted` + evidence IDs), plan checklist, confirmed facts | Pydantic object outside context (scratchpad tool / LangGraph state), compact render into context each step | One incident |
| **Episodic** | Specific past incidents | Alert, symptoms, root cause, evidence, remediation, approval, outcome, time-to-resolve, lessons | Vector store (`pgvector` or local store during dev) + metadata filters + keyword search; also exposed as `search_past_incidents` tool | Permanent |
| **Semantic** | Stable facts about the system | Service dependency graph (auto-built from traces), owners, SLOs, baselines, known quirks (red-herring filter) | Postgres tables / NetworkX graph + embedded runbooks; `get_service_graph` tool | Permanent, slowly updated |
| **Procedural** | How to investigate | Versioned markdown playbooks by alert type, tool-usage tips | Retrieved by alert type; updates proposed by a reflection step and human-approved | Permanent, carefully refined |

*(A fifth type, **parametric memory**, is knowledge baked into model weights. We don't build it, but should be able to name and distinguish it.)*

### Memory Pitfalls to Design For
1. **Memory poisoning:** Write to episodic memory only after outcome confirmation; tag records with a `verified` flag.
2. **Injection into memory:** Store structured fields and sanitized summaries, never raw log text.
3. **Staleness:** Store dates and versions; weight recency.
4. **Eval leakage:** Run evals in **cold** (empty memory) and **warm** (seeded only from training/`dev` scenarios) modes with a strict `held-out` set.
5. **Over-retrieval:** Cap at 2–3 retrieved incidents and measure whether memory helps or hurts.

---

## 2. Tool Design (Agent-Computer Interface)

**Target:** ~6 core, non-overlapping tools designed for how models succeed:

| Tool | Purpose |
|---|---|
| `query_logs` | Service-scoped log search returning clusters, counts, examples, and expand-IDs |
| `query_metrics` | Metric queries (PromQL-backed) with summarized trends and anomaly flags |
| `get_deploys` | Deploy/config-change history by service and time window |
| `search_runbooks` | Hybrid-search runbook retrieval |
| `get_service_graph` | Dependency neighbors, owners, baselines, known quirks |
| `propose_action` | Submits a remediation proposal to the policy layer (never executes) |

*(Plus `search_past_incidents` and a scratchpad tool for working memory `[TENTATIVE: counted separately from the core six]`.)*

### Tool Design Principles
* Fewer, higher-level tools over many thin wrappers.
* Descriptions are prompts: explicitly state **what** it does, **when** to use it, and **when not** to use it.
* Unambiguous parameters and `enum` constraints where possible.
* Token-efficient, human-readable output with `concise` vs. `detailed` modes.
* Errors written *for the model* so it can recover (telling it what failed and what to try next).
* Idempotent read tools; gated risky actions.
* **Iteration process:** Prototype $\rightarrow$ run realistic tasks $\rightarrow$ read transcripts $\rightarrow$ fix the tool (not just the prompt) $\rightarrow$ re-run evals.

---

## 3. Tech Stack

`[TENTATIVE items may change. Confirm versions at build time.]`

| Layer | Choice |
|---|---|
| **Language** | Python 3.12 |
| **Package / env management** | `uv` (workspace) |
| **Task runner** | Direct `uv run` / Python CLI *(brief originally listed `just`, omitted in this repo)* |
| **Target system** | OpenTelemetry Demo (pinned), `flagd` feature flags |
| **Telemetry** | OpenTelemetry, Prometheus, Alertmanager, Grafana, Jaeger |
| **Containers** | Docker + Docker Compose v2 |
| **Agent core** | From-scratch ReAct loop, then a LangGraph port `[TENTATIVE: or Claude Agent SDK / OpenAI Agents SDK for comparison]` |
| **LLM provider** | `[TODO: choose provider and models; plan a cheap model for triage/sub-agents and a strong model for planning/synthesis]` |
| **Schemas / validation** | Pydantic |
| **Memory stores** | Postgres + `pgvector` (episodic/semantic), structured files (procedural playbooks) *(lightweight local equivalents usable first during pure-agentic Phases 3–4)* |
| **Retrieval** | Hybrid BM25 + vector search with reranking |
| **Observability** | Langfuse (self-hosted) or Arize Phoenix, plus OpenTelemetry *(deferred until after Phase 5)* |
| **API / backend** | FastAPI (webhook receiver, HITL endpoints, executor) *(Phase 6 / deferred)* |
| **Evals** | Custom runner, outcome + trajectory graders, LLM-as-judge (calibrated), `pass^k` |
| **Sandbox (Phase 6)** | Hardened Docker, optionally gVisor or E2B |
| **Lint / test** | `ruff`, `pytest`, `pytest-asyncio` |
| **Frontend** | Optional, built last (small approval UI + trace view) |
