from __future__ import annotations

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

# Chaos-injection infrastructure container; excluded from default log searches to prevent leakage.
_EXCLUDED_LOG_SERVICES = frozenset({"flagd"})

# Matches ISO-8601 / RFC3339 timestamps with optional sub-second precision (including 9-digit nanos).
_RFC3339_RE = re.compile(
    r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?$"
)


def _parse_iso_utc(raw: str) -> datetime | None:
    """Parse an ISO-8601 / Docker RFC3339Nano timestamp into a timezone-aware UTC datetime."""
    match = _RFC3339_RE.match(raw.strip())
    if not match:
        return None

    base, frac, tz = match.groups()
    if frac:
        # Python's datetime supports up to microseconds (6 digits).
        frac_us = frac[:6].ljust(6, "0")
        normalized = f"{base}.{frac_us}"
    else:
        normalized = base

    if tz == "Z" or tz is None:
        normalized += "+00:00"
    else:
        normalized += tz

    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    return dt.astimezone(UTC)


def _series_matches_service(labels: dict[str, Any], service: str) -> bool:
    """Match Prometheus labels across both spanmetrics (service_name) and runtime metrics (job)."""
    if labels.get("service_name") == service:
        return True
    job = str(labels.get("job", ""))
    return job == service or job.endswith(f"/{service}")


def _trace_has_error(trace: dict[str, Any]) -> bool:
    """Return True if any span in the Jaeger trace carries an error=true tag."""
    for span in trace.get("spans", []):
        for tag in span.get("tags", []):
            if tag.get("key") == "error" and str(tag.get("value", "")).lower() == "true":
                return True
    return False


class SnapshotTelemetryBackend:
    """Deterministic, leak-free TelemetryBackend backed by a frozen Schema v1 snapshot JSON."""

    def __init__(self, snapshot_path: Path | str) -> None:
        path = Path(snapshot_path)
        raw = json.loads(path.read_text(encoding="utf-8"))

        ref_time = _parse_iso_utc(raw["timestamp"])
        if ref_time is None:
            raise ValueError(f"Unparseable snapshot timestamp: {raw['timestamp']!r}")

        self._ref_time: datetime = ref_time
        # Retain only telemetry; discard scenario_id and any top-level metadata immediately.
        self._telemetry: dict[str, Any] = copy.deepcopy(raw.get("telemetry", {}))

    def _cutoff(self, window_minutes: int) -> datetime:
        return self._ref_time - timedelta(minutes=max(0, window_minutes))

    def get_alerts(self) -> list[dict[str, Any]]:
        return copy.deepcopy(self._telemetry.get("alerts", []))

    def list_metrics(self) -> list[str]:
        return sorted(self._telemetry.get("metrics_range", {}).keys())

    def query_metrics(
        self,
        metric_name: str,
        service: str | None = None,
        window_minutes: int = 30,
    ) -> list[dict[str, Any]]:
        metrics_range: dict[str, list[dict[str, Any]]] = self._telemetry.get("metrics_range", {})
        if metric_name not in metrics_range:
            available = ", ".join(sorted(metrics_range.keys()))
            raise ValueError(f"Unknown metric {metric_name!r}. Available metrics: {available}")

        cutoff_ts = self._cutoff(window_minutes).timestamp()
        results: list[dict[str, Any]] = []

        for series in metrics_range[metric_name]:
            labels = series.get("metric", {})
            if service is not None and not _series_matches_service(labels, service):
                continue

            filtered_values = [
                [ts, val] for ts, val in series.get("values", []) if float(ts) >= cutoff_ts
            ]
            if not filtered_values:
                continue

            results.append(
                {
                    "metric": copy.deepcopy(labels),
                    "values": filtered_values,
                }
            )

        return results

    def search_logs(
        self,
        service: str | None = None,
        query: str | None = None,
        window_minutes: int = 30,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        logs_by_service: dict[str, list[str]] = self._telemetry.get("logs", {})
        cutoff = self._cutoff(window_minutes)
        needle = query.lower() if query else None

        if service is not None:
            services = [service] if service in logs_by_service else []
        else:
            services = sorted(
                svc for svc in logs_by_service if svc not in _EXCLUDED_LOG_SERVICES
            )

        matches: list[tuple[datetime, str, str, str]] = []

        for svc in services:
            last_ts: datetime | None = None
            for raw_line in logs_by_service.get(svc, []):
                parts = raw_line.split(" ", 1)
                parsed_ts = _parse_iso_utc(parts[0])
                if parsed_ts is not None:
                    ts = parsed_ts
                    ts_str = parts[0]
                    message = parts[1] if len(parts) > 1 else ""
                    last_ts = parsed_ts
                else:
                    # Handle continuation lines (e.g., stack traces) by inheriting previous line ts.
                    ts = last_ts or self._ref_time
                    ts_str = ts.isoformat()
                    message = raw_line

                if ts < cutoff:
                    continue
                if needle is not None and needle not in message.lower():
                    continue

                matches.append((ts, svc, ts_str, message))

        matches.sort(key=lambda item: (item[0], item[1], item[3]))
        capped = matches[-limit:] if limit > 0 else []

        return [
            {"service": svc, "timestamp": ts_str, "message": msg}
            for _, svc, ts_str, msg in capped
        ]

    def get_traces(
        self,
        service: str | None = None,
        error_only: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        traces_by_service: dict[str, list[dict[str, Any]]] = self._telemetry.get("traces", {})

        if service is not None:
            services = [service] if service in traces_by_service else []
        else:
            services = sorted(traces_by_service.keys())

        results: list[dict[str, Any]] = []
        for svc in services:
            for trace in traces_by_service.get(svc, []):
                if error_only and not _trace_has_error(trace):
                    continue
                results.append(copy.deepcopy(trace))
                if len(results) >= limit:
                    return results

        return results

    def get_deploys(
        self,
        service: str | None = None,
        window_minutes: int = 60,
    ) -> list[dict[str, Any]]:
        cutoff = self._cutoff(window_minutes)
        matched: list[tuple[datetime, str, dict[str, Any]]] = []

        for event in self._telemetry.get("deploy_history", []):
            if service is not None and event.get("service_name") != service:
                continue

            ts = _parse_iso_utc(str(event.get("timestamp", "")))
            if ts is None or ts < cutoff:
                continue

            matched.append((ts, str(event.get("deploy_id", "")), copy.deepcopy(event)))

        # Sort newest first, tie-breaking deterministically on deploy_id.
        matched.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [event for _, _, event in matched]