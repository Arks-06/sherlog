# Sherlog Experiment & Ablation Log

> **Rules:** One technique per experiment. Every row is measured on the **`dev`** split (`held-out` is touched once at the very end). Negative results are logged honestly.

---

## Main Ablation Table (`dev` Stratified — 1 Scenario per Fault Type, $N=9$)

| Version | Full Diag | Service Acc | Category Acc | Action Acc | Submission | Zero-Signal Rate | Mean Steps | Mean Tokens | Med Latency | Checkpoint | Key Takeaway |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| **Phase 2: Crude Baseline** | 0.0% | 22.2% | 11.1% | 33.3% | 77.8% | 50.8% | 7.33 | 17,811.0 | 54,462.3 ms | [phase2_baseline_dev.jsonl](evals/results/phase2_baseline_dev.jsonl) | 5/7 submissions blamed `frontend` (no `get_traces`); `22` empty `[]` + `8` errors from guessed service names and raw HTTP metrics on gRPC services. |
| **Phase 3a: + Engineered Tools (ACI)** | 11.1% | 11.1% | 22.2% | 33.3% | 77.8% | 0.0% | 8.00 | 25,831.9 | 55,994.6 ms | [phase3a_aci_dev.jsonl](evals/results/phase3a_aci_dev.jsonl) | Zero-signal rate dropped `50.8% -> 0.0%` (`0` errors, `0` silent `[]`s); solved `003_dev`, but minimal prompt still locked onto `frontend /500` noise. |
| **Phase 3b: + Prompt Framing** | 0.0% | 0.0% | 0.0% | 22.2% | 22.2% | 2.7% | 8.67 | 38,123.7 | 114,062.7 ms | [phase3b_prompt_dev.jsonl](evals/results/phase3b_prompt_dev.jsonl) | Fixed cluster-wide triage (`get_traces()` + `get_deploys()`), but thorough 9–10 step runs hit `40,000` `max_tokens` (`7/9`) before submitting. |
| **Phase 3c: + Context Compaction** | 0.0% | 0.0% | 0.0% | 0.0% | 0.0% | 19.6% | 12.00 | 46,038.6 | 187,871.4 ms | [phase3c_compact_dev.jsonl](evals/results/phase3c_compact_dev.jsonl) | Eliminated `max_tokens` (`0/9`), but compacting at `3,800` tokens caused amnesia—agent re-fetched `get_traces`/`get_deploys` and hit `max_steps=12` (`9/9`), motivating Phase 4 Working Memory. |
| **Phase 3c v2: Lean Prompt + 1-Line Digests + Caps** | 0.0% | 0.0% | 0.0% | 22.2% | 22.2% | 12.9% | 11.89 | 43,538.0 | 115,594.0 ms | [phase3c_v2_dev.jsonl](evals/results/phase3c_v2_dev.jsonl) | 9/9 completed cleanly (`0` `max_tokens`, `0` `413`); tokens `-2.5k` vs. 3c v1, submissions `0.0% -> 22.2%`, but `7/9` still hit `max_steps=12`. |
| **Phase 4a–4c: + Working Memory, Semantic RAG & Episodic** | 0.0% | 0.0% | 11.1% | 0.0% | 33.3% | 13.6% | 11.33 | 59,028.4 | 209,030.7 ms | [phase4abc_dev.jsonl](evals/results/phase4abc_dev.jsonl) | Plumbing worked (`service_graph` 9/9, `search_runbooks` 7/9, `0` truncations), but context bloat hit `60k` `max_tokens` (3/9), `max_steps=12` (2/9), and Groq's `8k` single-request TPM cap on `006_dev` (`413`, 8,044 tok). |
| **Phase 4a–4c v2: + Digests, Noise/Stack Filter & `0.75` Cutoff** | 0.0% | 0.0% | 11.1% | 33.3% | 66.7% | 14.9% | 12.00 | 54,875.8 | 171,471.0 ms | [phase4abc_v2.jsonl](evals/results/phase4abc_v2.jsonl) | Submissions doubled (`33.3% -> 66.7%`), Action Acc `0.0% -> 33.3%`, `-4.2k` tokens, `-37.6s` latency, `0` `max_tokens`/`413`; all 6 submissions still rushed on Step 12 with `0.0%` Service Acc. |
| **Phase 4d: + Procedural Memory** | — | — | — | — | — | — | — | — | — | — | *Implemented (`procedural_rules.md`); tested only on `scenario_001_dev` (`--limit 1`).* |
| **Phase 5a: + Verifier & Self-Correction** | — | — | — | — | — | — | — | — | — | — | *Pending: deterministic evidence checks + LLM critic.* |
| **Phase 5b: + Planner / Sub-Agents (LangGraph)** | — | — | — | — | — | — | — | — | — | — | *Pending: isolated specialist sub-agents + LangGraph port.* |

---

## Detailed Experiment Notes

### 1. Phase 2: Crude Baseline (`evals/results/phase2_baseline_report.md`)
* **Date:** 2026-12-21
* **Setup:** From-scratch ReAct loop (`agent/src/sherlog/loop.py`), crude raw tools (`query_metrics`, `query_logs`, `get_deploys`, `submit_report`), `max_steps=12`, `max_tokens=40,000`, `max_output_chars=12,000`.
* **Results ($N=9$):** `Full Diag=0.0%`, `Service Acc=22.2%` (2/9: `Cascading failure`, `Resource exhaustion`), `Category Acc=11.1%` (1/9: `Bad deploy`), `Action Acc=33.3%`, `Submission=77.8%` (7/9), `Esc P/R=N/A / 0.0%`, `Truncations=0`.
* **Failure modes observed:**
  1. **Proxy trap (`frontend`):** Without `get_traces`, 5/7 submitted runs stopped at `frontend` instead of tracing downstream to `adservice` or `paymentservice`.
  2. **Silent `[]` & name guessing:** No `service` enum or recovery hints caused `22` empty `[]` responses (`50.8%` zero-signal observability call rate).
  3. **Premature `bad_deploy` guesses & missed escalation:** `scenario_005_dev` (`Insufficient evidence`) guessed `frontend` / `bad_deploy` / `rollback` instead of escalating.
  4. **Category confusion:** `scenario_003_dev` (`Resource exhaustion`) found `adservice` + `scale` but misclassified `resource_saturation` as `slow_dependency`.

### 2. Phase 3a–3c: Tools & Context Engineering (`evals/results/phase3*.jsonl`)
* **Date:** 2026-12-26
* **3a (`--tools engineered --prompt minimal --context none`):** Zero-signal rate dropped `50.8% -> 0.0%`, Category Acc doubled (`11.1% -> 22.2%`), and `scenario_003_dev` reached `100%` Full Diag.
* **3b (`--tools engineered --prompt framed --context none`):** Agent switched to cluster-wide `get_traces()` / `get_deploys()`, but thoroughness drove tokens to `41k–45k` in 9–10 steps (`7/9` `max_tokens`).
* **3c (`--tools engineered --prompt framed --context compact`, `--max-tokens 60000`):** Compaction eliminated `max_tokens` (`0/9`), but collapsing Steps 1–2 at `3,800` prompt tokens caused **compaction amnesia**—the agent found smoking guns (`002_dev` Step 4, `023_dev` Step 8) and then forgot earlier observations, re-calling `get_traces`/`get_deploys` until `max_steps=12` (`9/9`). This directly motivates **Phase 4 Working Memory**.

### 3. Phase 4a–4d: Memory & Agentic RAG (`evals/results/phase4abc_dev.jsonl`)
* **Date:** 2026-12-30
* **Components built:**
  * **4a Working Memory (`agent/src/sherlog/memory/working.py`):** Harness-managed `WorkingMemory` recording checked calls automatically to prevent duplicate loops (`update_scratchpad` schema removed from LLM tool list after it went unused).
  * **4b Semantic Memory & Agentic RAG (`agent/src/sherlog/memory/semantic.py`, `infra/docker-compose.memory.yml`, `infra/postgres/init.sql`, `data/memory/service_graph.json`, `evals/src/sherlog_evals/index_runbooks.py`):** Postgres + `pgvector` (`127.0.0.1:5544`) hybrid search (HNSW `vector(384)` via `BAAI/bge-small-en-v1.5` + `tsvector` GIN + RRF), plus `get_service_graph` with service `quirks` surfaced in the overview.
  * **4c Episodic Memory (`agent/src/sherlog/memory/episodic.py`, `evals/src/sherlog_evals/seed_episodic.py`):** Seeded `46` non-eval `dev` incidents (excluding the 9 stratified eval scenarios and all `held-out` scenarios) into Postgres `episodic_incidents` with `exclude_scenario_id` leakage guard and `min_score=0.55`; auto-retrieved top-2 before Step 1.
  * **4d Procedural Memory (`agent/src/sherlog/memory/procedural.py`, `data/memory/procedural_rules.md`):** Version-controlled distilled heuristics loaded via `--procedural-memory`.
* **Harness fixes discovered during Phase 4 iteration:**
  * Raised `compact_prompt_tokens` default `3,800 -> 7,500` (`--compact-threshold`) so Step 1–2 observations weren't immediately compacted away.
  * Allowed `null` on optional `service` schema fields (`["string", "null"]`, enum includes `None`) to stop Groq 400 `MALFORMED_TOOL_SYNTAX` rejections.
  * Added `_is_known_noise_trace()` in `engineered.py` to tag and demote `flagd.evaluation.v1.Service/EventStream` (`rpc.grpc.status_code=14`) and `metadata.google.internal` DNS errors instead of letting them hijack `get_traces`.
  * Added transient step-budget countdown nudges at 2 steps and 1 step remaining in `loop.py`.
  * Fixed `FastEmbedder` call in `PgVectorEpisodicStore` (`self._embedder.embed`).
  * Moved Postgres host port `5432 -> 5433 -> 5440 -> 127.0.0.1:5544` to resolve Windows port/IPv6 conflicts.
* **Results ($N=9$, 4a–4c, `phase4abc_dev.jsonl`):** `Full Diag=0.0%`, `Service Acc=0.0%`, `Category Acc=11.1%` (`009_dev`), `Action Acc=0.0%`, `Submission=33.3%` (`3/9`, all on Step 12), `Zero-Signal Rate=13.6%` (`11/81`), `Mean Steps=11.33`, `Mean Tokens=59,028.4`, `Med Latency=209,030.7 ms`, `Truncations=0`.
* **Key findings:**
  1. **Single-agent context ceiling:** Stacking memory + framed prompts into one serial ReAct loop pushed mean cost to `59.0k` tokens (`3.3x` Phase 2, `2.3x` Phase 3a). Runs terminated via `max_tokens=60k` (`3/9`: `003`, `008`, `023`), `max_steps=12` (`2/9`: `002`, `005`), and Groq `413` single-request `8,000` TPM cap (`1/9`: `006_dev` hit `8,044` tokens at Step 9).
  2. **Episodic anchoring & unverified claims:** On an earlier `--limit 1` `4a–4d` test (`scenario_001_dev`), auto-retrieval pulled two `Cascading failure` incidents (`019_dev`, `020_dev`), anchoring the agent on `frontend` and leading to an early `no_determinable_cause` submission that claimed backend services had no memory/CPU anomalies without querying them.
  3. **Implication for Phase 5:** Splitting investigation into **parallel specialist sub-agents** (small focused prompts under `8k` TPM) plus a **deterministic Verifier** (rejecting unverified `ruled_out_hypotheses`) is the right architectural next step.

### 4. Shared-Core Hardening: Phase 3c v2 & Phase 4a–4c v2 (`evals/results/phase3c_v2_dev.jsonl`, `phase4abc_v2.jsonl`)
* **Date:** 2026-12-31
* **Changes applied:**
  * Deterministic 1-line tool digests (`_build_tool_digest()` in `agent/src/sherlog/context/compaction.py`) keeping all deploys (with `*` for config changes), non-flat metric series (up to 6), and `FATAL`/`ERROR` log clusters (up to 5) instead of blind stubs; raised `prepare_context_messages()` default `compact_prompt_tokens` to `5,500`.
  * Slimmer `engineered.py` payloads: filtered noisy `.next/server/chunks` / `turbopack` stack-trace frames in concise `query_logs` output and capped `get_traces(detail_level="detailed")` from `10 -> 5` traces.
  * Tightened `_build_framed_prompt()` in `agent/src/sherlog/context/prompts.py` by ~35%.
* **Results ($N=9$):**
  * **3c v2 (`phase3c_v2_dev.jsonl`):** `0` `max_tokens`, `0` `413`, `22.2%` Submitted (`008`, `009`), `22.2%` Action Acc, `43,538.0` mean tokens, `12.9%` Zero-Signal Rate (`13/101`), `7/9` `max_steps=12`.
  * **4a–4c v2 (`phase4abc_v2.jsonl`, `--episodic-min-score 0.75`):** `66.7%` Submitted (`2x` vs. v1), `33.3%` Action Acc (`001`, `006`, `009`), `11.1%` Category Acc (`006`), `54,875.8` mean tokens (`-4.2k`), `171,471.0 ms` med latency (`-37.6s`), `14.9%` Zero-Signal Rate (`13/87`), `0` `max_tokens`, `0` `413`, `0` truncations.
  * *(Note: An intermediate 16-step / 90k-token run `phase4abc_tuned_dev.jsonl` confirmed raising step limits alone is counterproductive: `3/9` burned all 16 steps/`80k–90k` tokens without submitting and `5/9` hit Groq quota `llm_error`.)*
* **Takeaway:** All single-agent plumbing/context/reliability issues are now solved. Every remaining error (`0.0%` Service Acc, all 6 submissions rushed on Step 12, `005_dev` guessing `paymentservice` instead of escalating) is purely an **orchestration & verification** gap for **Phase 5**.
