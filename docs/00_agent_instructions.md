# Sherlog: Agent Instructions & Current Status

> **How to use this file:** Reference or paste this at the start of a new chat, then add your specific question or task at the bottom. Update **Current Status** whenever you finish a milestone so every new session starts with accurate context. Anything marked `[TENTATIVE]` is an unlocked decision, and anything marked `[TODO]` is for you to fill in.

---

## 0. Instructions for the Assistant Reading This

You are helping build the **Sherlog** project described across `docs/00_agent_instructions.md` through `docs/04_experiments_and_resume.md`. Please follow these rules:

* **Source of truth:** Treat these docs as the source of truth for scope, structure, and decisions. If a request contradicts them, point out the conflict before proceeding.
* **Respect the current phase & learning order:** Do not push toward later-phase or deferred surrounding-infra work unless explicitly asked.
* **Agentic-first execution order (active constraint):**
  * **Active focus:** Build and learn the pure Agentic AI core in `agent/` first, running against frozen Phase 1 snapshots (`SnapshotTelemetryBackend`):
    1. **Phase 2 (Agent Loop only):** From-scratch ReAct loop, tool-calling, structured output, step/token budgets.
    2. **Phase 3 (Tools & Context):** Tool redesign (~6 tools), context engineering, compaction, Ablation Table 1.
    3. **Phase 4 (Memory & Retrieval):** All 4 memory types + Agentic RAG over `data/runbooks/` (lightweight/local stores first if preferred), Memory Ablation Table.
    4. **Phase 5 (Orchestration & Verification):** Planner, parallel sub-agents, deterministic + LLM verifier, LangGraph port, Verifier & Multi-Agent Ablation.
  * **Deferred until after Phase 5:** Trace dashboards (Langfuse/Phoenix), `backend/` FastAPI webhook/HITL server, Docker sandboxing, and Phase 6 red-teaming/final polish.
* **Measured, honest engineering:** One change per experiment, results logged, negative results reported honestly.
* **Practical & concrete:** Give concrete code, schemas, and commands rather than generic advice.
* **Call out traps:** Be direct if an idea is a scope trap, over-engineered, or likely to hurt the project's credibility.
* **Keep conventions:** Preserve dependency direction (`agent` never imports `evals`, `backend`, or `environment`) and `uv` workspace conventions.
* **Goal optimization:** The author is a student building this to get into AI/agent startups. Optimize for **depth, measurability, and interview-defensibility** over feature breadth.

---

## 1. Project & Personal Goals

### Project Goals
1. Build an incident-investigation agent that reaches a measured, honestly reported root-cause accuracy on a labeled benchmark of 60–100 injected-fault scenarios, with the `held-out` set used **exactly once**.
2. Demonstrate **measured causal impact** of each technique through ablation tables (accuracy, cost, latency per change).
3. Show reliability (`pass^k`), verification (hallucinated-evidence rate), and security (attack success rate before and after defenses).
4. Ship a reproducible, one-command demo with a README case study, failure analysis, and demo video.

### Personal Goals
1. Develop and be able to **defend in interviews** the core skills of production agentic engineering, not just use libraries.
2. Land internships at AI/agent startups by presenting measured before/after results rather than a feature list.
3. Publish artifacts that signal engineering maturity: public eval methodology, honest negative results, and at least one blog post on a real finding.
4. Be able to answer, with evidence: why these tools, what was cut, what failed, how the eval avoids overfitting, how this differs from real production, and what happens when a log line contains an injection.

---

## 2. The "Agentic AI Gauntlet" Mapping

| Skill | How It Shows Up in Sherlog |
|---|---|
| **Agentic RAG** | Agent picks among logs, metrics, deploys, runbooks, and memory; writes its own queries; never loads raw logs wholesale; decides when it has enough |
| **Memory management** | All four types: working (hypothesis board), episodic (past incidents), semantic (service graph and baselines), procedural (playbooks); with cold/warm ablations |
| **Evals** | 60–100 scenarios, dev/held-out split, outcome and trajectory metrics, `pass^k`, hallucinated-evidence rate, LLM-judge calibration, CI regression suite |
| **Observability and tracing** | Every LLM call, tool call, retrieval, token count, and latency traced; agent instrumented with the same OTel stack it investigates; failures become new eval cases |
| **Context engineering** | Tool-layer log clustering, truncation with pagination, compaction, scratchpad, prompt caching, sub-agent context isolation |
| **Orchestration** | From-scratch ReAct, plan-before-execute, parallel sub-agents, LangGraph port, honest single- vs. multi-agent comparison |
| **Verification and self-correction** | Deterministic evidence and timestamp checks, LLM critic, backtracking with loop caps, "insufficient evidence" exit |
| **Tool design** | ~6 non-overlapping tools, model-oriented descriptions, recoverable errors, tool-redesign ablation |
| **Security, guardrails, HITL** | Read-only default, auto/ask/deny policy, exact-command approval gate, scoped credentials, injection red-team via log content, sandboxing |
| **Cost and latency** | Model routing, prompt caching, parallel tool calls, cost-per-incident reporting |

---

## 3. Global Experiment Rules

1. **Never change two things at once.** One technique per eval run.
2. **Touch the `held-out` set exactly once**, at the end of Phase 6.
3. **Keep `RESULTS.md` updated:** a row per experiment (what changed, accuracy, cost, latency, one line on what was learned).

---

## 4. Scope Control

* **Must-have (core):** Environment with 8+ fault types and 60+ scenarios; single ReAct agent with ~6 tools; eval harness and baseline; tracing; ablations for tool redesign, context management, verifier, routing; HITL gate on remediation; injection test via log poisoning.
* **Strong additions:** Parallel sub-agents with a comparison; episodic memory that measurably speeds up repeats; LangGraph port.
* **Scope traps (skip):** Polished UI (a CLI plus Langfuse UI is enough; a short screen recording matters more); real cloud deployment; fine-tuning; supporting every observability vendor.

---

## 5. Current Status (Updated to Actual Repo State)

* **Current phase:** **Phase 4 Complete — Ready for Phase 5 (Orchestration, Sub-Agents & Verification)**.
* **Completed so far:**
  * **Phase 1 complete:** Patched OpenTelemetry Demo under `infra/vendor/opentelemetry-demo/`, 9 fault archetypes in `environment/src/sherlog_env/faults/catalog.py`, synthetic deploy history, 13 runbooks in `data/runbooks/`, 67 scenarios (`56 dev`, `11 held-out`) in `data/scenarios/`, 67 frozen snapshots in `data/snapshots/`, 4 manual incident walkthroughs in `docs/manual_incident_investigations.md`, and `SnapshotTelemetryBackend` replayer (`environment/tests/test_replayer.py` passing 5/5).
  * **Phase 2 complete:** From-scratch ReAct loop (`agent/src/sherlog/loop.py`), crude baseline tools (`crude.py`), `IncidentReport` & trajectory schemas (`models.py`), `TelemetryBackend` protocol (`tools/backend.py`), OpenAI/Groq LLM adapter (`llm/`), `evals/` runner/grader/report, and 9-scenario baseline logged in `RESULTS.md` (`0.0%` Full Diag, `50.8%` zero-signal rate).
  * **Phase 3 complete:** Engineered ACI tools (`engineered.py`: `get_traces`, `service` enum, semantic summaries, actionable hints), prompt framing (`context/prompts.py`), context clearing/compaction (`context/compaction.py`), live `--verbose` tracing, and 3a/3b/3c ablations logged in `RESULTS.md` (`36/36` workspace tests passing).
  * **Phase 4 complete:** Working memory (`memory/working.py`), semantic memory & Postgres/`pgvector` hybrid RAG (`memory/semantic.py`, `infra/docker-compose.memory.yml` on `127.0.0.1:5544`, `data/memory/service_graph.json`, `index_runbooks.py`), episodic memory (`memory/episodic.py`, `seed_episodic.py` seeding `46` non-eval `dev` incidents with leakage guard), procedural memory (`memory/procedural.py`, `data/memory/procedural_rules.md`), background-noise demotion in `get_traces`, stack-frame filtering in `query_logs`, `detailed` trace cap (`10 -> 5`), nullable `service` schemas, 1-line deterministic compaction digests (`compaction.py`), tighter framed prompt (`prompts.py`), step-budget nudges, and `51/51` workspace tests passing. Phase 3c v2 (`phase3c_v2_dev.jsonl`) and Phase 4a–4c v1/v2 (`phase4abc_dev.jsonl`, `phase4abc_v2.jsonl`) logged in `RESULTS.md` — v2 doubled submissions (`33.3% -> 66.7%`), restored `33.3%` Action Acc, and eliminated `max_tokens`/`413` errors (`0.0%` Service Acc / Step-12 rushing now points cleanly to Phase 5).
* **Decisions locked:**
  * Project/import name: `sherlog` / `sherlog_env` / `sherlog_evals`.
  * Replay approach: Frozen JSON snapshots via `SnapshotTelemetryBackend`.
  * Task runner: Direct `uv run` / Python CLI commands (`justfile` intentionally omitted).
  * Execution strategy: Pure-agentic components first (Phases 2 loop $\rightarrow$ 3 $\rightarrow$ 4 $\rightarrow$ 5) on frozen snapshots; surrounding infra/dashboards/FastAPI/Phase 6 deferred until after Phase 5.
* **Open questions:** `[TODO: lock LLM model choices for cheap triage/sub-agents vs. strong planner/synthesizer]`
* **Last experiment logged in `RESULTS.md`:** Phase 4a–4c v2 (`66.7%` Submitted, `33.3%` Action Acc, `11.1%` Category Acc, `0.0%` Full Diag, `54,875.8` mean tokens, `0` `max_tokens`/`413`).
* **Current blockers:** None.

---

## 6. How to Start a New Chat With This Context

Paste this file (or reference `docs/00_agent_instructions.md`), then add your task:
* *"I am on Phase [N]. Give me a day-by-day task list."*
* *"Write the tool specs (names, descriptions, JSON schemas, error messages) for the six core tools."*
* *"Review my `[file/design/results]` against the project goals and tell me what to fix."*
* *"Help me debug: `[describe problem, paste logs/errors]`."*
* *"Design the eval harness for Phase [N], including graders and metrics."*
* *"Draft the README / blog post / resume bullets from my current `RESULTS.md`."*
