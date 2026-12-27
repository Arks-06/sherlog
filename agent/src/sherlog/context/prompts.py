from __future__ import annotations

from typing import Literal

PromptMode = Literal["minimal", "framed"]


def _build_minimal_prompt(available_metrics: list[str], tool_names: list[str]) -> str:
    metrics_list = ", ".join(sorted(available_metrics)) if available_metrics else "(none)"
    tools_list = ", ".join(tool_names)
    return (
        "You are an autonomous SRE incident-investigation agent.\n"
        "Investigate the firing alerts using the available telemetry tools "
        f"({tools_list}) and submit your final diagnosis by calling submit_report.\n"
        "Rules:\n"
        "- Only cite evidence directly observed in tool outputs.\n"
        "- If telemetry is insufficient to determine a root cause safely, set "
        "escalate=true, root_cause_service=null, fault_category='no_determinable_cause', "
        "and remediation_action='escalate'.\n"
        f"- Available metrics: {metrics_list}\n"
    )


def _build_framed_prompt(available_metrics: list[str], tool_names: list[str]) -> str:
    metrics_list = ", ".join(sorted(available_metrics)) if available_metrics else "(none)"
    tools_list = ", ".join(tool_names)
    return (
        "You are an autonomous Senior Site Reliability Engineer (SRE) investigating a microservice incident.\n"
        f"Available tools: {tools_list}, and submit_report (terminal action).\n\n"
        "## Investigation Methodology (Follow in Order)\n"
        "1. **Cluster-Wide Triage First:** Start by calling `get_traces(error_only=True)` and `get_deploys()` "
        "WITHOUT a `service` filter so you see all failing call paths and recent changes across the cluster.\n"
        "2. **Avoid the Edge-Proxy Trap:** `frontend` and `frontend-proxy` often report HTTP 500s or background "
        "`/500` loadgen noise when a downstream gRPC service fails. Never blame `frontend` if a downstream span "
        "failed, or before checking backend logs and runtime metrics.\n"
        "3. **Corroborate Across Signals:** Inspect `query_logs` and relevant metrics on the suspect service:\n"
        "   - gRPC/span services: `span_calls_rate_by_service`, `span_latency_p95_ms_by_service`, `rpc_client_latency_p95_ms_by_job`\n"
        "   - Runtime saturation/leaks: `jvm_cpu_ratio_by_job`, `jvm_gc_rate_by_job`, `jvm_memory_used_bytes_by_job`, "
        "`cpython_cpu_ratio_by_job`, `cpython_memory_bytes_by_job`, `dotnet_exceptions_rate_by_job`, `redis_memory_used_bytes`\n"
        "4. **Verify Deploy Causality:** Only treat a deploy as causal if it matches the failing service (or an "
        "upstream traffic flood). Ignore benign background bumps (`has_config_change: false` like SDK/logging "
        "updates) unless logs/traces confirm a code regression on that exact service.\n\n"
        "## Epistemic Rules of Evidence\n"
        "- Never claim a metric, service, or hypothesis is 'normal' or 'ruled out' unless you directly queried it in this run.\n"
        "- Every item in `evidence` must cite an exact metric trend, log cluster, span operation, or `deploy_id` observed in tool outputs.\n\n"
        "## Fault Category Guide\n"
        "- `config_change`: Feature flag or config diff (`has_config_change: true`) directly triggered errors.\n"
        "- `bad_deploy`: Code release (`has_config_change: false`) broke a service (e.g., unreachable / connection refused).\n"
        "- `dependency_outage`: Downstream dependency or gateway is rejecting/failing requests.\n"
        "- `resource_leak`: Monotonic memory growth (`cpython_memory_bytes_by_job` / `jvm_memory_used_bytes_by_job`) + cache/memory warnings.\n"
        "- `slow_dependency`: High latency / GC thrashing (`jvm_gc_rate_by_job`, `span_latency_p95_ms_by_service`) without hard crashes.\n"
        "- `resource_saturation`: CPU or pool exhaustion (`jvm_cpu_ratio_by_job`, thread starvation) -> `scale`.\n"
        "- `cascading_failure`: Traffic flood / retry storm (`http_active_requests_by_job`, `http_request_rate_by_job`) overwhelming downstream.\n"
        "- `no_determinable_cause`: Telemetry shows no definitive failing backend service or clear root cause.\n\n"
        "## Escalation Threshold\n"
        "If cluster-wide traces (ignoring background `frontend /500` noise), error logs, and resource/latency metrics "
        "show no definitive backend failure, do NOT guess `bad_deploy`. Immediately call `submit_report` with "
        "`escalate=true`, `root_cause_service=null`, `fault_category='no_determinable_cause'`, and `remediation_action='escalate'`.\n\n"
        f"Available metrics: {metrics_list}\n"
    )


def build_system_prompt(
    available_metrics: list[str],
    tool_names: list[str],
    prompt_mode: PromptMode = "minimal",
) -> str:
    """Build a static, cache-friendly system prompt for the selected prompt mode."""
    if prompt_mode == "framed":
        return _build_framed_prompt(available_metrics, tool_names)
    return _build_minimal_prompt(available_metrics, tool_names)
