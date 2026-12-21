import random
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

ALL_SERVICES = [
    "frontend",
    "frontend-proxy",
    "productcatalogservice",
    "cartservice",
    "checkoutservice",
    "paymentservice",
    "adservice",
    "recommendationservice",
    "currencyservice",
    "quoteservice",
    "shippingservice",
]

BENIGN_CHANGE_TEMPLATES = [
    "Bump OpenTelemetry SDK minor dependency version",
    "Update gRPC keepalive timeout parameters",
    "Refactor internal structured logging format",
    "Routine container base image security patch",
    "Optimize protobuf serialization buffer allocation",
    "Add prometheus scrape label annotations",
    "Update CI/CD build metadata tags",
    "Refresh TLS certificate bundle in trust store",
    "Adjust healthcheck probe interval to 15s",
    "Clean up deprecated environment variables",
]


def _random_version(rng: random.Random) -> str:
    return f"v{rng.randint(1, 3)}.{rng.randint(0, 12)}.{rng.randint(0, 9)}"


def build_scenario_deploy_history(
    culprit_deploys: Optional[List[Dict[str, Any]]] = None,
    seed: Optional[int] = None,
    num_background: int = 7,
) -> List[Dict[str, Any]]:
    """
    Generates a realistic per-scenario deployment log containing 6-9 benign background
    deploys interleaved around the incident window, plus any culprit or red-herring deploys.
    """
    rng = random.Random(seed)
    now = datetime.now(timezone.utc)
    events: List[Dict[str, Any]] = []

    # 1. Generate benign background noise deploys (-45m to -1m before snapshot)
    for _ in range(num_background):
        svc = rng.choice(ALL_SERVICES)
        minutes_ago = rng.uniform(1.0, 45.0)
        ts = now - timedelta(minutes=minutes_ago)
        events.append({
            "deploy_id": f"dep_{uuid.uuid4().hex[:8]}",
            "timestamp": ts.isoformat(),
            "service_name": svc,
            "version": _random_version(rng),
            "change_summary": rng.choice(BENIGN_CHANGE_TEMPLATES),
            "config_diff": {},
        })

    # 2. Insert culprit and/or red-herring deploys (-6m to -2m before snapshot)
    # Because background deploys go up to -1m, the culprit is NOT always the last row!
    for idx, c_dep in enumerate(culprit_deploys or []):
        minutes_ago = c_dep.get("minutes_ago", rng.uniform(2.5, 5.5))
        ts = now - timedelta(minutes=minutes_ago)
        events.append({
            "deploy_id": f"dep_{uuid.uuid4().hex[:8]}",
            "timestamp": ts.isoformat(),
            "service_name": c_dep["service_name"],
            "version": c_dep.get("version") or _random_version(rng),
            "change_summary": c_dep["change_summary"],
            "config_diff": c_dep.get("config_diff", {}),
        })

    # Sort chronologically (oldest first, newest last)
    events.sort(key=lambda x: x["timestamp"])
    return events


def record_deploy(
    service_name: str,
    version: str,
    change_summary: str,
    config_diff: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Legacy helper kept for backward compatibility with standalone fault scripts."""
    entry = {
        "deploy_id": f"dep_{uuid.uuid4().hex[:8]}",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "service_name": service_name,
        "version": version,
        "change_summary": change_summary,
        "config_diff": config_diff or {},
    }
    print(f"[DEPLOY-LOG] Recorded deploy for {service_name} ({version})")
    return entry