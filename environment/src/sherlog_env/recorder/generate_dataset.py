import random
import time
from typing import Any, Dict, List, Tuple

from sherlog_env.faults.catalog import heal_all_chaos, inject_fault_archetype
from sherlog_env.recorder.snapshot import fetch_prometheus_range, record_snapshot

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[4]
SNAPSHOTS_DIR = PROJECT_ROOT / "data/snapshots"

ALL_ARCHETYPES = [
    "catalog_config_flip",
    "payment_dependency_outage",
    "bad_code_deploy",
    "resource_leak",
    "slow_dependency",
    "resource_exhaustion",
    "cascading_failure",
    "noisy_red_herring",
    "insufficient_evidence",
]

# Set SCENARIOS_PER_ARCHETYPE = 1 for a fast 9-scenario smoke test (1 of each fault),
# or set SCENARIOS_PER_ARCHETYPE = 7 for a full 63-scenario benchmark run!
SCENARIOS_PER_ARCHETYPE = 7
HELD_OUT_RATIO = 0.2


def wait_countdown(seconds: int, label: str) -> None:
    print(f"[-] {label} ({seconds}s)")
    for rem in range(seconds, 0, -15):
        print(f"    ... {rem}s remaining")
        time.sleep(min(15, rem))


def wait_until_system_healthy(timeout_seconds: int = 90) -> bool:
    """
    Pre-flight Quality Gate: Polls Prometheus after healing to verify 1m HTTP 500 rate
    has decayed and CPU utilization is back to baseline before injecting the next scenario.
    """
    print("[GATE] Verifying system returned to healthy baseline...")
    deadline = time.time() + timeout_seconds
    error_query = 'sum(rate(http_server_request_duration_seconds_count{http_response_status_code="500"}[1m]))'
    cpu_query = 'max(jvm_cpu_recent_utilization_ratio)'
    
    while time.time() < deadline:
        error_res = fetch_prometheus_range(error_query, lookback_seconds=60, step_seconds=15)
        cpu_res = fetch_prometheus_range(cpu_query, lookback_seconds=60, step_seconds=15)
        
        error_clean = False
        cpu_clean = False
        
        # Check HTTP 500s
        if not error_res:
            error_clean = True
        else:
            latest_error = float(error_res[0].get("values", [[0, "0"]])[-1][1])
            if latest_error < 0.05:
                error_clean = True
                
        # Check CPU Saturation
        if not cpu_res:
            cpu_clean = True
        else:
            latest_cpu = float(cpu_res[0].get("values", [[0, "0"]])[-1][1])
            if latest_cpu < 0.5:
                cpu_clean = True

        if error_clean and cpu_clean:
            print("[GATE] Baseline clean (error rate and CPU normalized).")
            return True
            
        print(f"    [GATE] Waiting... (Errors clean: {error_clean}, CPU clean: {cpu_clean})")
        time.sleep(10)
        
    print("[WARN] Baseline gate timed out; proceeding after full heal reset.")
    return False


def verify_snapshot_quality(snapshot_payload: Dict[str, Any]) -> bool:
    """
    Post-flight Quality Gate: Confirms snapshot contains populated metrics, traces, and logs.
    """
    telemetry = snapshot_payload.get("telemetry", {})
    metrics = telemetry.get("metrics_range", {})
    traces = telemetry.get("traces", {})
    logs = telemetry.get("logs", {})

    populated_metrics = sum(1 for v in metrics.values() if len(v) > 0)
    total_traces = sum(len(v) for v in traces.values())
    populated_logs = sum(1 for v in logs.values() if len(v) > 0)

    if populated_metrics < 10 or total_traces < 5 or populated_logs < 5:
        print(
            f"[GATE-FAIL] Snapshot failed quality check! "
            f"(metrics={populated_metrics}, traces={total_traces}, logs={populated_logs})"
        )
        return False
    print(
        f"[GATE-PASS] Snapshot verified "
        f"(metrics={populated_metrics}/19, traces={total_traces}, logs={populated_logs}/12, "
        f"deploys={len(telemetry.get('deploy_history', []))})"
    )
    return True


def build_stratified_plan(per_archetype: int, held_out_ratio: float) -> List[Tuple[str, str, int]]:
    """
    Creates a stratified list of (archetype_id, split, variant_idx) so every fault
    archetype is evenly represented in both 'dev' and 'held-out'.
    """
    plan: List[Tuple[str, str, int]] = []
    for arch in ALL_ARCHETYPES:
        if per_archetype == 1:
            # For a 1-per-archetype smoke test, put 7 in dev and 2 in held-out
            split = "held-out" if arch in ("noisy_red_herring", "resource_exhaustion") else "dev"
            plan.append((arch, split, 1))
        else:
            n_held = max(1, round(per_archetype * held_out_ratio))
            splits = ["held-out"] * n_held + ["dev"] * (per_archetype - n_held)
            for idx, sp in enumerate(splits, start=1):
                plan.append((arch, sp, idx))

    random.Random(42).shuffle(plan)
    return plan


def generate_dataset() -> None:
    plan = build_stratified_plan(SCENARIOS_PER_ARCHETYPE, HELD_OUT_RATIO)
    total = len(plan)
    print(f"Starting stratified dataset generation: {total} scenarios across {len(ALL_ARCHETYPES)} archetypes.")

    # 1. Save manifest for reproducibility
    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    manifest_path = SNAPSHOTS_DIR / "manifest.json"
    with open(manifest_path, "w", encoding="utf-8") as f:
        json.dump({"plan": plan}, f, indent=2)
    print(f"[INIT] Saved execution manifest to {manifest_path.name}")

    # Initial heal before starting the run
    heal_all_chaos()
    wait_countdown(30, "Initial stabilization after global heal")

    for idx, (archetype_id, split, variant_idx) in enumerate(plan, start=1):
        scenario_id = f"scenario_{idx:03d}_{split}"
        
        # 2. Resumability check: Skip if JSON already exists
        if (SNAPSHOTS_DIR / f"{scenario_id}.json").exists():
            print(f"\n[{idx}/{total}] {scenario_id} already exists. Skipping.")
            continue

        print(f"\n{'='*65}\n[{idx}/{total}] {scenario_id} | Archetype: {archetype_id} (variant #{variant_idx})\n{'='*65}")

        for attempt in range(1, 3):
            # Pre-flight check
            wait_until_system_healthy(timeout_seconds=60)

            # Inject fault + generate ground truth & background deploy history
            _, deploy_history, synthetic_logs, bake_seconds = inject_fault_archetype(
                archetype_id=archetype_id,
                scenario_id=scenario_id,
                split=split,
                variant_idx=variant_idx,
            )

            # Wait for telemetry to bake
            wait_countdown(bake_seconds, f"Baking {archetype_id} telemetry")

            # Capture multi-modal snapshot
            snapshot_payload = record_snapshot(
                scenario_id=scenario_id,
                lookback_minutes=30,  # Changed from 10 to 30
                deploy_history=deploy_history,
                synthetic_logs=synthetic_logs,
            )

            # Heal system immediately
            heal_all_chaos()

            # Post-flight verification gate
            if verify_snapshot_quality(snapshot_payload):
                break
            print(f"[RETRY] Retrying {scenario_id} (attempt {attempt + 1}/2)...")
            wait_countdown(30, "Cooldown before retry")

        # Cooldown between scenarios
        wait_countdown(35, "Inter-scenario healing cooldown")

    print("\n[DONE] Stratified dataset generation complete!")


if __name__ == "__main__":
    generate_dataset()