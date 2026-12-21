from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from sherlog_evals.report import (
    analyze_records,
    load_eval_records,
    render_comparison_markdown,
    render_markdown_report,
)


def _sample_record(
    *,
    scenario_id: str,
    termination: str = "submitted",
    service_ok: bool = True,
    category_ok: bool = True,
    tokens: int = 12_000,
    steps: int = 5,
    dup_error: bool = False,
    used_deploys: bool = True,
) -> dict[str, Any]:
    tool_calls: list[dict[str, Any]] = [
        {"id": "c1", "name": "query_metrics", "arguments": {"metric_name": "cpu"}}
    ]
    tool_results: list[dict[str, Any]] = [
        {"tool_name": "query_metrics", "output": "[]", "is_error": False, "truncated": False}
    ]
    if dup_error:
        tool_calls.append({"id": "c2", "name": "query_metrics", "arguments": {"metric_name": "cpu"}})
        tool_results.append(
            {
                "tool_name": "query_metrics",
                "output": "Error: Duplicate tool call query_metrics with identical arguments.",
                "is_error": True,
                "truncated": False,
            }
        )
    if used_deploys:
        tool_calls.append({"id": "c3", "name": "get_deploys", "arguments": {}})
        tool_results.append(
            {"tool_name": "get_deploys", "output": '[{"deploy_id": "d1"}]', "is_error": False, "truncated": False}
        )

    return {
        "scenario_id": scenario_id,
        "grade": {
            "scenario_id": scenario_id,
            "split": "dev",
            "difficulty": "medium",
            "fault_type": "Bad deploy",
            "hard_negative_flag": False,
            "insufficient_evidence_flag": False,
            "expected_service": "paymentservice",
            "expected_category": "bad_deploy",
            "expected_action": "rollback",
            "expected_escalate": False,
            "predicted_service": "paymentservice" if service_ok else None,
            "predicted_category": "bad_deploy" if category_ok else None,
            "predicted_action": "rollback" if service_ok else None,
            "predicted_escalate": False if termination == "submitted" else None,
            "confidence": 0.9 if termination == "submitted" else None,
            "termination_reason": termination,
            "submitted": termination == "submitted",
            "service_correct": service_ok,
            "category_correct": category_ok,
            "escalate_correct": termination == "submitted",
            "action_correct": service_ok,
            "has_evidence": termination == "submitted",
            "full_diagnosis_correct": service_ok and category_ok,
            "total_steps": steps,
            "total_tokens": tokens,
            "total_latency_ms": 5000.0,
            "truncation_count": 0,
        },
        "run": {
            "termination_reason": termination,
            "provider_models_used": ["groq-primary:openai/gpt-oss-120b"],
            "steps": [{"step": 1, "tool_calls": tool_calls, "tool_results": tool_results}],
        },
    }


def test_single_report_filters_llm_errors_and_counts_telemetry(tmp_path: Path) -> None:
    jsonl = tmp_path / "run.jsonl"
    rows = [
        _sample_record(scenario_id="s1", termination="submitted", service_ok=True, category_ok=True, used_deploys=True),
        _sample_record(
            scenario_id="s2",
            termination="max_steps",
            service_ok=False,
            category_ok=False,
            dup_error=True,
            used_deploys=False,
            tokens=30_000,
            steps=12,
        ),
        _sample_record(scenario_id="s3", termination="llm_error", service_ok=False, category_ok=False),
    ]
    jsonl.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    loaded = load_eval_records(jsonl)
    assert len(loaded) == 2

    metrics, telemetry, grades = analyze_records(loaded)
    assert metrics.total_runs == 2
    assert metrics.full_diagnosis_accuracy == 0.5
    assert telemetry.duplicate_call_errors == 1
    assert telemetry.empty_results_by_tool == {"query_metrics": 2}
    assert telemetry.scenarios_using_deploys == 1

    md = render_markdown_report(
        title="Test Baseline",
        source_path=jsonl,
        metrics=metrics,
        telemetry=telemetry,
        grades=grades,
    )
    assert "# Test Baseline" in md
    assert "| Full Diagnosis Accuracy | 50.0% |" in md
    assert "| Scenarios calling `get_deploys` | 1/2 |" in md


def test_comparison_markdown_renders_deltas(tmp_path: Path) -> None:
    base_path = tmp_path / "phase2.jsonl"
    cand_path = tmp_path / "phase3.jsonl"
    base_path.write_text(
        json.dumps(
            _sample_record(
                scenario_id="s1",
                termination="max_steps",
                service_ok=False,
                category_ok=False,
                tokens=32_000,
                steps=12,
                dup_error=True,
                used_deploys=False,
            )
        )
        + "\n",
        encoding="utf-8",
    )
    cand_path.write_text(
        json.dumps(
            _sample_record(
                scenario_id="s1",
                termination="submitted",
                service_ok=True,
                category_ok=True,
                tokens=9_000,
                steps=4,
                dup_error=False,
                used_deploys=True,
            )
        )
        + "\n",
        encoding="utf-8",
    )

    bm, bt, _ = analyze_records(load_eval_records(base_path))
    cm, ct, _ = analyze_records(load_eval_records(cand_path))
    md = render_comparison_markdown(
        base_label="phase2",
        base_metrics=bm,
        base_telemetry=bt,
        cand_label="phase3",
        cand_metrics=cm,
        cand_telemetry=ct,
    )
    assert "+100.0 pp" in md
    assert "-23000.0" in md
    assert "| Duplicate Tool Errors | 1 | 0 | -1 |" in md