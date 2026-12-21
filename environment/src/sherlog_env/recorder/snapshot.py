import json
import subprocess
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

# Define target endpoints based on your Docker port mappings
PROMETHEUS_BASE_URL = "http://localhost:4002"
JAEGER_API_BASE_URL = "http://localhost:8081/jaeger/ui/api"
PROJECT_ROOT = Path(__file__).resolve().parents[4]
SNAPSHOTS_DIR = PROJECT_ROOT / "data/snapshots"

# Map logical service names to their Docker container names in v1.11.0
SERVICE_CONTAINER_MAP = {
    "frontend": "frontend",
    "frontend-proxy": "frontend-proxy",
    "productcatalogservice": "product-catalog-service",
    "cartservice": "cart-service",
    "checkoutservice": "checkout-service",
    "paymentservice": "payment-service",
    "adservice": "ad-service",
    "recommendationservice": "recommendation-service",
    "currencyservice": "currency-service",
    "quoteservice": "quote-service",
    "shippingservice": "shipping-service",
    "flagd": "flagd",
}

JAEGER_SERVICES = ["frontend", "frontend-proxy", "adservice", "paymentservice", "flagd"]

# Structured Golden Signal + Runtime PromQL queries for time-series range capture
PROMQL_RANGE_QUERIES = {
    # HTTP & Span Request Rates
    "http_request_rate_by_job": 'sum by (job, http_response_status_code) (rate(http_server_request_duration_seconds_count[2m]))',
    "http_error_500_rate_by_job": 'sum by (job) (rate(http_server_request_duration_seconds_count{http_response_status_code="500"}[2m]))',
    "span_calls_rate_by_service": 'sum by (service_name, status_code) (rate(calls_total[2m]))',

    # Latency Quantiles (p95)
    "http_latency_p95_by_job": 'histogram_quantile(0.95, sum by (le, job) (rate(http_server_request_duration_seconds_bucket[2m])))',
    "span_latency_p95_ms_by_service": 'histogram_quantile(0.95, sum by (le, service_name) (rate(duration_milliseconds_bucket[2m])))',
    "rpc_client_latency_p95_ms_by_job": 'histogram_quantile(0.95, sum by (le, job, rpc_service) (rate(rpc_client_duration_milliseconds_bucket[2m])))',

    # Active Requests & Event Loop
    "http_active_requests_by_job": 'sum by (job) (http_server_active_requests)',
    "nodejs_eventloop_p99_by_job": 'max by (job) (nodejs_eventloop_delay_p99_seconds)',

    # Language-Specific CPU & Memory Utilization
    "jvm_cpu_ratio_by_job": 'max by (job) (jvm_cpu_recent_utilization_ratio)',
    "jvm_memory_used_bytes_by_job": 'sum by (job) (jvm_memory_used_bytes)',
    "jvm_gc_rate_by_job": 'sum by (job) (rate(jvm_gc_duration_seconds_count[2m]))',
    "cpython_cpu_ratio_by_job": 'max by (job) (process_runtime_cpython_cpu_utilization_ratio)',
    "cpython_memory_bytes_by_job": 'max by (job) (process_runtime_cpython_memory_bytes)',
    "dotnet_heap_bytes_by_job": 'max by (job) (process_runtime_dotnet_gc_heap_size_bytes)',
    "dotnet_exceptions_rate_by_job": 'sum by (job) (rate(process_runtime_dotnet_exceptions_count_total[2m]))',
    "go_heap_inuse_bytes_by_job": 'max by (job) (process_runtime_go_mem_heap_inuse_bytes)',
    "go_goroutines_by_job": 'max by (job) (process_runtime_go_goroutines)',
    "v8js_heap_used_bytes_by_job": 'max by (job) (v8js_memory_heap_used_bytes)',
    "redis_memory_used_bytes": 'max(redis_memory_used_bytes)',
}


def http_get_json(url: str, timeout: int = 10) -> Dict[str, Any]:
    """Helper to query local telemetry endpoints without extra dependencies."""
    req = urllib.request.Request(url, headers={"User-Agent": "Sherlog-Recorder/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def fetch_prometheus_range(
    promql_query: str, lookback_seconds: int = 600, step_seconds: int = 15
) -> List[Dict[str, Any]]:
    """Queries Prometheus /api/v1/query_range to capture time-series vectors."""
    end_ts = time.time()
    start_ts = end_ts - lookback_seconds
    params = urllib.parse.urlencode({
        "query": promql_query,
        "start": f"{start_ts:.0f}",
        "end": f"{end_ts:.0f}",
        "step": f"{step_seconds}s",
    })
    url = f"{PROMETHEUS_BASE_URL}/api/v1/query_range?{params}"
    try:
        data = http_get_json(url)
        if data.get("status") == "success":
            return data.get("data", {}).get("result", [])
    except Exception as exc:
        print(f"[WARN] Failed Prometheus range query '{promql_query[:40]}...': {exc}")
    return []


def fetch_prometheus_alerts() -> List[Dict[str, Any]]:
    """Queries Prometheus active alerts."""
    url = f"{PROMETHEUS_BASE_URL}/api/v1/alerts"
    try:
        data = http_get_json(url)
        if data.get("status") == "success":
            return data.get("data", {}).get("alerts", [])
    except Exception as exc:
        print(f"[WARN] Failed to fetch Prometheus alerts: {exc}")
    return []


def fetch_jaeger_traces(
    service_name: str, lookback_seconds: int = 600, limit: int = 15
) -> List[Dict[str, Any]]:
    """Fetches both general and error-tagged traces for a service from Jaeger."""
    end_time_micros = int(time.time() * 1_000_000)
    start_time_micros = end_time_micros - (lookback_seconds * 1_000_000)
    traces_by_id: Dict[str, Dict[str, Any]] = {}

    query_variants = [
        {"service": service_name, "start": start_time_micros, "end": end_time_micros, "limit": limit},
        {"service": service_name, "start": start_time_micros, "end": end_time_micros, "limit": 10, "tags": '{"error":"true"}'},
    ]

    for query_params in query_variants:
        params = urllib.parse.urlencode(query_params)
        url = f"{JAEGER_API_BASE_URL}/traces?{params}"
        try:
            data = http_get_json(url)
            for trace in data.get("data", []) or []:
                tid = trace.get("traceID")
                if tid:
                    traces_by_id[tid] = trace
        except Exception as exc:
            print(f"[WARN] Failed to fetch Jaeger traces for {service_name}: {exc}")

    return list(traces_by_id.values())


def fetch_container_logs(max_lines: int = 120) -> Dict[str, List[str]]:
    """Captures the most recent Docker container stdout/stderr logs across all microservices."""
    logs_snapshot: Dict[str, List[str]] = {}
    for service_name, container_name in SERVICE_CONTAINER_MAP.items():
        try:
            result = subprocess.run(
                ["docker", "logs", "--since", "30m", "--timestamps", container_name],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
            )
            combined = (result.stdout or "") + "\n" + (result.stderr or "")
            lines = [line.strip() for line in combined.splitlines() if line.strip()]
            logs_snapshot[service_name] = lines[-max_lines:]
        except Exception as exc:
            logs_snapshot[service_name] = [f"[ERROR capturing logs for {container_name}: {exc}]"]
    return logs_snapshot


def record_snapshot(
    scenario_id: str,
    lookback_minutes: int = 30,
    deploy_history: Optional[List[Dict[str, Any]]] = None,
    synthetic_logs: Optional[Dict[str, List[str]]] = None,
) -> Dict[str, Any]:
    """
    Pulls Prometheus time-series ranges, firing alerts, multi-service Jaeger traces,
    Docker container logs, and per-scenario deploy history into an immutable JSON snapshot.
    """
    print(f"[RECORDER] Capturing multi-modal telemetry snapshot for '{scenario_id}'...")
    lookback_seconds = lookback_minutes * 60

    # 1. Prometheus Time-Series Range Metrics (all 19 Golden Signal & Runtime queries)
    metrics_snapshot = {
        name: fetch_prometheus_range(query, lookback_seconds=lookback_seconds, step_seconds=60)
        for name, query in PROMQL_RANGE_QUERIES.items()
    }

    # 2. Prometheus Active Alerts
    alerts_snapshot = fetch_prometheus_alerts()

    # 3. Jaeger Distributed Traces across all registered Jaeger services
    traces_snapshot = {
        svc: fetch_jaeger_traces(svc, lookback_seconds=lookback_seconds, limit=15)
        for svc in JAEGER_SERVICES
    }

    # 4. Container Logs across all 12 microservices (+ optional synthetic log injection)
    logs_snapshot = fetch_container_logs(max_lines=120)
    if synthetic_logs:
        for svc, extra_lines in synthetic_logs.items():
            logs_snapshot.setdefault(svc, []).extend(extra_lines)

    snapshot_payload = {
        "scenario_id": scenario_id,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "lookback_window_seconds": lookback_seconds,
        "telemetry": {
            "alerts": alerts_snapshot,
            "metrics_range": metrics_snapshot,
            "traces": traces_snapshot,
            "logs": logs_snapshot,
            "deploy_history": deploy_history or [],
        },
    }

    SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    destination = SNAPSHOTS_DIR / f"{scenario_id}.json"
    with open(destination, "w", encoding="utf-8") as f:
        json.dump(snapshot_payload, f, indent=2)

    non_empty_metrics = sum(1 for v in metrics_snapshot.values() if len(v) > 0)
    total_traces = sum(len(v) for v in traces_snapshot.values())
    non_empty_logs = sum(1 for v in logs_snapshot.values() if len(v) > 0)

    print(f"[RECORDER] Successfully captured snapshot: {destination.name}")
    print(f"           - Alerts captured:          {len(alerts_snapshot)}")
    print(f"           - Populated metric queries: {non_empty_metrics}/{len(metrics_snapshot)}")
    print(f"           - Total traces across svcs: {total_traces}")
    print(f"           - Containers with logs:     {non_empty_logs}/{len(logs_snapshot)}")
    return snapshot_payload


if __name__ == "__main__":
    record_snapshot(scenario_id="scenario_test_upgrade_001")