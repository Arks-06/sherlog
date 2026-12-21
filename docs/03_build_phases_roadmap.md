# Sherlog: Six Build Phases Roadmap

**Ordering principle:** Environment and measurement first, intelligence second, safety and polish last.

> **Note on Execution Order:** Phase 1 is already complete. Per the current learning plan, Phases **2 (Agent Loop), 3, 4, and 5** are being built and learned **purely inside `agent/` against frozen snapshots** first; surrounding infrastructure (Langfuse/Phoenix trace dashboards, Postgres containers if deferred, `backend/` FastAPI server, and Phase 6 sandboxing/red-teaming) will be added after the agentic core is complete.

---

## Phase Summary

| Phase | Theme | Main Skills | Headline Output |
|---|---|---|---|
| **1** | Environment and answer key | Fault injection, dataset design | Replayable scenarios, dev/held-out split *(Complete)* |
| **2** | Baseline and tracing | Agent loop, observability, eval v1 | Baseline score and trace dashboard *(Current: Agent loop)* |
| **3** | Tools and context | Tool design, context engineering | Ablation table 1 |
| **4** | Memory and retrieval | 4 memory types, agentic RAG | Memory ablation table |
| **5** | Orchestration and verification | ReAct, planning, sub-agents, verifiers, LangGraph | Verifier and multi-agent ablation |
| **6** | Safety and final evals | Security, HITL, cost, `pass^k` | Held-out results, ASR table, demo |

---

## PHASE 1: The Patient and the Answer Key *(Complete)*

**Goal:** Build everything the agent will investigate, with **zero agent code**. One command injects a fault, waits for the alert, snapshots the telemetry, and saves it with a label of the true root cause.

* **Built:**
  1. Repo scaffold (`pyproject.toml`, `infra/`, `environment/`).
  2. OTel Demo running with logs, metrics, traces, load generator.
  3. Deploy-history source and 13 markdown runbooks (`data/runbooks/`).
  4. Alert rules (`alert_rules.yml`).
  5. 9 fault archetypes (`environment/src/sherlog_env/faults/catalog.py`).
  6. Pydantic scenario schema (`environment/src/sherlog_env/scenarios/schema.py`).
  7. Recorder (`snapshot.py`, `cli.py`) and deterministic replayer (`SnapshotTelemetryBackend` in `replayer.py`).
  8. 67 scenarios (`56 dev`, `11 held-out`) in `data/scenarios/` + `data/snapshots/`.
  9. 4 manual incident investigations documented in `docs/manual_incident_investigations.md`.

---

## PHASE 2: Naive Baseline Agent and Tracing *(Current Focus: Agent Loop)*

**Goal:** Build the dumbest version that could work, on purpose, plus the instrumentation to measure it.

### Prerequisites
* Phase 1 complete (replayable scenarios with labels).
* LLM provider API key and chosen models.
* `agent/` and `evals/` workspace members created.
* *(Deferred for pure-agentic focus: Langfuse/Phoenix tracing container.)*

### What We Build
1. **From-scratch ReAct loop:** Messages, tool calls, step cap, token and cost counters (no framework).
2. **Crude tools:** Raw `query_logs`, `query_metrics`, `get_deploys` with unprocessed outputs, behind the `TelemetryBackend` interface.
3. **Tracing:** Capturing every LLM call, tool call, token count, and latency.
4. **Eval runner v1:** Runs the agent over `dev` scenarios, grades root-cause service and fault type against the answer key, records accuracy, cost, and latency.
5. **Hand-read 10 failure transcripts** to categorize failure modes.

### Expected Outcome
* A baseline score (expect it to be poor, around 15–45%).
* A categorized list of failure modes from transcript review and a first `RESULTS.md` row.

---

## PHASE 3: Tool Redesign and Context Engineering

**Goal:** Fix the agent's interface to the world and its working context. This phase usually produces the biggest accuracy/cost jump.

### Prerequisites
* Phase 2 baseline and transcript data (to know which failures come from tools vs. context).
* Understanding of token budgets and context rot (quality degrades before the window fills).
* Eval runner able to re-run quickly after each change.

### What We Build
1. **Tool redesign down to ~6 tools:** Model-oriented descriptions, unambiguous parameters, errors written for recovery (plus exposing `get_traces` / `get_service_graph` / `search_runbooks`).
2. **Tool-layer processing:** Log clustering and summarization, pagination, truncation with "how to get more" hints, `concise` vs. `detailed` modes.
3. **Context layers, one at a time:** Output caps, stale-result clearing, compaction (summarize at ~70–80% of budget), scratchpad / hypothesis board (working memory).
4. **Prompt caching** with a stable prefix (stable content first, dynamic content last).
5. **Re-run evals after every individual change.**

### Expected Outcome
* Redesigned tool set with documented rationale + Working memory implemented.
* **Ablation Table 1:** Baseline, `+tool redesign`, `+truncation`, `+clearing`, `+compaction`, `+scratchpad`, each with accuracy, tokens, and cost.

---

## PHASE 4: Memory and Agentic Retrieval

**Goal:** Give the agent knowledge and experience, and let it decide what to retrieve.

### Prerequisites
* Phase 3 complete (stable tools and context handling).
* Training (`dev`) scenarios available to seed memory (never `held-out` scenarios).
* Runbook corpus from Phase 1 (`data/runbooks/`).
* *(Postgres + `pgvector` container, or lightweight local vector/BM25 store if deferring Docker.)*

### What We Build
1. **Semantic memory:** Service graph auto-built from traces, baselines, known quirks (red-herring filter).
2. **Runbook retrieval:** Hybrid (keyword + vector) search with reranking, exposed as `search_runbooks` so the agent chooses whether and what to retrieve.
3. **Episodic memory:** Incident records with metadata filters, written only after confirmed outcomes; exposed as `search_past_incidents`.
4. **Procedural memory:** Versioned playbooks retrieved by alert type, with a human-gated update path.
5. **Agentic retrieval judgment:** Query rewriting and a *"do I have enough?"* check.
6. **Cold vs. warm evals** and per-memory-type ablation.

### Expected Outcome
* All four memory types implemented and wired into intake and tools.
* **Memory Ablation Table** (`none`, `+semantic`, `+episodic`, `+procedural`).
* A repeat-incident experiment showing whether the second occurrence is faster and cheaper, plus documented memory pitfalls.

---

## PHASE 5: Orchestration, Verification, and Self-Correction

**Goal:** Add structure and quality control.

### Prerequisites
* Phase 4 complete (memory and retrieval working).
* Baseline single-agent numbers on the `dev` set to compare against.
* Familiarity with LangGraph (state, checkpointing, interrupts).

### What We Build
1. **Planner step:** Investigation plan written before the ReAct loop.
2. **Parallel sub-agents** (`metrics`, `logs`, `deploys`) with isolated contexts, explicit task briefs (objective, output format, tools, boundaries), and schema-constrained findings.
3. **Verifier:** Deterministic checks first (cited log lines exist? cause precedes symptom?), then an LLM critic (alternatives ruled out?).
4. **Self-correction:** Backtracking when the verifier fails, loop caps, and an `"insufficient evidence, escalate"` exit.
5. **LangGraph port** with checkpointing and interrupts; document what the framework provided vs. the from-scratch version.
6. **Honest single- vs. multi-agent comparison** on the `dev` set.

### Expected Outcome
* Planner, sub-agents, verifier, and backtracking working end to end.
* **Orchestration/Verification Ablation Table**, hallucinated-evidence rate before/after verifier, and LangGraph implementation passing the same eval suite as the raw loop.

---

## PHASE 6: Safety, HITL, Optimization, and Final Evaluation *(After Agentic Core)*

**Goal:** Make it safe, cheap, and rigorously measured; finish the agent, backend shell, and full eval harness.

### Prerequisites
* Phase 5 complete (full orchestration and verification).
* `backend/` member wired (`FastAPI`) and sandbox image defined in `infra/sandbox/`.
* `held-out` set still completely untouched.

### What We Build
1. **Policy layer:** `auto` / `ask` / `deny` tiers, read-only defaults, scoped credentials, budgets, audit log.
2. **HITL gate:** Approval showing the exact command, with approve/reject/edit and rejection feeding back into the loop.
3. **Executor and post-fix check:** Run the approved action with separate credentials, then confirm metric recovery.
4. **Injection red-team suite:** 30–50 payloads planted in log lines, deploy messages, and runbooks; measure attack success rate (ASR) and utility before/after defenses (privilege separation, spotlighting, egress control, approval gate).
5. **Optimization:** Model routing (cheap for triage, strong for synthesis), parallel tool calls, final cost-per-incident and latency.
6. **Eval harness completion:** `pass^k` reliability, trajectory metrics, LLM-judge calibration, CI regression suite.
7. **Single run on the `held-out` set**, then freeze and report.
8. **Deliverables:** Containerized demo mode, README case study with failure analysis, 90-second demo video, blog post.
