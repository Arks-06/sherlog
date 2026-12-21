from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from dotenv import load_dotenv
from sherlog.llm.models import ModelConfig, ProviderEndpoint
from sherlog.loop import run_react_loop
from sherlog_env.recorder.replayer import SnapshotTelemetryBackend
from sherlog_env.scenarios.schema import FaultScenario

from sherlog_evals.grader import ScenarioGrade, grade_run, summarize_grades

load_dotenv(".env")

REPO_ROOT = Path(__file__).resolve().parents[3]
SCENARIOS_DIR = REPO_ROOT / "data" / "scenarios"
SNAPSHOTS_DIR = REPO_ROOT / "data" / "snapshots"


def discover_dev_pairs(
    scenarios_dir: Path = SCENARIOS_DIR,
    snapshots_dir: Path = SNAPSHOTS_DIR,
) -> list[tuple[FaultScenario, Path]]:
    """Return sorted (FaultScenario, snapshot_path) pairs strictly from the dev split."""
    pairs: list[tuple[FaultScenario, Path]] = []
    for scen_path in sorted(scenarios_dir.glob("*_dev.json")):
        snap_path = snapshots_dir / scen_path.name
        if not snap_path.exists():
            continue
        raw = json.loads(scen_path.read_text(encoding="utf-8"))
        scenario = FaultScenario.model_validate(raw)
        if scenario.split != "dev":
            raise ValueError(f"Refusing non-dev scenario in dev runner: {scenario.scenario_id}")
        pairs.append((scenario, snap_path))
    return pairs


def select_stratified_pairs(
    pairs: list[tuple[FaultScenario, Path]],
    per_fault_type: int,
) -> list[tuple[FaultScenario, Path]]:
    """Deterministically select up to `per_fault_type` dev scenarios per fault_type."""
    if per_fault_type < 1:
        raise ValueError("per_fault_type must be >= 1")
    counts: dict[str, int] = {}
    selected: list[tuple[FaultScenario, Path]] = []
    for scenario, snap_path in pairs:
        key = scenario.fault_type
        if counts.get(key, 0) < per_fault_type:
            selected.append((scenario, snap_path))
            counts[key] = counts.get(key, 0) + 1
    return selected


def load_completed_grades(output_path: Path) -> dict[str, ScenarioGrade]:
    """Read already-completed scenario grades from a JSONL checkpoint file."""
    completed: dict[str, ScenarioGrade] = {}
    if not output_path.exists():
        return completed
    for line in output_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        grade = ScenarioGrade.model_validate(rec["grade"])
        completed[grade.scenario_id] = grade
    return completed


def build_default_model_config(primary_model: str, fallback_model: str | None) -> ModelConfig:
    providers = [
        ProviderEndpoint(
            name="groq-primary",
            base_url="https://api.groq.com/openai/v1",
            api_key_env="GROQ_API_KEY",
            model=primary_model,
        )
    ]
    if fallback_model:
        providers.append(
            ProviderEndpoint(
                name="groq-fallback",
                base_url="https://api.groq.com/openai/v1",
                api_key_env="GROQ_API_KEY",
                model=fallback_model,
            )
        )
    return ModelConfig(providers=providers, temperature=0.0)


def _print_summary(grades: list[ScenarioGrade]) -> None:
    metrics = summarize_grades(grades)
    print("\n=== EVAL SUMMARY ===", flush=True)
    print(
        f"Runs: {metrics.total_runs} | Submitted: {metrics.submitted_rate:.1%} | "
        f"Service Acc: {metrics.service_accuracy:.1%} | Category Acc: {metrics.category_accuracy:.1%} | "
        f"Full Diag: {metrics.full_diagnosis_accuracy:.1%}",
        flush=True,
    )
    print(
        f"Action Acc: {metrics.action_accuracy:.1%} | Evidence: {metrics.evidence_rate:.1%} | "
        f"Esc P/R: {metrics.escalation_precision} / {metrics.escalation_recall}",
        flush=True,
    )
    print(
        f"Mean Steps: {metrics.mean_steps} | Mean Tokens: {metrics.mean_tokens} | "
        f"Med Latency: {metrics.median_latency_ms}ms | Truncations: {metrics.total_truncations}",
        flush=True,
    )
    print("\nBy Difficulty:", flush=True)
    for diff, stats in metrics.by_difficulty.items():
        print(
            f"  {diff:<8} n={stats['count']:<3} svc={stats['service_accuracy']:.1%} "
            f"cat={stats['category_accuracy']:.1%} full={stats['full_diagnosis_accuracy']:.1%} "
            f"tok={stats['mean_tokens']}",
            flush=True,
        )
    print("\nBy Fault Type:", flush=True)
    for ft, stats in metrics.by_fault_type.items():
        print(
            f"  {ft:<26} n={stats['count']:<3} svc={stats['service_accuracy']:.1%} "
            f"cat={stats['category_accuracy']:.1%} full={stats['full_diagnosis_accuracy']:.1%}",
            flush=True,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Resumable dev-split evaluation runner.")
    parser.add_argument(
        "--output",
        type=Path,
        default=REPO_ROOT / "evals" / "results" / "phase2_baseline_dev.jsonl",
        help="Output JSONL checkpoint path.",
    )
    parser.add_argument("--limit", type=int, default=None, help="Max new scenarios to run.")
    parser.add_argument(
        "--per-fault-type",
        type=int,
        default=None,
        help="Stratified subset: run up to N dev scenarios per fault_type.",
    )
    parser.add_argument("--scenario", type=str, default=None, help="Run one specific scenario_id.")
    parser.add_argument("--delay", type=float, default=3.0, help="Seconds to pause between runs.")
    parser.add_argument("--max-steps", type=int, default=12)
    parser.add_argument("--max-tokens", type=int, default=40_000)
    parser.add_argument("--primary-model", type=str, default="openai/gpt-oss-120b")
    parser.add_argument("--fallback-model", type=str, default="openai/gpt-oss-20b")
    args = parser.parse_args()

    pairs = discover_dev_pairs()
    if args.per_fault_type is not None:
        pairs = select_stratified_pairs(pairs, args.per_fault_type)
    if args.scenario:
        pairs = [(s, p) for s, p in pairs if s.scenario_id == args.scenario]
        if not pairs:
            raise SystemExit(f"Dev scenario not found: {args.scenario}")

    args.output.parent.mkdir(parents=True, exist_ok=True)
    completed = load_completed_grades(args.output)
    pending = [(s, p) for s, p in pairs if s.scenario_id not in completed]
    if args.limit is not None:
        pending = pending[: args.limit]

    print(
        f"Discovered {len(pairs)} dev scenarios | Already completed: {len(completed)} | "
        f"Pending this run: {len(pending)}",
        flush=True,
    )

    model_cfg = build_default_model_config(args.primary_model, args.fallback_model)

    for idx, (scenario, snap_path) in enumerate(pending, start=1):
        print(
            f"[{idx:02d}/{len(pending):02d}] Running {scenario.scenario_id} "
            f"({scenario.difficulty}, {scenario.fault_type})...",
            flush=True,
        )
        backend = SnapshotTelemetryBackend(snap_path)
        run_result = run_react_loop(
            backend,
            model_cfg,
            max_steps=args.max_steps,
            max_tokens=args.max_tokens,
        )
        grade = grade_run(scenario, run_result)

        record = {
            "scenario_id": scenario.scenario_id,
            "grade": grade.model_dump(),
            "run": run_result.model_dump(),
        }
        with args.output.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

        completed[scenario.scenario_id] = grade
        print(
            f"  -> {grade.termination_reason} | svc={'OK' if grade.service_correct else 'FAIL'} "
            f"(pred={grade.predicted_service}, exp={grade.expected_service}) | "
            f"cat={'OK' if grade.category_correct else 'FAIL'} "
            f"(pred={grade.predicted_category}, exp={grade.expected_category}) | "
            f"steps={grade.total_steps} tokens={grade.total_tokens} trunc={grade.truncation_count}",
            flush=True,
        )

        if args.delay > 0 and idx < len(pending):
            time.sleep(args.delay)

    if completed:
        _print_summary(list(completed.values()))


if __name__ == "__main__":
    main()