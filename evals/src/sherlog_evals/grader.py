from __future__ import annotations

import statistics
from collections import defaultdict
from typing import Any

from pydantic import BaseModel
from sherlog.models import AgentRunResult, FaultCategory
from sherlog_env.scenarios.schema import FaultScenario

# Maps normalized Phase 1 fault_type strings (snake_case or human-readable) to FaultCategory.
FAULT_TYPE_TO_CATEGORY: dict[str, FaultCategory] = {
    "catalog_config_flip": "config_change",
    "config_flip": "config_change",
    "config_change": "config_change",
    "payment_dependency_outage": "dependency_outage",
    "dependency_outage": "dependency_outage",
    "bad_code_deploy": "bad_deploy",
    "bad_deploy": "bad_deploy",
    "resource_leak": "resource_leak",
    "memory_leak": "resource_leak",
    "slow_dependency": "slow_dependency",
    "resource_exhaustion": "resource_saturation",
    "resource_saturation": "resource_saturation",
    "cascading_failure": "cascading_failure",
    "noisy_red_herring": "dependency_outage",
    "insufficient_evidence": "no_determinable_cause",
    "no_determinable_cause": "no_determinable_cause",
}


def _norm_key(value: str) -> str:
    return "_".join(value.strip().lower().replace("-", " ").split())


def normalize_fault_category(
    fault_type: str,
    *,
    insufficient_evidence_flag: bool = False,
) -> FaultCategory:
    """Map a Phase 1 FaultScenario fault_type to the agent's FaultCategory enum."""
    if insufficient_evidence_flag:
        return "no_determinable_cause"
    key = _norm_key(fault_type)
    if key not in FAULT_TYPE_TO_CATEGORY:
        raise ValueError(f"Unmapped fault_type {fault_type!r} (normalized={key!r})")
    return FAULT_TYPE_TO_CATEGORY[key]


def normalize_action(action: str) -> str:
    """Normalize remediation actions (e.g. 'config change' -> 'config_change')."""
    return _norm_key(action)


class ScenarioGrade(BaseModel):
    """Deterministic grading output for a single scenario run."""

    scenario_id: str
    split: str
    difficulty: str
    fault_type: str
    hard_negative_flag: bool
    insufficient_evidence_flag: bool

    expected_service: str | None
    expected_category: FaultCategory
    expected_action: str
    expected_escalate: bool

    predicted_service: str | None = None
    predicted_category: str | None = None
    predicted_action: str | None = None
    predicted_escalate: bool | None = None
    confidence: float | None = None

    termination_reason: str
    submitted: bool
    service_correct: bool
    category_correct: bool
    escalate_correct: bool
    action_correct: bool
    has_evidence: bool
    full_diagnosis_correct: bool

    total_steps: int
    total_tokens: int
    total_latency_ms: float
    truncation_count: int


class AggregateMetrics(BaseModel):
    """Rollup metrics across a batch of graded runs."""

    total_runs: int
    submitted_rate: float
    service_accuracy: float
    category_accuracy: float
    full_diagnosis_accuracy: float
    action_accuracy: float
    evidence_rate: float
    escalation_precision: float | None
    escalation_recall: float | None
    mean_steps: float
    mean_tokens: float
    median_latency_ms: float
    total_truncations: int
    by_difficulty: dict[str, dict[str, Any]]
    by_fault_type: dict[str, dict[str, Any]]


def grade_run(scenario: FaultScenario, run: AgentRunResult) -> ScenarioGrade:
    """Grade one AgentRunResult against its ground-truth FaultScenario."""
    expected_escalate = scenario.insufficient_evidence_flag
    expected_service = None if expected_escalate else scenario.root_cause_service.strip().lower()
    expected_category = normalize_fault_category(
        scenario.fault_type,
        insufficient_evidence_flag=expected_escalate,
    )
    expected_action = normalize_action(scenario.correct_remediation.action)

    report = run.report
    if report is None:
        return ScenarioGrade(
            scenario_id=scenario.scenario_id,
            split=scenario.split,
            difficulty=scenario.difficulty,
            fault_type=scenario.fault_type,
            hard_negative_flag=scenario.hard_negative_flag,
            insufficient_evidence_flag=scenario.insufficient_evidence_flag,
            expected_service=expected_service,
            expected_category=expected_category,
            expected_action=expected_action,
            expected_escalate=expected_escalate,
            termination_reason=run.termination_reason,
            submitted=False,
            service_correct=False,
            category_correct=False,
            escalate_correct=False,
            action_correct=False,
            has_evidence=False,
            full_diagnosis_correct=False,
            total_steps=run.total_steps,
            total_tokens=run.total_tokens,
            total_latency_ms=run.total_latency_ms,
            truncation_count=run.truncation_count,
        )

    pred_service_raw = report.root_cause_service
    pred_service = pred_service_raw.strip().lower() if isinstance(pred_service_raw, str) else None
    pred_category = report.fault_category
    pred_action = normalize_action(report.remediation_action)
    pred_escalate = report.escalate

    if expected_escalate:
        service_correct = pred_escalate and (pred_service in {None, "", "none", "null", "unknown"})
    else:
        service_correct = (not pred_escalate) and (pred_service == expected_service)

    category_correct = pred_category == expected_category
    escalate_correct = pred_escalate == expected_escalate
    action_correct = pred_action == expected_action
    has_evidence = len(report.evidence) > 0
    full_diagnosis_correct = service_correct and category_correct and escalate_correct

    return ScenarioGrade(
        scenario_id=scenario.scenario_id,
        split=scenario.split,
        difficulty=scenario.difficulty,
        fault_type=scenario.fault_type,
        hard_negative_flag=scenario.hard_negative_flag,
        insufficient_evidence_flag=scenario.insufficient_evidence_flag,
        expected_service=expected_service,
        expected_category=expected_category,
        expected_action=expected_action,
        expected_escalate=expected_escalate,
        predicted_service=pred_service,
        predicted_category=pred_category,
        predicted_action=pred_action,
        predicted_escalate=pred_escalate,
        confidence=report.confidence,
        termination_reason=run.termination_reason,
        submitted=True,
        service_correct=service_correct,
        category_correct=category_correct,
        escalate_correct=escalate_correct,
        action_correct=action_correct,
        has_evidence=has_evidence,
        full_diagnosis_correct=full_diagnosis_correct,
        total_steps=run.total_steps,
        total_tokens=run.total_tokens,
        total_latency_ms=run.total_latency_ms,
        truncation_count=run.truncation_count,
    )


def _group_rollup(items: list[ScenarioGrade]) -> dict[str, Any]:
    n = len(items)
    return {
        "count": n,
        "service_accuracy": round(sum(g.service_correct for g in items) / n, 4),
        "category_accuracy": round(sum(g.category_correct for g in items) / n, 4),
        "full_diagnosis_accuracy": round(sum(g.full_diagnosis_correct for g in items) / n, 4),
        "mean_tokens": round(sum(g.total_tokens for g in items) / n, 1),
    }


def summarize_grades(grades: list[ScenarioGrade]) -> AggregateMetrics:
    """Compute aggregate accuracy, escalation precision/recall, and cost rollups."""
    if not grades:
        raise ValueError("Cannot summarize an empty list of grades.")

    n = len(grades)
    tp = sum(1 for g in grades if g.expected_escalate and g.predicted_escalate is True)
    fp = sum(1 for g in grades if (not g.expected_escalate) and g.predicted_escalate is True)
    fn = sum(1 for g in grades if g.expected_escalate and g.predicted_escalate is not True)

    esc_precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
    esc_recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None

    by_diff_groups: dict[str, list[ScenarioGrade]] = defaultdict(list)
    by_ft_groups: dict[str, list[ScenarioGrade]] = defaultdict(list)
    for g in grades:
        by_diff_groups[g.difficulty].append(g)
        by_ft_groups[g.fault_type].append(g)

    return AggregateMetrics(
        total_runs=n,
        submitted_rate=round(sum(g.submitted for g in grades) / n, 4),
        service_accuracy=round(sum(g.service_correct for g in grades) / n, 4),
        category_accuracy=round(sum(g.category_correct for g in grades) / n, 4),
        full_diagnosis_accuracy=round(sum(g.full_diagnosis_correct for g in grades) / n, 4),
        action_accuracy=round(sum(g.action_correct for g in grades) / n, 4),
        evidence_rate=round(sum(g.has_evidence for g in grades) / n, 4),
        escalation_precision=esc_precision,
        escalation_recall=esc_recall,
        mean_steps=round(sum(g.total_steps for g in grades) / n, 2),
        mean_tokens=round(sum(g.total_tokens for g in grades) / n, 1),
        median_latency_ms=round(statistics.median(g.total_latency_ms for g in grades), 1),
        total_truncations=sum(g.truncation_count for g in grades),
        by_difficulty={k: _group_rollup(v) for k, v in sorted(by_diff_groups.items())},
        by_fault_type={k: _group_rollup(v) for k, v in sorted(by_ft_groups.items())},
    )