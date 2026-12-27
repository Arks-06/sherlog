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
| **Phase 4a: + Working Memory & Agentic RAG** | — | — | — | — | — | — | — | — | — | — | *Pending: hypothesis board + `search_runbooks`.* |
| **Phase 4b: + Semantic / Episodic / Procedural** | — | — | — | — | — | — | — | — | — | — | *Pending: service graph + past incidents + playbooks (cold vs. warm).* |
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
