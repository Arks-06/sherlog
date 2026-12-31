from __future__ import annotations

import json
import re
import time
from typing import Any, Literal

from pydantic import ValidationError

from sherlog.models import IncidentReport, ToolExecutionResult
from sherlog.tools.backend import TelemetryBackend

DEFAULT_MAX_OUTPUT_CHARS = 12_000

VALID_SERVICES = (
    "adservice",
    "cartservice",
    "checkoutservice",
    "currencyservice",
    "frontend",
    "frontend-proxy",
    "paymentservice",
    "productcatalogservice",
    "quoteservice",
    "recommendationservice",
    "shippingservice",
)

VALID_ENGINEERED_TOOL_NAMES = (
    "query_metrics",
    "get_traces",
    "query_logs",
    "get_deploys",
    "submit_report",
)

_HTTP_ONLY_METRICS = frozenset(
    {
        "http_request_rate_by_job",
        "http_error_500_rate_by_job",
        "http_latency_p95_by_job",
        "http_active_requests_by_job",
    }
)

_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)
_TS_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?\s*")
_NUM_RE = re.compile(r"\b\d+(?:\.\d+)?\b")
_HEX_RE = re.compile(r"\b[0-9a-fA-F]{12,}\b")


def get_engineered_tool_schemas(
    available_metrics: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Return agent-ergonomic OpenAI-format tool schemas for Phase 3 ACI."""
    metric_prop: dict[str, Any] = {
        "type": "string",
        "description": (
            "Metric name to summarize. Use span_calls_rate_by_service or "
            "span_latency_p95_ms_by_service for gRPC services; use http_* metrics for frontend."
        ),
    }
    if available_metrics:
        metric_prop["enum"] = sorted(available_metrics)

    service_prop: dict[str, Any] = {
        "type": ["string", "null"],
        "enum": [*VALID_SERVICES, None],
        "description": "Exact microservice name filter; omit or pass null for all services.",
    }
    detail_prop: dict[str, Any] = {
        "type": "string",
        "enum": ["concise", "detailed"],
        "default": "concise",
        "description": "Use 'concise' (default) for compact summaries; 'detailed' for more items.",
    }

    return [
        {
            "type": "function",
            "function": {
                "name": "get_traces",
                "description": (
                    "Inspect distributed Jaeger traces as compact service-to-service call chains. "
                    "Use FIRST when an edge service (like frontend) returns HTTP 500 or high latency "
                    "to identify which downstream dependency span actually failed."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "service": {
                            **service_prop,
                            "description": "Optional service filter; omit to inspect all error traces.",
                        },
                        "error_only": {
                            "type": "boolean",
                            "default": True,
                            "description": "If true (default), return only traces containing error spans.",
                        },
                        "limit": {
                            "type": "integer",
                            "default": 15,
                            "description": "Maximum number of traces to inspect (default 15).",
                        },
                        "detail_level": detail_prop,
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "query_metrics",
                "description": (
                    "Query Prometheus metrics and return summarized time-series trends "
                    "(first, latest, min, max, delta_pct, trend) instead of raw timestamp arrays. "
                    "Use to confirm error spikes, latency jumps, CPU saturation, or memory growth."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "metric_name": metric_prop,
                        "service": service_prop,
                        "window_minutes": {
                            "type": "integer",
                            "default": 30,
                            "description": "Lookback window in minutes (default 30).",
                        },
                        "detail_level": detail_prop,
                    },
                    "required": ["metric_name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "query_logs",
                "description": (
                    "Search container logs and return deduplicated message clusters sorted with "
                    "ERROR and WARN entries first. Use after identifying a suspect service from "
                    "traces or metrics."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "service": service_prop,
                        "query": {
                            "type": "string",
                            "description": "Optional case-insensitive substring filter.",
                        },
                        "window_minutes": {
                            "type": "integer",
                            "default": 30,
                            "description": "Lookback window in minutes (default 30).",
                        },
                        "limit": {
                            "type": "integer",
                            "default": 50,
                            "description": "Maximum log lines to scan (default 50).",
                        },
                        "detail_level": detail_prop,
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_deploys",
                "description": (
                    "Fetch recent deployments and config/feature-flag diffs, newest first. "
                    "Omit 'service' to see all recent deploys across the cluster."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "service": service_prop,
                        "window_minutes": {
                            "type": "integer",
                            "default": 60,
                            "description": "Lookback window in minutes (default 60).",
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "submit_report",
                "description": "Submit the final structured incident root-cause report.",
                "parameters": IncidentReport.model_json_schema(),
            },
        },
    ]


def _extract_service_from_labels(labels: dict[str, Any]) -> str:
    if labels.get("service_name"):
        return str(labels["service_name"])
    job = str(labels.get("job", ""))
    if "/" in job:
        return job.rsplit("/", 1)[-1]
    return job or "unknown"


def _classify_trend(values: list[float]) -> tuple[str, float | None]:
    if not values:
        return "flat", None
    first = values[0]
    latest = values[-1]
    peak = max(values)
    if peak == 0 and latest == 0:
        return "flat", 0.0

    if first == 0:
        delta_pct = None if latest == 0 else 100.0
        trend = "spiking" if latest > 0 else "flat"
        return trend, delta_pct

    delta_pct = round(((latest - first) / abs(first)) * 100.0, 1)
    if delta_pct >= 50.0 or (peak > first * 2.0 and latest > first):
        trend = "spiking"
    elif delta_pct >= 15.0:
        trend = "rising"
    elif delta_pct <= -15.0:
        trend = "falling"
    else:
        trend = "flat"
    return trend, delta_pct


def _summarize_metrics(
    series_list: list[dict[str, Any]],
    detail_level: Literal["concise", "detailed"],
) -> dict[str, Any]:
    summarized: list[dict[str, Any]] = []
    omitted_zero = 0

    for item in series_list:
        labels = item.get("metric", {})
        raw_vals = item.get("values", [])
        nums: list[float] = []
        for pair in raw_vals:
            if len(pair) >= 2:
                try:
                    nums.append(float(pair[1]))
                except (TypeError, ValueError):
                    continue
        if not nums:
            continue

        peak = max(nums)
        if detail_level == "concise" and peak == 0.0 and min(nums) == 0.0:
            omitted_zero += 1
            continue

        trend, delta_pct = _classify_trend(nums)
        kept_labels = {
            k: v
            for k, v in labels.items()
            if k in {"http_response_status_code", "status_code", "rpc_service"}
        }
        entry: dict[str, Any] = {
            "service": _extract_service_from_labels(labels),
            "first": round(nums[0], 4),
            "latest": round(nums[-1], 4),
            "min": round(min(nums), 4),
            "max": round(peak, 4),
            "delta_pct": delta_pct,
            "trend": trend,
            "points": len(nums),
        }
        if kept_labels:
            entry["labels"] = kept_labels
        summarized.append(entry)

    summarized.sort(key=lambda x: (x["trend"] == "flat", -x["max"]))
    if detail_level == "concise":
        summarized = summarized[:15]

    return {
        "series": summarized,
        "omitted_zero_series": omitted_zero,
    }


def _span_error_details(span: dict[str, Any]) -> tuple[bool, str | None]:
    is_err = False
    msg: str | None = None
    for tag in span.get("tags", []):
        k = tag.get("key")
        v = tag.get("value")
        if k == "error" and str(v).lower() == "true":
            is_err = True
        elif k in {"otel.status_description", "exception.message", "rpc.grpc.status_code"} and v:
            msg = f"{k}={v}"
    return is_err, msg


def _is_known_noise_trace(error_spans: list[dict[str, Any]]) -> bool:
    """Return True if every error span matches known OTel Demo background noise."""
    if not error_spans:
        return False
    for sp in error_spans:
        op = str(sp.get("operation", ""))
        detail = str(sp.get("detail", ""))
        is_flagd_stream = "flagd.evaluation.v1.Service/EventStream" in op and "14" in detail
        is_gcp_metadata = "metadata.google.internal" in detail
        if not (is_flagd_stream or is_gcp_metadata):
            return False
    return True


def _summarize_traces(
    traces: list[dict[str, Any]],
    detail_level: Literal["concise", "detailed"],
) -> dict[str, Any]:
    grouped: dict[str, dict[str, Any]] = {}
    raw_summaries: list[dict[str, Any]] = []

    for trace in traces:
        procs = {
            pid: pinfo.get("serviceName", "unknown")
            for pid, pinfo in trace.get("processes", {}).items()
        }
        spans = sorted(trace.get("spans", []), key=lambda s: s.get("startTime", 0))
        if not spans:
            continue

        path_parts: list[str] = []
        error_spans: list[dict[str, Any]] = []
        max_dur_ms = 0.0

        for sp in spans:
            svc = procs.get(sp.get("processID", ""), "unknown")
            op = sp.get("operationName", "unknown")
            dur_ms = round(float(sp.get("duration", 0)) / 1000.0, 2)
            max_dur_ms = max(max_dur_ms, dur_ms)
            is_err, err_msg = _span_error_details(sp)
            label = f"{svc}:{op}" + (" [ERROR]" if is_err else "")
            if not path_parts or path_parts[-1] != label:
                path_parts.append(label)
            if is_err:
                err_entry: dict[str, Any] = {
                    "service": svc,
                    "operation": op,
                    "duration_ms": dur_ms,
                }
                if err_msg:
                    err_entry["detail"] = err_msg
                error_spans.append(err_entry)

        call_path = " -> ".join(path_parts[:8])
        known_noise = _is_known_noise_trace(error_spans)
        if detail_level == "detailed":
            raw_entry: dict[str, Any] = {
                "trace_id": trace.get("traceID"),
                "max_duration_ms": max_dur_ms,
                "call_path": call_path,
                "error_spans": error_spans,
            }
            if known_noise:
                raw_entry["known_noise"] = True
            raw_summaries.append(raw_entry)
        else:
            bucket = grouped.setdefault(
                call_path,
                {
                    "call_path": call_path,
                    "count": 0,
                    "max_duration_ms": 0.0,
                    "error_spans": error_spans,
                    "known_noise": known_noise,
                },
            )
            bucket["count"] += 1
            bucket["max_duration_ms"] = max(bucket["max_duration_ms"], max_dur_ms)

    if detail_level == "detailed":
        raw_summaries.sort(
            key=lambda x: (
                bool(x.get("known_noise", False)),
                -len(x["error_spans"]),
                -x["max_duration_ms"],
            )
        )
        return {"traces": raw_summaries[:5]}

    patterns = sorted(
        grouped.values(),
        key=lambda x: (
            bool(x.get("known_noise", False)),
            -len(x["error_spans"]),
            -x["count"],
            -x["max_duration_ms"],
        ),
    )
    compact_patterns = []
    for p in patterns[:5]:
        compact_entry: dict[str, Any] = {
            "call_path": p["call_path"],
            "count": p["count"],
            "max_duration_ms": p["max_duration_ms"],
            "leaf_error_spans": p["error_spans"][-2:],
        }
        if p.get("known_noise"):
            compact_entry["known_noise"] = True
        compact_patterns.append(compact_entry)
    return {"trace_patterns": compact_patterns}


def _detect_log_level(line: str) -> str:
    upper = line.upper()
    if "FATAL" in upper or "CRITICAL" in upper:
        return "FATAL"
    if "ERROR" in upper or "EXCEPTION" in upper:
        return "ERROR"
    if "WARN" in upper:
        return "WARN"
    return "INFO"


def _log_template(line: str) -> str:
    no_ts = _TS_PREFIX_RE.sub("", line.strip())
    no_uuid = _UUID_RE.sub("<UUID>", no_ts)
    no_hex = _HEX_RE.sub("<HEX>", no_uuid)
    return _NUM_RE.sub("<N>", no_hex)


def _is_stack_frame_line(line: str) -> bool:
    """Detect noisy JS/Next.js stack-trace continuation frames that crowd out real errors."""
    stripped = line.strip()
    return stripped.startswith("at ") and (
        ".next/server/chunks/" in stripped or "turbopack" in stripped or "(" in stripped
    )


def _summarize_logs(
    entries: list[dict[str, Any]],
    detail_level: Literal["concise", "detailed"],
) -> dict[str, Any]:
    if detail_level == "detailed":
        return {"logs": entries[:50]}

    filtered = [
        e
        for e in entries
        if not _is_stack_frame_line(str(e.get("message") or e.get("line") or ""))
    ]
    source_entries = filtered if filtered else entries
    dropped_frames = len(entries) - len(source_entries)

    severity_rank = {"FATAL": 0, "ERROR": 1, "WARN": 2, "INFO": 3}
    clusters: dict[tuple[str, str, str], dict[str, Any]] = {}

    for entry in source_entries:
        svc = str(entry.get("service", "unknown"))
        line = str(entry.get("message") or entry.get("line") or "")
        ts = entry.get("timestamp")
        level = _detect_log_level(line)
        tmpl = _log_template(line)
        key = (svc, level, tmpl)
        bucket = clusters.setdefault(
            key,
            {
                "service": svc,
                "level": level,
                "count": 0,
                "latest_timestamp": ts,
                "sample_line": line[:400],
            },
        )
        bucket["count"] += 1
        if ts:
            bucket["latest_timestamp"] = ts

    ordered = sorted(
        clusters.values(),
        key=lambda c: (severity_rank.get(c["level"], 9), -c["count"]),
    )
    payload: dict[str, Any] = {
        "log_clusters": ordered[:20],
        "total_lines_matched": len(entries),
    }
    if dropped_frames:
        payload["dropped_stack_frames"] = dropped_frames
    return payload


class EngineeredToolExecutor:
    """Agent-ergonomic tool executor with semantic summaries and actionable hints."""

    def __init__(
        self,
        backend: TelemetryBackend,
        max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    ) -> None:
        self._backend = backend
        self._max_output_chars = max_output_chars

    def _result(
        self,
        tool_name: str,
        payload: Any,
        elapsed_ms: float,
        *,
        is_error: bool = False,
        submitted_report: IncidentReport | None = None,
    ) -> ToolExecutionResult:
        raw = payload if isinstance(payload, str) else json.dumps(payload, default=str)
        raw_chars = len(raw)
        truncated = raw_chars > self._max_output_chars
        output = raw[: self._max_output_chars] if truncated else raw
        if truncated:
            output += f"\n...[truncated {raw_chars - self._max_output_chars} chars]"
        return ToolExecutionResult(
            tool_name=tool_name,
            output=output,
            raw_char_count=raw_chars,
            returned_char_count=len(output),
            truncated=truncated,
            tool_latency_ms=elapsed_ms,
            is_error=is_error,
            submitted_report=submitted_report,
        )

    def _validate_service(self, service: Any) -> str | None:
        if service is None:
            return None
        if service not in VALID_SERVICES:
            raise ValueError(
                f"Unknown service '{service}'. Valid services: {', '.join(VALID_SERVICES)}."
            )
        return str(service)

    def _empty_metrics_hint(self, metric_name: str, service: str | None) -> str:
        all_series = self._backend.query_metrics(metric_name, service=None, window_minutes=30)
        active_svcs = sorted({_extract_service_from_labels(s.get("metric", {})) for s in all_series})
        hint = f"No data for metric='{metric_name}'"
        if service:
            hint += f" on service='{service}'"
        hint += "."
        if active_svcs:
            hint += f" Services with data for this metric: {active_svcs}."
        if service and metric_name in _HTTP_ONLY_METRICS and service not in {"frontend", "frontend-proxy"}:
            hint += (
                f" Note: '{service}' is a gRPC service; use 'span_calls_rate_by_service', "
                "'span_latency_p95_ms_by_service', or get_traces(error_only=True)."
            )
        return hint

    def _empty_traces_hint(self, service: str | None, error_only: bool) -> str:
        all_err = self._backend.get_traces(service=None, error_only=True, limit=15)
        svcs: set[str] = set()
        for tr in all_err:
            procs = {pid: p.get("serviceName", "") for pid, p in tr.get("processes", {}).items()}
            for sp in tr.get("spans", []):
                is_err, _ = _span_error_details(sp)
                if is_err:
                    sname = procs.get(sp.get("processID", ""), "")
                    if sname:
                        svcs.add(sname)
        if svcs:
            return (
                f"No traces matched (service={service!r}, error_only={error_only}). "
                f"Services with error spans: {sorted(svcs)}."
            )
        if error_only:
            return "No error traces found across any service. Try error_only=False or check metrics/logs."
        return "No traces found in the snapshot."

    def _empty_logs_hint(self, service: str | None, query: str | None, window_minutes: int) -> str:
        all_logs = self._backend.search_logs(service=None, query=None, window_minutes=window_minutes, limit=200)
        err_svcs = sorted(
            {
                str(e.get("service", ""))
                for e in all_logs
                if _detect_log_level(str(e.get("message") or e.get("line") or ""))
                in {"FATAL", "ERROR", "WARN"}
            }
            - {""}
        )
        msg = f"No log lines matched (service={service!r}, query={query!r}, window={window_minutes}m)."
        if err_svcs:
            msg += f" Services with ERROR/WARN logs: {err_svcs}."
        else:
            msg += " No ERROR/WARN logs found across any service in this window."
        return msg

    def _empty_deploys_hint(self, service: str | None, window_minutes: int) -> str:
        if service:
            all_deps = self._backend.get_deploys(service=None, window_minutes=window_minutes)
            if all_deps:
                svcs = sorted({str(d.get("service_name", "")) for d in all_deps} - {""})
                return (
                    f"No deploys for service='{service}' in last {window_minutes}m. "
                    f"{len(all_deps)} deploy(s) exist for {svcs}—call get_deploys() without a service filter."
                )
        return f"No deployments found in the last {window_minutes}m."

    def execute(self, tool_name: str, arguments: dict[str, Any]) -> ToolExecutionResult:
        """Execute an engineered tool call with semantic aggregation and recovery hints."""
        t0 = time.perf_counter()

        if tool_name == "submit_report":
            try:
                report = IncidentReport.model_validate(arguments)
            except ValidationError as exc:
                return self._result(
                    tool_name,
                    f"Validation error in submit_report:\n{exc}",
                    (time.perf_counter() - t0) * 1000.0,
                    is_error=True,
                )
            return self._result(
                tool_name,
                "Report accepted.",
                (time.perf_counter() - t0) * 1000.0,
                submitted_report=report,
            )

        if tool_name not in VALID_ENGINEERED_TOOL_NAMES:
            return self._result(
                tool_name,
                f"Error: Unknown tool '{tool_name}'. Valid tools: {', '.join(VALID_ENGINEERED_TOOL_NAMES)}.",
                (time.perf_counter() - t0) * 1000.0,
                is_error=True,
            )

        try:
            service = self._validate_service(arguments.get("service"))
            detail_level: Literal["concise", "detailed"] = (
                "detailed" if arguments.get("detail_level") == "detailed" else "concise"
            )

            if tool_name == "query_metrics":
                metric_name = arguments["metric_name"]
                avail = self._backend.list_metrics()
                if avail and metric_name not in avail:
                    return self._result(
                        tool_name,
                        f"Unknown metric '{metric_name}'. Available metrics: {', '.join(sorted(avail))}.",
                        (time.perf_counter() - t0) * 1000.0,
                        is_error=True,
                    )
                window = int(arguments.get("window_minutes", 30))
                raw_series = self._backend.query_metrics(
                    metric_name=metric_name, service=service, window_minutes=window
                )
                if not raw_series:
                    return self._result(
                        tool_name,
                        {"message": self._empty_metrics_hint(metric_name, service)},
                        (time.perf_counter() - t0) * 1000.0,
                    )
                summary = _summarize_metrics(raw_series, detail_level)
                if not summary["series"] and summary["omitted_zero_series"] > 0:
                    summary["note"] = (
                        f"All {summary['omitted_zero_series']} matching series were flat 0.0. "
                        "Use detail_level='detailed' to inspect or check another metric/service."
                    )
                return self._result(tool_name, summary, (time.perf_counter() - t0) * 1000.0)

            if tool_name == "get_traces":
                error_only = bool(arguments.get("error_only", True))
                limit = int(arguments.get("limit", 15))
                traces = self._backend.get_traces(
                    service=service, error_only=error_only, limit=limit
                )
                if not traces:
                    return self._result(
                        tool_name,
                        {"message": self._empty_traces_hint(service, error_only)},
                        (time.perf_counter() - t0) * 1000.0,
                    )
                return self._result(
                    tool_name,
                    _summarize_traces(traces, detail_level),
                    (time.perf_counter() - t0) * 1000.0,
                )

            if tool_name == "query_logs":
                query = arguments.get("query")
                window = int(arguments.get("window_minutes", 30))
                limit = int(arguments.get("limit", 50))
                logs = self._backend.search_logs(
                    service=service, query=query, window_minutes=window, limit=limit
                )
                if not logs:
                    return self._result(
                        tool_name,
                        {"message": self._empty_logs_hint(service, query, window)},
                        (time.perf_counter() - t0) * 1000.0,
                    )
                return self._result(
                    tool_name,
                    _summarize_logs(logs, detail_level),
                    (time.perf_counter() - t0) * 1000.0,
                )

            # get_deploys
            window = int(arguments.get("window_minutes", 60))
            deploys = self._backend.get_deploys(service=service, window_minutes=window)
            if not deploys:
                return self._result(
                    tool_name,
                    {"message": self._empty_deploys_hint(service, window)},
                    (time.perf_counter() - t0) * 1000.0,
                )
            formatted = [
                {**d, "has_config_change": bool(d.get("config_diff"))}
                for d in deploys
            ]
            return self._result(
                tool_name,
                {"deploys": formatted},
                (time.perf_counter() - t0) * 1000.0,
            )

        except (KeyError, TypeError, ValueError) as exc:
            return self._result(
                tool_name,
                f"Tool '{tool_name}' error: {exc}",
                (time.perf_counter() - t0) * 1000.0,
                is_error=True,
            )
