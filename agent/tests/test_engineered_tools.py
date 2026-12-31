from __future__ import annotations

import json
from typing import Any

from sherlog.llm.models import LLMResponse, ModelConfig, ProviderEndpoint, TokenUsage, ToolCall
from sherlog.loop import run_react_loop
from sherlog.tools.engineered import (
    VALID_SERVICES,
    EngineeredToolExecutor,
    get_engineered_tool_schemas,
)


class _RichFakeBackend:
    def get_alerts(self) -> list[dict[str, Any]]:
        return [{"labels": {"alertname": "HighHttp500ErrorRate"}, "state": "firing"}]

    def list_metrics(self) -> list[str]:
        return ["http_error_500_rate_by_job", "span_calls_rate_by_service"]

    def query_metrics(
        self,
        metric_name: str,
        service: str | None = None,
        window_minutes: int = 30,
    ) -> list[dict[str, Any]]:
        if metric_name == "http_error_500_rate_by_job":
            if service and service != "frontend":
                return []
            return [
                {"metric": {"job": "opentelemetry-demo/frontend"}, "values": [[1, "0.1"], [2, "1.8"]]},
                {"metric": {"job": "opentelemetry-demo/frontend-proxy"}, "values": [[1, "0.0"], [2, "0.0"]]},
            ]
        return []

    def search_logs(
        self,
        service: str | None = None,
        query: str | None = None,
        window_minutes: int = 30,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        all_logs = [
            {
                "timestamp": "2026-10-28T10:50:01Z",
                "service": "frontend",
                "line": "2026-10-28T10:50:01Z INFO GET /products 200",
            },
            {
                "timestamp": "2026-10-28T10:50:02Z",
                "service": "productcatalogservice",
                "line": "2026-10-28T10:50:02Z ERROR failed request id=123",
            },
            {
                "timestamp": "2026-10-28T10:50:03Z",
                "service": "productcatalogservice",
                "line": "2026-10-28T10:50:03Z ERROR failed request id=456",
            },
        ]
        out = [
            e
            for e in all_logs
            if (service is None or e["service"] == service)
            and (query is None or query.lower() in e["line"].lower())
        ]
        return out[:limit]

    def get_traces(
        self,
        service: str | None = None,
        error_only: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        trace = {
            "traceID": "abc123",
            "processes": {
                "p1": {"serviceName": "frontend", "tags": [{"key": "os.type", "value": "linux"}]},
                "p2": {"serviceName": "productcatalogservice", "tags": []},
            },
            "spans": [
                {
                    "spanID": "s1",
                    "processID": "p1",
                    "operationName": "GET /api/products",
                    "startTime": 100,
                    "duration": 15000,
                    "tags": [{"key": "error", "value": "true"}],
                },
                {
                    "spanID": "s2",
                    "processID": "p2",
                    "operationName": "ListProducts",
                    "startTime": 110,
                    "duration": 12000,
                    "tags": [
                        {"key": "error", "value": "true"},
                        {"key": "otel.status_description", "value": "productCatalogFailure"},
                    ],
                },
            ],
        }
        if service and service not in {"frontend", "productcatalogservice"}:
            return []
        return [trace]

    def get_deploys(
        self,
        service: str | None = None,
        window_minutes: int = 60,
    ) -> list[dict[str, Any]]:
        deps = [
            {
                "deploy_id": "dep_9",
                "service_name": "productcatalogservice",
                "version": "v1.2.0",
                "change_summary": "Flip flag",
                "config_diff": {"productCatalogFailure": {"previous": "off", "new": "on"}},
            }
        ]
        if service:
            return [d for d in deps if d["service_name"] == service]
        return deps


def test_engineered_schemas_include_traces_and_service_enum() -> None:
    schemas = get_engineered_tool_schemas(["http_error_500_rate_by_job"])
    by_name = {s["function"]["name"]: s["function"] for s in schemas}
    assert set(by_name.keys()) == {
        "get_traces",
        "query_metrics",
        "query_logs",
        "get_deploys",
        "submit_report",
    }
    for tool in ("get_traces", "query_metrics", "query_logs", "get_deploys"):
        assert by_name[tool]["parameters"]["properties"]["service"]["enum"] == [
            *VALID_SERVICES,
            None,
        ]


def test_query_metrics_summarizes_and_gives_grpc_hint() -> None:
    ex = EngineeredToolExecutor(_RichFakeBackend())
    res = ex.execute("query_metrics", {"metric_name": "http_error_500_rate_by_job"})
    assert not res.is_error
    data = json.loads(res.output)
    assert data["omitted_zero_series"] == 1
    assert data["series"][0]["service"] == "frontend"
    assert data["series"][0]["trend"] == "spiking"

    empty_res = ex.execute(
        "query_metrics",
        {"metric_name": "http_error_500_rate_by_job", "service": "productcatalogservice"},
    )
    assert not empty_res.is_error
    assert "span_calls_rate_by_service" in empty_res.output
    assert "frontend" in empty_res.output


def test_get_traces_parses_call_chain_and_gives_hint() -> None:
    ex = EngineeredToolExecutor(_RichFakeBackend())
    res = ex.execute("get_traces", {"error_only": True})
    assert not res.is_error
    data = json.loads(res.output)
    pat = data["trace_patterns"][0]
    assert "frontend:GET /api/products [ERROR] -> productcatalogservice:ListProducts [ERROR]" in pat["call_path"]
    assert pat["leaf_error_spans"][-1]["detail"] == "otel.status_description=productCatalogFailure"

    empty_res = ex.execute("get_traces", {"service": "cartservice", "error_only": True})
    assert "productcatalogservice" in empty_res.output


def test_query_logs_clusters_templates_and_sorts_errors_first() -> None:
    ex = EngineeredToolExecutor(_RichFakeBackend())
    res = ex.execute("query_logs", {})
    assert not res.is_error
    data = json.loads(res.output)
    clusters = data["log_clusters"]
    assert clusters[0]["level"] == "ERROR"
    assert clusters[0]["count"] == 2
    assert clusters[0]["service"] == "productcatalogservice"

    empty_res = ex.execute("query_logs", {"service": "frontend", "query": "timeout"})
    assert "productcatalogservice" in empty_res.output


def test_get_deploys_hint_and_invalid_service_error() -> None:
    ex = EngineeredToolExecutor(_RichFakeBackend())
    empty_dep = ex.execute("get_deploys", {"service": "frontend"})
    assert "productcatalogservice" in empty_dep.output

    bad_svc = ex.execute("query_logs", {"service": "productcatalog"})
    assert bad_svc.is_error is True
    assert "productcatalogservice" in bad_svc.output


def test_react_loop_with_engineered_tool_mode() -> None:
    cfg = ModelConfig(
        providers=[
            ProviderEndpoint(
                name="mock",
                base_url="http://localhost",
                api_key_env="MOCK",
                model="mock",
            )
        ]
    )
    turns = iter(
        [
            LLMResponse(
                text="Tracing errors first.",
                tool_calls=[ToolCall(id="1", name="get_traces", arguments={"error_only": True})],
                usage=TokenUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
                latency_ms=10.0,
                provider="mock",
                model="mock",
            ),
            LLMResponse(
                text="Submitting.",
                tool_calls=[
                    ToolCall(
                        id="2",
                        name="submit_report",
                        arguments={
                            "root_cause_service": "productcatalogservice",
                            "fault_category": "config_change",
                            "summary": "productCatalogFailure active.",
                            "evidence": ["ListProducts error span"],
                            "ruled_out_hypotheses": ["frontend"],
                            "remediation_action": "rollback",
                            "remediation_target": "productcatalogservice",
                            "remediation_details": "Disable productCatalogFailure.",
                            "escalate": False,
                            "confidence": 0.95,
                        },
                    )
                ],
                usage=TokenUsage(prompt_tokens=150, completion_tokens=30, total_tokens=180),
                latency_ms=10.0,
                provider="mock",
                model="mock",
            ),
        ]
    )

    res = run_react_loop(
        _RichFakeBackend(),
        cfg,
        tool_mode="engineered",
        chat_fn=lambda m, t, c: next(turns),
    )
    assert res.termination_reason == "submitted"
    assert res.report is not None
    assert res.report.root_cause_service == "productcatalogservice"
