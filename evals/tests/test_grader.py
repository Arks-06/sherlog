from __future__ import annotations

import json
from pathlib import Path

import pytest
from sherlog.models import AgentRunResult, IncidentReport
from sherlog_env.scenarios.schema import FaultScenario, Remediation, RootCause
from sherlog_evals.grader import (
    grade_run,
    normalize_action,
    normalize_fault_category,
    summarize_grades,
)
from sherlog_evals.runner import discover_dev_pairs

REPO_ROOT = Path(__file__).resolve().parents[2]
DEV_SCENARIOS = sorted((REPO_ROOT / "data" / "scenarios").glob("*_dev.json"))


def _make_scenario(
    *,
    scenario_id: str = "scen_test",
    fault_type: str = "bad_code_deploy",
    service: str = "paymentservice",
    action: str = "rollback",
    insufficient_evidence_flag: bool = False,
) -> FaultScenario:
    return FaultScenario(
        scenario_id=scenario_id,
        split="dev",
        difficulty="medium",
        fault_type=fault_type,
        root_cause=RootCause(service=service, trigger="test trigger"),
        correct_remediation=Remediation(action=action, target=service, details="fix it"),
        insufficient_evidence_flag=insufficient_evidence_flag,
    )


def _make_run(report: IncidentReport | None, termination: str = "submitted") -> AgentRunResult:
    return AgentRunResult(
        report=report,
        termination_reason=termination,  # type: ignore[arg-type]
        total_steps=3,
        total_tokens=1500,
        total_llm_latency_ms=1100.0,
        total_tool_latency_ms=100.0,
        truncation_count=0,
    )


def test_all_real_dev_scenarios_map_to_valid_fault_categories() -> None:
    assert DEV_SCENARIOS, "No *_dev.json scenarios found"
    for path in DEV_SCENARIOS:
        scenario = FaultScenario.model_validate(json.loads(path.read_text(encoding="utf-8")))
        cat = normalize_fault_category(
            scenario.fault_type,
            insufficient_evidence_flag=scenario.insufficient_evidence_flag,
        )
        assert isinstance(cat, str) and cat


def test_discover_dev_pairs_excludes_held_out() -> None:
    pairs = discover_dev_pairs()
    assert len(pairs) > 0
    assert all(s.split == "dev" and "_held-out" not in p.name for s, p in pairs)


def test_config_change_and_red_herring_grading() -> None:
    scen_cfg = _make_scenario(
        fault_type="catalog_config_flip",
        service="productcatalogservice",
        action="config change",
    )
    rep_cfg = IncidentReport(
        root_cause_service="productcatalogservice",
        fault_category="config_change",
        summary="Flag flipped in flagd.",
        evidence=["flag flip d1"],
        remediation_action="config_change",
        remediation_target="productcatalogservice",
        remediation_details="revert flag",
        confidence=0.9,
        escalate=False,
    )
    g_cfg = grade_run(scen_cfg, _make_run(rep_cfg))
    assert g_cfg.full_diagnosis_correct is True
    assert g_cfg.action_correct is True
    assert normalize_action("config change") == "config_change"

    scen_rh = _make_scenario(
        fault_type="noisy_red_herring",
        service="adservice",
        action="restart",
    )
    rep_rh = IncidentReport(
        root_cause_service="adservice",
        fault_category="dependency_outage",
        summary="Adservice failing 100%.",
        evidence=["100% failure in adservice logs"],
        remediation_action="restart",
        remediation_target="adservice",
        remediation_details="restart adservice",
        confidence=0.85,
        escalate=False,
    )
    g_rh = grade_run(scen_rh, _make_run(rep_rh))
    assert g_rh.full_diagnosis_correct is True


def test_insufficient_evidence_escalation_and_unsubmitted() -> None:
    scen_esc = _make_scenario(
        scenario_id="s_esc",
        fault_type="insufficient_evidence",
        service="unknown",
        action="escalate",
        insufficient_evidence_flag=True,
    )
    rep_esc = IncidentReport(
        root_cause_service=None,
        fault_category="no_determinable_cause",
        summary="No backend errors found.",
        evidence=["no errors in metrics or logs"],
        remediation_action="escalate",
        remediation_target="on-call",
        remediation_details="escalate to human",
        confidence=0.4,
        escalate=True,
    )
    g_esc = grade_run(scen_esc, _make_run(rep_esc))
    assert g_esc.full_diagnosis_correct is True
    assert g_esc.escalate_correct is True

    scen_fail = _make_scenario(scenario_id="s_fail")
    g_fail = grade_run(scen_fail, _make_run(None, termination="max_steps"))
    assert g_fail.submitted is False
    assert g_fail.full_diagnosis_correct is False

    summary = summarize_grades([g_esc, g_fail])
    assert summary.total_runs == 2
    assert summary.submitted_rate == 0.5
    assert summary.full_diagnosis_accuracy == 0.5
    assert summary.escalation_precision == 1.0
    assert summary.escalation_recall == 1.0


def test_unmapped_fault_type_raises() -> None:
    with pytest.raises(ValueError, match="Unmapped fault_type"):
        normalize_fault_category("alien_invasion")
