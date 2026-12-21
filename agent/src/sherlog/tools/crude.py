from __future__ import annotations

import json
import time
from typing import Any

from pydantic import ValidationError

from sherlog.models import IncidentReport, ToolExecutionResult
from sherlog.tools.backend import TelemetryBackend

DEFAULT_MAX_OUTPUT_CHARS = 12_000
VALID_TOOL_NAMES = ("query_metrics", "query_logs", "get_deploys", "submit_report")


def get_tool_schemas(available_metrics: list[str] | None = None) -> list[dict[str, Any]]:
    """Return minimal OpenAI-format tool schemas for the Phase 2 baseline."""
    metric_prop: dict[str, Any] = {
        "type": "string",
        "description": "Name of the metric to query.",
    }
    if available_metrics:
        metric_prop["enum"] = sorted(available_metrics)

    return [
        {
            "type": "function",
            "function": {
                "name": "query_metrics",
                "description": "Query raw metric time series from the telemetry backend.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "metric_name": metric_prop,
                        "service": {
                            "type": "string",
                            "description": "Optional service name filter.",
                        },
                        "window_minutes": {
                            "type": "integer",
                            "description": "Lookback window in minutes (default 30).",
                            "default": 30,
                        },
                    },
                    "required": ["metric_name"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "query_logs",
                "description": "Search raw container log entries from the telemetry backend.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "service": {
                            "type": "string",
                            "description": "Optional service name filter.",
                        },
                        "query": {
                            "type": "string",
                            "description": "Optional case-insensitive substring filter.",
                        },
                        "window_minutes": {
                            "type": "integer",
                            "description": "Lookback window in minutes (default 30).",
                            "default": 30,
                        },
                        "limit": {
                            "type": "integer",
                            "description": "Maximum number of log lines to return (default 100).",
                            "default": 100,
                        },
                    },
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_deploys",
                "description": "Fetch deployment and config-change history.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "service": {
                            "type": "string",
                            "description": "Optional service name filter.",
                        },
                        "window_minutes": {
                            "type": "integer",
                            "description": "Lookback window in minutes (default 60).",
                            "default": 60,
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


class CrudeToolExecutor:
    """Dispatches baseline tool calls to a TelemetryBackend with truncation tracking."""

    def __init__(
        self,
        backend: TelemetryBackend,
        max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS,
    ) -> None:
        self._backend = backend
        self._max_output_chars = max_output_chars

    def _format_payload(
        self,
        tool_name: str,
        payload: Any,
        elapsed_ms: float,
    ) -> ToolExecutionResult:
        raw = json.dumps(payload, default=str)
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
        )

    def execute(self, tool_name: str, arguments: dict[str, Any]) -> ToolExecutionResult:
        """Execute a tool by name and return a bounded ToolExecutionResult."""
        t0 = time.perf_counter()

        if tool_name == "submit_report":
            try:
                report = IncidentReport.model_validate(arguments)
            except ValidationError as exc:
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                msg = f"Validation error in submit_report:\n{exc}"
                return ToolExecutionResult(
                    tool_name=tool_name,
                    output=msg,
                    raw_char_count=len(msg),
                    returned_char_count=len(msg),
                    truncated=False,
                    tool_latency_ms=elapsed_ms,
                    is_error=True,
                )
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            msg = "Report accepted."
            return ToolExecutionResult(
                tool_name=tool_name,
                output=msg,
                raw_char_count=len(msg),
                returned_char_count=len(msg),
                truncated=False,
                tool_latency_ms=elapsed_ms,
                submitted_report=report,
            )

        if tool_name not in VALID_TOOL_NAMES:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            msg = (
                f"Error: Unknown tool '{tool_name}'. "
                f"Valid tools are: {', '.join(VALID_TOOL_NAMES)}."
            )
            return ToolExecutionResult(
                tool_name=tool_name,
                output=msg,
                raw_char_count=len(msg),
                returned_char_count=len(msg),
                truncated=False,
                tool_latency_ms=elapsed_ms,
                is_error=True,
            )

        try:
            if tool_name == "query_metrics":
                data = self._backend.query_metrics(
                    metric_name=arguments["metric_name"],
                    service=arguments.get("service"),
                    window_minutes=int(arguments.get("window_minutes", 30)),
                )
            elif tool_name == "query_logs":
                data = self._backend.search_logs(
                    service=arguments.get("service"),
                    query=arguments.get("query"),
                    window_minutes=int(arguments.get("window_minutes", 30)),
                    limit=int(arguments.get("limit", 100)),
                )
            else:  # get_deploys
                data = self._backend.get_deploys(
                    service=arguments.get("service"),
                    window_minutes=int(arguments.get("window_minutes", 60)),
                )
        except (KeyError, TypeError, ValueError) as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            msg = f"Tool '{tool_name}' failed: {exc}"
            return ToolExecutionResult(
                tool_name=tool_name,
                output=msg,
                raw_char_count=len(msg),
                returned_char_count=len(msg),
                truncated=False,
                tool_latency_ms=elapsed_ms,
                is_error=True,
            )

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return self._format_payload(tool_name, data, elapsed_ms)
