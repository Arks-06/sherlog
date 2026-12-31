from __future__ import annotations

import argparse
from pathlib import Path

from sherlog.memory.episodic import EpisodicIncident, PgVectorEpisodicStore
from sherlog.memory.semantic import DEFAULT_DB_URL
from sherlog_env.scenarios.schema import FaultScenario

from sherlog_evals.runner import (
    SCENARIOS_DIR,
    SNAPSHOTS_DIR,
    discover_dev_pairs,
    select_stratified_pairs,
)

_FAULT_TYPE_TO_CATEGORY = {
    "Config flip": "config_change",
    "Bad deploy": "bad_deploy",
    "Dependency outage": "dependency_outage",
    "Resource leak": "resource_leak",
    "Slow dependency": "slow_dependency",
    "Resource exhaustion": "resource_saturation",
    "Cascading failure": "cascading_failure",
    "Noisy red herring": "dependency_outage",
    "Insufficient evidence": "no_determinable_cause",
}


def build_episodic_incident(scenario: FaultScenario) -> EpisodicIncident:
    """Convert a ground-truth dev FaultScenario into an episodic memory record.

    Uses only ground-truth dev scenario metadata (never eval-slice or held-out runs).
    """
    if scenario.split != "dev":
        raise ValueError(f"Refusing to seed non-dev scenario: {scenario.scenario_id}")

    symptoms_text = "; ".join(scenario.symptoms[:4]) if scenario.symptoms else scenario.fault_type
    symptom_summary = f"Fault type: {scenario.fault_type}. Symptoms: {symptoms_text}"

    if scenario.insufficient_evidence_flag:
        return EpisodicIncident(
            scenario_id=scenario.scenario_id,
            fault_type=scenario.fault_type,
            root_cause_service=None,
            fault_category="no_determinable_cause",
            remediation_action="escalate",
            symptom_summary=symptom_summary,
            discriminating_evidence=(
                "Cluster-wide traces, error logs, and resource metrics show no definitive "
                "failing backend service; escalate rather than blaming a benign deploy."
            ),
            red_herring_trap=(
                "Background frontend /500 logs and benign has_config_change=false deploys."
            ),
        )

    evidence_text = (
        "; ".join(scenario.key_evidence[:3])
        if scenario.key_evidence
        else scenario.root_cause.trigger
    )
    red_herring = ""
    if scenario.hard_negative_flag or scenario.fault_type == "Noisy red herring":
        red_herring = (
            "Ignore background frontend /500 errors, flagd EventStream status 14, "
            "and unrelated benign deploys."
        )
    elif scenario.fault_type == "Resource leak":
        red_herring = (
            "Memory leaks may not appear in Jaeger error traces; check runtime memory metrics "
            "and service logs directly."
        )

    return EpisodicIncident(
        scenario_id=scenario.scenario_id,
        fault_type=scenario.fault_type,
        root_cause_service=scenario.root_cause.service,
        fault_category=_FAULT_TYPE_TO_CATEGORY.get(scenario.fault_type, "unknown"),
        remediation_action=scenario.correct_remediation.action,
        symptom_summary=symptom_summary,
        discriminating_evidence=f"{scenario.root_cause.trigger}. Evidence: {evidence_text}",
        red_herring_trap=red_herring,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=(
            "Seed Postgres + pgvector episodic_incidents strictly from non-eval dev scenarios "
            "(excludes the 9 stratified eval scenarios and all held-out scenarios)."
        )
    )
    parser.add_argument("--db-url", type=str, default=DEFAULT_DB_URL)
    parser.add_argument("--scenarios-dir", type=Path, default=SCENARIOS_DIR)
    parser.add_argument("--snapshots-dir", type=Path, default=SNAPSHOTS_DIR)
    args = parser.parse_args()

    all_dev = discover_dev_pairs(args.scenarios_dir, args.snapshots_dir)
    eval_slice = select_stratified_pairs(all_dev, per_fault_type=1)
    eval_ids = {sc.scenario_id for sc, _ in eval_slice}

    seed_scenarios = [sc for sc, _ in all_dev if sc.scenario_id not in eval_ids]
    print(
        f"Total dev scenarios: {len(all_dev)} | Excluded eval slice: {len(eval_ids)} | "
        f"Seeding episodic memory: {len(seed_scenarios)}",
        flush=True,
    )

    incidents = [build_episodic_incident(sc) for sc in seed_scenarios]
    store = PgVectorEpisodicStore(db_url=args.db_url)
    upserted = store.upsert_incidents(incidents)
    print(
        f"Upserted {upserted} episodic incidents into pgvector ({args.db_url}).",
        flush=True,
    )


if __name__ == "__main__":
    main()
