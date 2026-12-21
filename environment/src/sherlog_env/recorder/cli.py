#!/usr/bin/env python3
"""
Single-command CLI to inject a fault archetype, await Prometheus alert / telemetry bake,
record a full multi-modal snapshot (metrics, traces, logs, alerts, deploy history),
and heal the environment.

Usage examples:
  uv run python -m sherlog_env.recorder --list-archetypes
  uv run python -m sherlog_env.recorder --archetype catalog_config_flip
  uv run python -m sherlog_env.recorder --archetype resource_exhaustion --scenario-id incident_manual_001
  uv run python -m sherlog_env.recorder --heal-only
"""

import argparse
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import List

from sherlog_env.faults.catalog import heal_all_chaos, inject_fault_archetype
from sherlog_env.recorder.snapshot import fetch_prometheus_alerts, record_snapshot

ARCHETYPE_DESCRIPTIONS = {
    "catalog_config_flip": "Config Change: productCatalogFailure flag enabled -> frontend HTTP 500 error spike",
    "payment_dependency_outage": "Dependency Outage: paymentServiceFailure active -> checkout payment rejection",
    "bad_code_deploy": "Bad Deploy: paymentServiceUnreachable -> gRPC connection refused / unavailable",
    "resource_leak": "Memory Leak: recommendationServiceCacheFailure -> CPython memory growth",
    "slow_dependency": "Slow Dependency: adServiceManualGc -> stop-the-world JVM GC latency spike",
    "resource_exhaustion": "Resource Exhaustion: adServiceHighCpu + 0.25 vCPU limit -> CPU saturation",
    "cascading_failure": "Cascading Failure: traffic flood -> cartservice Redis pool exhaustion",
    "noisy_red_herring": "Red Herring: real adservice failure masked by alarming benign hotfix on frontend",
    "insufficient_evidence": "Insufficient Evidence: ambiguous slow asset load -> human escalation protocol",
}


def wait_for_alert(timeout_seconds: int = 90, poll_interval: int = 5) -> List[dict]:
    """Polls Prometheus active alerts until at least one alert is firing, or timeout."""
    print(f"[*] Polling Prometheus for firing alerts (up to {timeout_seconds}s)...")
    start = time.time()
    while time.time() - start < timeout_seconds:
        alerts = fetch_prometheus_alerts()
        firing = [a for a in alerts if a.get("state") == "firing"]
        if firing:
            names = [a.get("labels", {}).get("alertname", "Unknown") for a in firing]
            print(f"[+] Alert(s) detected firing: {', '.join(names)}")
            return firing
        time.sleep(poll_interval)
    print("[-] No firing alerts detected within timeout window (proceeding with snapshot).")
    return []


def run_incident_checkpoint(
    archetype_id: str,
    scenario_id: str = None,
    split: str = "dev",
    bake_seconds: int = None,
    wait_alert: bool = True,
    auto_heal: bool = True,
) -> Path:
    if archetype_id not in ARCHETYPE_DESCRIPTIONS:
        print(f"Error: Unknown archetype '{archetype_id}'.")
        print(f"Available archetypes: {list(ARCHETYPE_DESCRIPTIONS.keys())}")
        sys.exit(1)

    if not scenario_id:
        ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        scenario_id = f"incident_{ts}_{archetype_id}"

    print("=" * 70)
    print(f"SHERLOG INCIDENT CHECKPOINT: {scenario_id}")
    print(f"Archetype:   {archetype_id}")
    print(f"Description: {ARCHETYPE_DESCRIPTIONS[archetype_id]}")
    print(f"Split:       {split}")
    print("=" * 70)

    # 1. Inject fault
    print(f"\n[Step 1/4] Injecting fault archetype '{archetype_id}'...")
    scenario, deploy_history, synthetic_logs, rec_bake = inject_fault_archetype(
        archetype_id=archetype_id,
        scenario_id=scenario_id,
        split=split,
        variant_idx=1,
    )

    bake_time = bake_seconds if bake_seconds is not None else rec_bake
    print(f"           Recommended telemetry bake window: {bake_time}s")

    # 2. Wait for alert / bake telemetry
    print(f"\n[Step 2/4] Awaiting alert & baking telemetry for {bake_time}s...")
    if wait_alert and archetype_id != "insufficient_evidence":
        wait_for_alert(timeout_seconds=min(bake_time, 90))
        remaining = max(10, bake_time - 30)
        print(f"           Allowing metrics & traces to accumulate ({remaining}s)...")
        time.sleep(remaining)
    else:
        for rem in range(bake_time, 0, -15):
            print(f"           ... {rem}s remaining")
            time.sleep(min(15, rem))

    # 3. Snapshot telemetry
    print(f"\n[Step 3/4] Capturing multi-modal telemetry snapshot...")
    snapshot = record_snapshot(
        scenario_id=scenario_id,
        lookback_minutes=30,
        deploy_history=deploy_history,
        synthetic_logs=synthetic_logs,
    )

    # 4. Heal chaos
    if auto_heal:
        print(f"\n[Step 4/4] Healing all chaos and resetting environment...")
        heal_all_chaos()
    else:
        print(f"\n[Step 4/4] Skipping auto-heal (--no-heal specified). Environment remains faulted.")

    output_path = Path("data/snapshots") / f"{scenario_id}.json"
    print("\n" + "=" * 70)
    print(f"[SUCCESS] Incident checkpoint complete!")
    print(f"Snapshot saved:   {output_path.resolve()}")
    print(f"Ground truth:     data/scenarios/{scenario_id}.json")
    print(f"Root Cause Svc:   {scenario.root_cause.service}")
    print(f"Remediation:      {scenario.correct_remediation.action} -> {scenario.correct_remediation.target}")
    print("=" * 70)
    return output_path


def main():
    parser = argparse.ArgumentParser(
        description="Sherlog Incident Checkpoint CLI: Inject fault, wait for telemetry/alert, capture snapshot, and heal."
    )
    parser.add_argument(
        "-a", "--archetype",
        type=str,
        choices=list(ARCHETYPE_DESCRIPTIONS.keys()),
        help="Fault archetype to inject",
    )
    parser.add_argument(
        "-s", "--scenario-id",
        type=str,
        default=None,
        help="Optional custom identifier for this incident scenario",
    )
    parser.add_argument(
        "--split",
        type=str,
        choices=["dev", "held-out"],
        default="dev",
        help="Dataset split tag (default: dev)",
    )
    parser.add_argument(
        "--bake",
        type=int,
        default=None,
        help="Custom telemetry bake time in seconds (overrides archetype default)",
    )
    parser.add_argument(
        "--no-wait-alert",
        action="store_true",
        help="Do not poll for active alerts before capturing snapshot",
    )
    parser.add_argument(
        "--no-heal",
        action="store_true",
        help="Leave fault active in environment after snapshot capture",
    )
    parser.add_argument(
        "--heal-only",
        action="store_true",
        help="Immediately reset all feature flags and container resource limits to normal",
    )
    parser.add_argument(
        "--list-archetypes",
        action="store_true",
        help="Print list of available fault archetypes and exit",
    )

    args = parser.parse_args()

    if args.list_archetypes:
        print("\nAvailable Fault Archetypes:")
        print("-" * 65)
        for name, desc in ARCHETYPE_DESCRIPTIONS.items():
            print(f"  {name:<28} : {desc}")
        print("-" * 65)
        sys.exit(0)

    if args.heal_only:
        print("Executing global environment heal...")
        heal_all_chaos()
        print("Done.")
        sys.exit(0)

    if not args.archetype:
        parser.print_help()
        sys.exit(1)

    run_incident_checkpoint(
        archetype_id=args.archetype,
        scenario_id=args.scenario_id,
        split=args.split,
        bake_seconds=args.bake,
        wait_alert=not args.no_wait_alert,
        auto_heal=not args.no_heal,
    )


if __name__ == "__main__":
    main()

