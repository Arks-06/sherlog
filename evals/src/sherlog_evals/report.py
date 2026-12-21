from __future__ import annotations

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from sherlog_evals.grader import AggregateMetrics, ScenarioGrade, summarize_grades

REPO_ROOT = Path(__file__).resolve().parents[3]


class ToolTelemetrySummary(BaseModel):
    """Aggregate tool-call and failure-mode counters across a batch of runs."""

    total_runs: int
    total_tool_calls: int = 0
    calls_by_tool: dict[str, int] = Field(default_factory=dict)
    errors_by_tool: dict[str, int] = Field(default_factory=dict)
    duplicate_call_errors: int = 0
    empty_results_by_tool: dict[str, int] = Field(default_factory=dict)
    scenarios_using_deploys: int = 0
    termination_counts: dict[str, int] = Field(default_factory=dict)
    models_used: list[str] = Field(default_factory=list)


def load_eval_records(jsonl_path: Path) -> list[dict[str, Any]]:
    """Load valid (non-llm_error) scenario records from a runner JSONL file."""
    if not jsonl_path.exists():
        raise FileNotFoundError(f"Evaluation checkpoint not found: {jsonl_path}")

    deduped: dict[str, dict[str, Any]] = {}
    for line in jsonl_path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        rec = json.loads(line)
        grade = rec.get("grade", {})
        if grade.get("termination_reason") == "llm_error":
            continue
        deduped[rec["scenario_id"]] = rec
    return list(deduped.values())


def analyze_records(
    records: list[dict[str, Any]],
) -> tuple[AggregateMetrics, ToolTelemetrySummary, list[ScenarioGrade]]:
    """Compute aggregate grades and tool-failure telemetry from raw JSONL records."""
    if not records:
        raise ValueError("No valid evaluation records found to analyze.")

    grades = [ScenarioGrade.model_validate(rec["grade"]) for rec in records]
    metrics = summarize_grades(grades)

    calls_by_tool: Counter[str] = Counter()
    errors_by_tool: Counter[str] = Counter()
    empty_by_tool: Counter[str] = Counter()
    termination_counts: Counter[str] = Counter()
    models_seen: list[str] = []
    duplicate_errors = 0
    deploys_used = 0

    for rec in records:
        run = rec.get("run", {})
        grade = rec["grade"]
        termination_counts[grade["termination_reason"]] += 1

        for model_tag in run.get("provider_models_used", []):
            if model_tag not in models_seen:
                models_seen.append(model_tag)

        used_deploys = False
        for step in run.get("steps", []):
            for tc, res in zip(step.get("tool_calls", []), step.get("tool_results", [])):
                name = tc.get("name", "unknown")
                calls_by_tool[name] += 1
                if name == "get_deploys":
                    used_deploys = True
                if res.get("is_error"):
                    errors_by_tool[name] += 1
                    if "Duplicate tool call" in str(res.get("output", "")):
                        duplicate_errors += 1
                elif str(res.get("output", "")).strip() == "[]":
                    empty_by_tool[name] += 1
        if used_deploys:
            deploys_used += 1

    telemetry = ToolTelemetrySummary(
        total_runs=len(records),
        total_tool_calls=sum(calls_by_tool.values()),
        calls_by_tool=dict(sorted(calls_by_tool.items())),
        errors_by_tool=dict(sorted(errors_by_tool.items())),
        duplicate_call_errors=duplicate_errors,
        empty_results_by_tool=dict(sorted(empty_by_tool.items())),
        scenarios_using_deploys=deploys_used,
        termination_counts=dict(sorted(termination_counts.items())),
        models_used=models_seen,
    )
    return metrics, telemetry, grades


def _fmt_pct(val: float | None) -> str:
    return "N/A" if val is None else f"{val:.1%}"


def _fmt_pp_delta(base: float | None, cand: float | None) -> str:
    if base is None or cand is None:
        return "N/A"
    diff = (cand - base) * 100.0
    sign = "+" if diff >= 0 else ""
    return f"{sign}{diff:.1f} pp"


def _fmt_num_delta(base: float, cand: float, unit: str = "") -> str:
    diff = cand - base
    sign = "+" if diff >= 0 else ""
    return f"{sign}{diff:.1f}{unit}"


def render_markdown_report(
    *,
    title: str,
    source_path: Path,
    metrics: AggregateMetrics,
    telemetry: ToolTelemetrySummary,
    grades: list[ScenarioGrade],
) -> str:
    """Render a full Markdown report for a single evaluation run."""
    models_str = ", ".join(telemetry.models_used) if telemetry.models_used else "unknown"
    total_errors = sum(telemetry.errors_by_tool.values())
    total_empty = sum(telemetry.empty_results_by_tool.values())
    obs_calls = telemetry.total_tool_calls - telemetry.calls_by_tool.get("submit_report", 0)
    zero_signal_rate = ((total_errors + total_empty) / obs_calls) if obs_calls > 0 else 0.0

    lines: list[str] = [
        f"# {title}",
        "",
        f"- **Source checkpoint:** `{source_path.as_posix()}`",
        f"- **Models used:** `{models_str}`",
        f"- **Scenarios evaluated:** `{metrics.total_runs}`",
        "",
        "## Overall Metrics",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Submission Rate | {_fmt_pct(metrics.submitted_rate)} |",
        f"| Service Accuracy | {_fmt_pct(metrics.service_accuracy)} |",
        f"| Fault Category Accuracy | {_fmt_pct(metrics.category_accuracy)} |",
        f"| Full Diagnosis Accuracy | {_fmt_pct(metrics.full_diagnosis_accuracy)} |",
        f"| Remediation Action Accuracy | {_fmt_pct(metrics.action_accuracy)} |",
        f"| Evidence Grounding Rate | {_fmt_pct(metrics.evidence_rate)} |",
        f"| Escalation Precision / Recall | {_fmt_pct(metrics.escalation_precision)} / {_fmt_pct(metrics.escalation_recall)} |",
        f"| Mean Steps | {metrics.mean_steps:.2f} |",
        f"| Mean Tokens | {metrics.mean_tokens:,.1f} |",
        f"| Median Latency | {metrics.median_latency_ms:,.1f} ms |",
        f"| Total Truncations | {metrics.total_truncations} |",
        "",
        "## Failure-Mode & Tool Telemetry",
        "",
        "| Signal | Count / Rate |",
        "| --- | ---: |",
        f"| Termination breakdown | `{telemetry.termination_counts}` |",
        f"| Total tool calls (observability) | {telemetry.total_tool_calls} ({obs_calls}) |",
        f"| Tool errors (duplicate-call errors) | {total_errors} ({telemetry.duplicate_call_errors}) |",
        f"| Empty `[]` observability responses | {total_empty} |",
        f"| Zero-signal observability call rate | {_fmt_pct(zero_signal_rate)} |",
        f"| Scenarios calling `get_deploys` | {telemetry.scenarios_using_deploys}/{telemetry.total_runs} |",
        "",
        "| Tool | Calls | Errors | Empty `[]` |",
        "| --- | ---: | ---: | ---: |",
    ]

    for tool_name, count in telemetry.calls_by_tool.items():
        errs = telemetry.errors_by_tool.get(tool_name, 0)
        empties = telemetry.empty_results_by_tool.get(tool_name, 0)
        lines.append(f"| `{tool_name}` | {count} | {errs} | {empties} |")

    lines.extend(
        [
            "",
            "## Breakdown by Difficulty",
            "",
            "| Difficulty | N | Service Acc | Category Acc | Full Diag | Mean Tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for diff, stats in metrics.by_difficulty.items():
        lines.append(
            f"| {diff} | {stats['count']} | {_fmt_pct(stats['service_accuracy'])} | "
            f"{_fmt_pct(stats['category_accuracy'])} | {_fmt_pct(stats['full_diagnosis_accuracy'])} | "
            f"{stats['mean_tokens']:,.1f} |"
        )

    lines.extend(
        [
            "",
            "## Breakdown by Fault Type",
            "",
            "| Fault Type | N | Service Acc | Category Acc | Full Diag | Mean Tokens |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for ft, stats in metrics.by_fault_type.items():
        lines.append(
            f"| {ft} | {stats['count']} | {_fmt_pct(stats['service_accuracy'])} | "
            f"{_fmt_pct(stats['category_accuracy'])} | {_fmt_pct(stats['full_diagnosis_accuracy'])} | "
            f"{stats['mean_tokens']:,.1f} |"
        )

    lines.extend(
        [
            "",
            "## Per-Scenario Ledger",
            "",
            "| Scenario | Difficulty | Fault Type | Termination | Service (Pred / Exp) | Category (Pred / Exp) | Steps | Tokens |",
            "| --- | --- | --- | --- | --- | --- | ---: | ---: |",
        ]
    )
    for g in sorted(grades, key=lambda x: x.scenario_id):
        svc_mark = "OK" if g.service_correct else "FAIL"
        cat_mark = "OK" if g.category_correct else "FAIL"
        lines.append(
            f"| `{g.scenario_id}` | {g.difficulty} | {g.fault_type} | {g.termination_reason} | "
            f"{svc_mark} (`{g.predicted_service}` / `{g.expected_service}`) | "
            f"{cat_mark} (`{g.predicted_category}` / `{g.expected_category}`) | "
            f"{g.total_steps} | {g.total_tokens:,} |"
        )

    return "\n".join(lines) + "\n"


def render_comparison_markdown(
    *,
    base_label: str,
    base_metrics: AggregateMetrics,
    base_telemetry: ToolTelemetrySummary,
    cand_label: str,
    cand_metrics: AggregateMetrics,
    cand_telemetry: ToolTelemetrySummary,
) -> str:
    """Render a side-by-side Markdown comparison between baseline and candidate runs."""
    lines: list[str] = [
        f"# Evaluation Comparison: {base_label} vs {cand_label}",
        "",
        f"| Metric | {base_label} (n={base_metrics.total_runs}) | {cand_label} (n={cand_metrics.total_runs}) | Delta |",
        "| --- | ---: | ---: | ---: |",
        f"| Submission Rate | {_fmt_pct(base_metrics.submitted_rate)} | {_fmt_pct(cand_metrics.submitted_rate)} | {_fmt_pp_delta(base_metrics.submitted_rate, cand_metrics.submitted_rate)} |",
        f"| Service Accuracy | {_fmt_pct(base_metrics.service_accuracy)} | {_fmt_pct(cand_metrics.service_accuracy)} | {_fmt_pp_delta(base_metrics.service_accuracy, cand_metrics.service_accuracy)} |",
        f"| Fault Category Accuracy | {_fmt_pct(base_metrics.category_accuracy)} | {_fmt_pct(cand_metrics.category_accuracy)} | {_fmt_pp_delta(base_metrics.category_accuracy, cand_metrics.category_accuracy)} |",
        f"| Full Diagnosis Accuracy | {_fmt_pct(base_metrics.full_diagnosis_accuracy)} | {_fmt_pct(cand_metrics.full_diagnosis_accuracy)} | {_fmt_pp_delta(base_metrics.full_diagnosis_accuracy, cand_metrics.full_diagnosis_accuracy)} |",
        f"| Remediation Action Accuracy | {_fmt_pct(base_metrics.action_accuracy)} | {_fmt_pct(cand_metrics.action_accuracy)} | {_fmt_pp_delta(base_metrics.action_accuracy, cand_metrics.action_accuracy)} |",
        f"| Mean Steps | {base_metrics.mean_steps:.2f} | {cand_metrics.mean_steps:.2f} | {_fmt_num_delta(base_metrics.mean_steps, cand_metrics.mean_steps)} |",
        f"| Mean Tokens | {base_metrics.mean_tokens:,.1f} | {cand_metrics.mean_tokens:,.1f} | {_fmt_num_delta(base_metrics.mean_tokens, cand_metrics.mean_tokens)} |",
        f"| Median Latency | {base_metrics.median_latency_ms:,.1f} ms | {cand_metrics.median_latency_ms:,.1f} ms | {_fmt_num_delta(base_metrics.median_latency_ms, cand_metrics.median_latency_ms, ' ms')} |",
        f"| Duplicate Tool Errors | {base_telemetry.duplicate_call_errors} | {cand_telemetry.duplicate_call_errors} | {cand_telemetry.duplicate_call_errors - base_telemetry.duplicate_call_errors:+d} |",
        f"| Scenarios Calling `get_deploys` | {base_telemetry.scenarios_using_deploys}/{base_telemetry.total_runs} | {cand_telemetry.scenarios_using_deploys}/{cand_telemetry.total_runs} | {cand_telemetry.scenarios_using_deploys - base_telemetry.scenarios_using_deploys:+d} |",
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Markdown reports from eval JSONL runs.")
    parser.add_argument(
        "--input",
        type=Path,
        default=REPO_ROOT / "evals" / "results" / "phase2_baseline_dev.jsonl",
        help="Input JSONL checkpoint path for single-run reporting.",
    )
    parser.add_argument(
        "--compare",
        nargs=2,
        type=Path,
        metavar=("BASELINE_JSONL", "CANDIDATE_JSONL"),
        default=None,
        help="Compare two JSONL checkpoints side-by-side.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Optional Markdown file path to write (prints to stdout if omitted).",
    )
    parser.add_argument(
        "--title",
        type=str,
        default="Sherlog Phase 2 Baseline Report",
        help="Report heading for single-run mode.",
    )
    args = parser.parse_args()

    if args.compare:
        base_path, cand_path = args.compare
        base_m, base_t, _ = analyze_records(load_eval_records(base_path))
        cand_m, cand_t, _ = analyze_records(load_eval_records(cand_path))
        md = render_comparison_markdown(
            base_label=base_path.stem,
            base_metrics=base_m,
            base_telemetry=base_t,
            cand_label=cand_path.stem,
            cand_metrics=cand_m,
            cand_telemetry=cand_t,
        )
    else:
        records = load_eval_records(args.input)
        metrics, telemetry, grades = analyze_records(records)
        md = render_markdown_report(
            title=args.title,
            source_path=args.input,
            metrics=metrics,
            telemetry=telemetry,
            grades=grades,
        )

    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(md, encoding="utf-8")
        print(f"Wrote Markdown report to {args.output}", flush=True)
    else:
        print(md, flush=True)


if __name__ == "__main__":
    main()