from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class TelemetryBackend(Protocol):
    """Unified interface for live and snapshot-replayed telemetry."""

    def get_alerts(self) -> list[dict[str, Any]]:
        """Return firing/pending alerts for the incident."""
        ...

    def list_metrics(self) -> list[str]:
        """Return available metric query names."""
        ...

    def query_metrics(
        self,
        metric_name: str,
        service: str | None = None,
        window_minutes: int = 30,
    ) -> list[dict[str, Any]]:
        """Return Prometheus matrix series filtered by optional service and relative window."""
        ...

    def search_logs(
        self,
        service: str | None = None,
        query: str | None = None,
        window_minutes: int = 30,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """Return timestamped log entries filtered by service, substring query, and relative window."""
        ...

    def get_traces(
        self,
        service: str | None = None,
        error_only: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """Return Jaeger traces filtered by service and optional error tag."""
        ...

    def get_deploys(
        self,
        service: str | None = None,
        window_minutes: int = 60,
    ) -> list[dict[str, Any]]:
        """Return deploy events within the relative window, newest first."""
        ...