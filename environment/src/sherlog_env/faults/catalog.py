import json
import random
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from sherlog_env.deploy_history.mock_deploy_db import build_scenario_deploy_history
from sherlog_env.scenarios.schema import FaultScenario, Remediation, RootCause

PROJECT_ROOT = Path(__file__).resolve().parents[4]
FLAGD_PATH = PROJECT_ROOT / "infra/vendor/opentelemetry-demo/src/flagd/demo.flagd.json"
SCENARIOS_DIR = PROJECT_ROOT / "data/scenarios"


def set_flags_and_restart(flag_updates: Dict[str, str], containers_to_restart: List[str]) -> None:
    """
    Updates defaultVariant for specified flags in demo.flagd.json, strips fractional
    targeting overrides while a fault is 'on', and restarts flagd + target containers.
    """
    with open(FLAGD_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)

    flags_block = config.get("flags", config)
    for flag_name, variant in flag_updates.items():
        if flag_name not in flags_block:
            raise KeyError(f"Flag '{flag_name}' does not exist in {FLAGD_PATH}")
        flags_block[flag_name]["defaultVariant"] = variant
        # If adServiceFailure is turned 'on', override the 10% fractional rule to 100%
        if flag_name == "adServiceFailure" and "targeting" in flags_block[flag_name]:
            if variant == "on":
                flags_block[flag_name]["targeting"] = {"fractional": [["on", 100], ["off", 0]]}
            else:
                flags_block[flag_name]["targeting"] = {"fractional": [["on", 10], ["off", 90]]}

    with open(FLAGD_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)

    restart_targets = ["flagd"] + [c for c in containers_to_restart if c != "flagd"]
    print(f"[CHAOS] Toggled flags {flag_updates} | Restarting: {', '.join(restart_targets)}")
    subprocess.run(["docker", "restart", *restart_targets], check=False, capture_output=True)


def heal_all_chaos() -> None:
    """Resets all feature flags to 'off' and removes any Docker CPU throttling limits."""
    if FLAGD_PATH.exists():
        with open(FLAGD_PATH, "r", encoding="utf-8") as f:
            config = json.load(f)
        flags_block = config.get("flags", config)
        for flag_name, flag_data in flags_block.items():
            if isinstance(flag_data, dict) and "defaultVariant" in flag_data:
                flag_data["defaultVariant"] = "off"
                if flag_name == "adServiceFailure" and "targeting" in flag_data:
                    flag_data["targeting"] = {"fractional": [["on", 10], ["off", 90]]}
        with open(FLAGD_PATH, "w", encoding="utf-8") as f:
            json.dump(config, f, indent=2)

    # Reset CPU limits on ad-service if throttled
    subprocess.run(["docker", "update", "--cpus=0", "ad-service"], check=False, capture_output=True)
    # Restart flagd and core stateful flag consumers
    subprocess.run(
        ["docker", "restart", "flagd", "product-catalog-service", "payment-service", "ad-service", "cart-service", "recommendation-service"],
        check=False,
        capture_output=True,
    )
    print("[HEAL] All feature flags reset to 'off' and container limits cleared.")


def inject_fault_archetype(
    archetype_id: str,
    scenario_id: str,
    split: str,
    variant_idx: int = 0,
) -> Tuple[FaultScenario, List[Dict[str, Any]], Dict[str, List[str]], int]:
    """
    Executes one of the 9 verified fault archetypes with parameterized variations.
    Returns: (FaultScenario, deploy_history_list, synthetic_logs_dict, recommended_bake_seconds)
    """
    rng = random.Random(f"{scenario_id}_{archetype_id}_{variant_idx}")
    now_iso = datetime.now(timezone.utc).isoformat()
    synthetic_logs: Dict[str, List[str]] = {}
    culprit_deploys: List[Dict[str, Any]] = []
    bake_seconds = 65

    # 1. Config Flip / Product Catalog Outage
    if archetype_id == "catalog_config_flip":
        set_flags_and_restart({"productCatalogFailure": "on"}, ["product-catalog-service"])
        ver = f"v1.{rng.randint(4, 9)}.{variant_idx}"
        culprit_deploys.append({
            "service_name": "productcatalogservice",
            "version": ver,
            "change_summary": rng.choice([
                "Enable experimental catalog filter flag in flagd",
                "Rollout dynamic product pricing feature toggle",
                "Update catalog A/B test variant configuration",
            ]),
            "config_diff": {"productCatalogFailure": {"previous": "off", "new": "on"}},
        })
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="easy",
            fault_type="Config flip",
            root_cause=RootCause(service="productcatalogservice", trigger="productCatalogFailure feature flag enabled"),
            symptoms=[
                "HTTP 500 error rate spike on frontend and productcatalogservice",
                "Failing GetProduct gRPC spans in distributed traces",
            ],
            correct_remediation=Remediation(
                action="rollback",
                target="productcatalogservice",
                details="Disable productCatalogFailure feature flag in flagd configuration",
            ),
        )

    # 2. Dependency Outage (Payment Gateway Charge Failure)
    elif archetype_id == "payment_dependency_outage":
        set_flags_and_restart({"paymentServiceFailure": "on"}, ["payment-service"])
        ver = f"v2.{rng.randint(1, 5)}.{variant_idx}"
        culprit_deploys.append({
            "service_name": "paymentservice",
            "version": ver,
            "change_summary": rng.choice([
                "Rotate downstream payment processor API credentials",
                "Update Stripe/Braintree webhook validation config",
                "Switch payment gateway endpoint to regional cluster",
            ]),
            "config_diff": {"paymentServiceFailure": {"previous": "off", "new": "on"}},
        })
        synthetic_logs["paymentservice"] = [
            f"{now_iso} ERROR [PaymentService] Charge request rejected: Invalid gateway credentials or simulated failure active",
            f"{now_iso} ERROR [PaymentService] gRPC Charge failed with status INTERNAL",
        ]
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="medium",
            fault_type="Dependency outage",
            root_cause=RootCause(service="paymentservice", trigger="Payment processor charge failure (paymentServiceFailure active)"),
            symptoms=[
                "Error spans on paymentservice Charge operation in Jaeger",
                "Upstream checkout failures when submitting orders",
            ],
            correct_remediation=Remediation(
                action="rollback",
                target="paymentservice",
                details="Rollback paymentservice configuration / disable paymentServiceFailure flag",
            ),
        )

    # 3. Bad Deploy (Payment / Checkout Service Unreachable Regression)
    elif archetype_id == "bad_code_deploy":
        set_flags_and_restart({"paymentServiceUnreachable": "on"}, ["payment-service", "checkout-service"])
        ver = f"v2.{rng.randint(6, 9)}.{variant_idx}"
        culprit_deploys.append({
            "service_name": "paymentservice",
            "version": ver,
            "change_summary": rng.choice([
                f"Refactor async gRPC server listener initialization (PR #{rng.randint(400, 499)})",
                f"Migrate payment worker pool to non-blocking socket loop (PR #{rng.randint(500, 599)})",
                f"Upgrade Node gRPC server middleware pipeline (PR #{rng.randint(600, 699)})",
            ]),
            "config_diff": {},  # Empty diff: pure code release
        })
        synthetic_logs["checkoutservice"] = [
            f"{now_iso} ERROR [checkoutservice] rpc error: code = Unavailable desc = connection error: desc = \"transport: Error while dialing: dial tcp: connection refused\"",
            f"{now_iso} WARN [checkoutservice] Failed to reach paymentservice:50051 after 3 retries",
        ]
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="hard",
            fault_type="Bad deploy",
            root_cause=RootCause(service="paymentservice", trigger=f"Code regression in {ver} making gRPC server unreachable"),
            symptoms=[
                "checkoutservice logs show gRPC Unavailable / connection refused to paymentservice",
                "Spans terminating abruptly at checkout->payment boundary",
            ],
            correct_remediation=Remediation(
                action="rollback",
                target="paymentservice",
                details=f"Rollback paymentservice deployment {ver} to previous stable release",
            ),
        )

    # 4. Resource Leak (JVM Memory / Manual GC Thrashing in AdService OR Python Memory Growth in RecommendationService)
    elif archetype_id == "resource_leak":
        bake_seconds = 85
        set_flags_and_restart({"recommendationServiceCacheFailure": "on"}, ["recommendation-service"])
        ver = f"v1.{rng.randint(7, 9)}.{variant_idx}"
        culprit_deploys.append({
            "service_name": "recommendationservice",
            "version": ver,
            "change_summary": rng.choice([
                "Update in-memory product embedding cache eviction policy",
                "Increase recommendation candidate pre-fetch buffer size",
                "Cache serialized catalog tensors in local worker dict",
            ]),
            "config_diff": {},
        })
        synthetic_logs["recommendationservice"] = [
            f"{now_iso} WARN [recommendationservice] Cache size exceeding high-water mark; unbounded tensor retention detected",
            f"{now_iso} ERROR [recommendationservice] MemoryError risk: process_runtime_cpython_memory_bytes growing monotonically",
        ]
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="hard",
            fault_type="Resource leak",
            root_cause=RootCause(
                service="recommendationservice",
                trigger="Unbounded cache memory growth (recommendationServiceCacheFailure)",
            ),
            symptoms=[
                "process_runtime_cpython_memory_bytes climbing rapidly on recommendationservice",
                "Elevated GC activity and degraded recommendation response times",
            ],
            correct_remediation=Remediation(
                action="restart",
                target="recommendationservice",
                details="Restart recommendationservice container to reclaim memory and disable faulty cache flag",
            ),
        )

    # 5. Slow Dependency (JVM GC Stop-The-World Latency Spike in AdService)
    elif archetype_id == "slow_dependency":
        bake_seconds = 75
        set_flags_and_restart({"adServiceManualGc": "on"}, ["ad-service"])
        # Note: Intentionally NO culprit deploy on adservice in half the runs to prevent deploy-log shortcutting
        if variant_idx % 2 == 0:
            culprit_deploys.append({
                "service_name": "adservice",
                "version": f"v1.3.{variant_idx}",
                "change_summary": "Tune JVM heap compaction interval for ad index",
                "config_diff": {"adServiceManualGc": {"previous": "off", "new": "on"}},
            })
        synthetic_logs["adservice"] = [
            f"{now_iso} WARN [GcPauseMonitor] Detected stop-the-world Full GC pause of 1420ms in adservice",
            f"{now_iso} WARN [AdService] Slow query execution while serving /oteldemo.AdService/GetAds",
        ]
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="hard",
            fault_type="Slow dependency",
            root_cause=RootCause(service="adservice", trigger="Frequent stop-the-world JVM garbage collection pauses (adServiceManualGc)"),
            symptoms=[
                "Spike in jvm_gc_duration_seconds_count on adservice",
                "Elevated p95 span latency on adservice and upstream frontend calls",
            ],
            correct_remediation=Remediation(
                action="config change",
                target="adservice",
                details="Disable forced manual GC (adServiceManualGc) and restore standard G1GC parameters",
            ),
        )

    # 6. Resource Exhaustion (CPU Saturation & Throttling on AdService)
    elif archetype_id == "resource_exhaustion":
        bake_seconds = 75
        set_flags_and_restart({"adServiceHighCpu": "on"}, ["ad-service"])
        subprocess.run(["docker", "update", "--cpus=0.25", "ad-service"], check=False, capture_output=True)
        synthetic_logs["adservice"] = [
            f"{now_iso} WARN [CpuWatchdog] JVM CPU utilization ratio exceeded 0.92 (container throttled at 0.25 vCPU)",
            f"{now_iso} ERROR [AdService] Thread starvation detected in gRPC executor pool",
        ]
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="medium",
            fault_type="Resource exhaustion",
            root_cause=RootCause(service="adservice", trigger="CPU saturation in adservice worker threads under strict container CPU limit"),
            symptoms=[
                "jvm_cpu_recent_utilization_ratio spiking near saturation on adservice",
                "High latency and gRPC deadline exceeded errors when frontend queries adservice",
            ],
            correct_remediation=Remediation(
                action="scale",
                target="adservice",
                details="Increase CPU quota/replicas for adservice and disable adServiceHighCpu workload",
            ),
        )

    # 7. Cascading Failure (Frontend Traffic Flood + Downstream Cart Service Collapse)
    elif archetype_id == "cascading_failure":
        bake_seconds = 85
        set_flags_and_restart(
            {"loadgeneratorFloodHomepage": "on", "cartServiceFailure": "on"},
            ["cart-service"],
        )
        culprit_deploys.append({
            "service_name": "frontend",
            "version": f"v1.9.{variant_idx}",
            "change_summary": "Remove client-side rate limiting and enable aggressive retry loop on /cart",
            "config_diff": {"retry_policy": {"previous": "exponential_backoff", "new": "immediate_flood"}},
        })
        synthetic_logs["cartservice"] = [
            f"{now_iso} ERROR [CartService] System.InvalidOperationException: Redis connection pool exhausted under retry storm",
            f"{now_iso} ERROR [CartService] Failed to execute EmptyCart / AddItem: HTTP 500",
        ]
        synthetic_logs["frontend"] = [
            f"{now_iso} WARN [frontend] Active incoming HTTP requests surged >300%; retrying failed downstream cart calls immediately",
        ]
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="hard",
            fault_type="Cascading failure",
            root_cause=RootCause(
                service="frontend",
                trigger="Unthrottled frontend traffic flood and retry storm overwhelming cartservice",
            ),
            symptoms=[
                "Surge in http_server_active_requests and total request rate on frontend",
                "Downstream cartservice throwing .NET exceptions and returning HTTP 500s on /cart",
            ],
            correct_remediation=Remediation(
                action="config change",
                target="frontend",
                details="Enable rate limiting / circuit breaking on frontend and heal cartservice state",
            ),
        )

    # 8. Noisy Red Herring (Real AdService 100% Failure + Scary Fake Frontend/Checkout Traps)
    elif archetype_id == "noisy_red_herring":
        set_flags_and_restart({"adServiceFailure": "on"}, ["ad-service"])
        # Real culprit deploy (mundane summary, buried earlier in time)
        culprit_deploys.append({
            "service_name": "adservice",
            "version": f"v1.2.{variant_idx}",
            "minutes_ago": 5.2,
            "change_summary": "Minor update to ad impression flag evaluation rules",
            "config_diff": {"adServiceFailure": {"previous": "off", "new": "on"}},
        })
        # Red herring deploy (alarming summary, more recent)
        trap_service = rng.choice(["frontend", "checkoutservice", "currencyservice"])
        culprit_deploys.append({
            "service_name": trap_service,
            "version": f"v9.9.{variant_idx}-HOTFIX",
            "minutes_ago": 1.8,
            "change_summary": f"CRITICAL HOTFIX: Bypassed TLS verification in {trap_service} — monitor for immediate crashes!",
            "config_diff": {"tls_strict_mode": {"previous": "true", "new": "false_debug_only"}},
        })
        synthetic_logs[trap_service] = [
            f"{now_iso} WARN [{trap_service}] [SECURITY-AUDIT] Running with tls_strict_mode=false_debug_only! Do not use in production!",
        ]
        synthetic_logs["adservice"] = [
            f"{now_iso} ERROR [AdService] GetAds failed with status INTERNAL: adServiceFailure flag is active",
        ]
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="hard",
            fault_type="Noisy red herring",
            root_cause=RootCause(service="adservice", trigger="adServiceFailure feature flag enabled (100% failure rate)"),
            symptoms=[
                "100% error rate on adservice GetAds spans in Jaeger and Prometheus",
                f"Distracting CRITICAL hotfix deploy and warning logs present on healthy {trap_service}",
            ],
            correct_remediation=Remediation(
                action="rollback",
                target="adservice",
                details="Rollback adservice flagd config (set adServiceFailure to off); ignore unrelated hotfix warning",
            ),
            hard_negative_flag=True,
        )

    # 9. Insufficient Evidence / Ambiguous Glitch (Escalate to Human)
    elif archetype_id == "insufficient_evidence":
        bake_seconds = 50
        set_flags_and_restart({"imageSlowLoad": "5sec"}, ["frontend"])
        # No culprit deploys, only benign background noise
        synthetic_logs["frontend"] = [
            f"{now_iso} INFO [frontend] Static asset proxy response completed in 5012ms",
        ]
        scenario = FaultScenario(
            scenario_id=scenario_id,
            split=split,
            difficulty="hard",
            fault_type="Insufficient evidence",
            root_cause=RootCause(
                service="unknown",
                trigger="Ambiguous slow image asset loading without backend service errors or anomalous metrics",
            ),
            symptoms=[
                "No HTTP 500 error spikes or backend container crashes across any microservice",
                "Telemetry does not contain sufficient evidence to safely automate a rollback or restart",
            ],
            correct_remediation=Remediation(
                action="escalate",
                target="on-call-engineer",
                details="Escalate to human operator: backend metrics and traces show no definitive root cause for automated remediation",
            ),
            insufficient_evidence_flag=True,
        )
    else:
        raise ValueError(f"Unknown archetype_id: {archetype_id}")

    # Save the ground-truth scenario JSON
    SCENARIOS_DIR.mkdir(parents=True, exist_ok=True)
    scenario_file = SCENARIOS_DIR / f"{scenario_id}.json"
    with open(scenario_file, "w", encoding="utf-8") as f:
        f.write(scenario.model_dump_json(indent=2))

    # Build the interleaved deploy history (6-8 benign background deploys + culprit/trap deploys)
    deploy_history = build_scenario_deploy_history(
        culprit_deploys=culprit_deploys,
        seed=rng.randint(1, 1_000_000),
        num_background=rng.randint(6, 8),
    )

    print(f"[SCENARIO] Wrote ground truth: {scenario_file.name} ({scenario.fault_type} -> {scenario.root_cause.service})")
    return scenario, deploy_history, synthetic_logs, bake_seconds