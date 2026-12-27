from __future__ import annotations

from typing import Any

from sherlog.llm.models import LLMResponse, ModelConfig, ProviderEndpoint, TokenUsage, ToolCall
from sherlog.loop import run_react_loop
from sherlog.tools.backend import TelemetryBackend
from sherlog.tools.crude import VALID_TOOL_NAMES


class FakeTelemetryBackend:
    """In-memory TelemetryBackend stub so agent tests never depend on environment/."""

    def __init__(self, logs: list[dict[str, Any]] | None = None) -> None:
        self._logs = logs or [
            {
                "timestamp": "2026-10-28T10:50:00+00:00",
                "service": "productcatalogservice",
                "line": "ERROR productCatalogFailure flag active",
            }
        ]
        self.log_calls = 0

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
        return [{"metric": {"job": service or "frontend"}, "values": [[1, "1.5"]]}]

    def search_logs(
        self,
        service: str | None = None,
        query: str | None = None,
        window_minutes: int = 30,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        self.log_calls += 1
        return self._logs[:limit]

    def get_traces(
        self,
        service: str | None = None,
        error_only: bool = False,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        return []

    def get_deploys(
        self,
        service: str | None = None,
        window_minutes: int = 60,
    ) -> list[dict[str, Any]]:
        return [
            {
                "deploy_id": "dep_1234",
                "service_name": "productcatalogservice",
                "version": "v1.4.0",
                "change_summary": "Toggle productCatalogFailure",
            }
        ]


def _model_config() -> ModelConfig:
    return ModelConfig(
        providers=[
            ProviderEndpoint(
                name="mock",
                base_url="http://localhost",
                api_key_env="MOCK_KEY",
                model="mock-model",
            )
        ]
    )


def _valid_report_args() -> dict[str, Any]:
    return {
        "root_cause_service": "productcatalogservice",
        "fault_category": "config_change",
        "summary": "productCatalogFailure feature flag caused gRPC errors.",
        "evidence": ["ERROR productCatalogFailure flag active", "dep_1234"],
        "ruled_out_hypotheses": ["frontend"],
        "remediation_action": "rollback",
        "remediation_target": "productcatalogservice",
        "remediation_details": "Disable productCatalogFailure in flagd.",
        "escalate": False,
        "confidence": 0.95,
    }


def _resp(
    *,
    text: str | None = None,
    tool_calls: list[ToolCall] | None = None,
    tokens: int = 100,
    latency_ms: float = 10.0,
) -> LLMResponse:
    return LLMResponse(
        text=text,
        tool_calls=tool_calls or [],
        usage=TokenUsage(prompt_tokens=tokens - 20, completion_tokens=20, total_tokens=tokens),
        latency_ms=latency_ms,
        provider="mock",
        model="mock-model",
    )


def test_fake_backend_satisfies_protocol() -> None:
    assert isinstance(FakeTelemetryBackend(), TelemetryBackend)


def test_happy_path_submits_report() -> None:
    backend = FakeTelemetryBackend()
    turns = iter(
        [
            _resp(
                text="Checking logs first.",
                tool_calls=[
                    ToolCall(id="1", name="query_logs", arguments={"service": "productcatalogservice"})
                ],
                tokens=120,
                latency_ms=15.0,
            ),
            _resp(
                text="Submitting root cause.",
                tool_calls=[ToolCall(id="2", name="submit_report", arguments=_valid_report_args())],
                tokens=180,
                latency_ms=20.0,
            ),
        ]
    )

    res = run_react_loop(backend, _model_config(), chat_fn=lambda m, t, c: next(turns))

    assert res.termination_reason == "submitted"
    assert res.total_steps == 2
    assert res.total_tokens == 300
    assert res.total_llm_latency_ms == 35.0
    assert res.report is not None
    assert res.report.root_cause_service == "productcatalogservice"


def test_submit_report_validation_error_recovers() -> None:
    backend = FakeTelemetryBackend()
    turns = iter(
        [
            _resp(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="submit_report",
                        arguments={"fault_category": "config_change", "confidence": 2.0},
                    )
                ]
            ),
            _resp(
                tool_calls=[ToolCall(id="2", name="submit_report", arguments=_valid_report_args())]
            ),
        ]
    )

    res = run_react_loop(backend, _model_config(), chat_fn=lambda m, t, c: next(turns))

    assert res.termination_reason == "submitted"
    assert res.total_steps == 2
    assert res.steps[0].tool_results[0].is_error is True
    assert "Validation error" in res.steps[0].tool_results[0].output


def test_malformed_json_and_provider_malformed_recover() -> None:
    backend = FakeTelemetryBackend()
    turns = iter(
        [
            _resp(
                tool_calls=[
                    ToolCall(
                        id="malformed_0",
                        name="__malformed__",
                        parse_error="tool_use_failed",
                    )
                ]
            ),
            _resp(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="query_logs",
                        raw_arguments='{"service": ',
                        parse_error="Expecting value",
                    )
                ]
            ),
            _resp(
                tool_calls=[ToolCall(id="2", name="submit_report", arguments=_valid_report_args())]
            ),
        ]
    )

    res = run_react_loop(backend, _model_config(), chat_fn=lambda m, t, c: next(turns))

    assert res.termination_reason == "submitted"
    assert res.total_steps == 3
    assert res.steps[1].tool_results[0].is_error is True
    assert "Malformed JSON" in res.steps[1].tool_results[0].output


def test_unknown_tool_returns_valid_tool_list() -> None:
    backend = FakeTelemetryBackend()
    turns = iter(
        [
            _resp(tool_calls=[ToolCall(id="1", name="get_traces", arguments={})]),
            _resp(
                tool_calls=[ToolCall(id="2", name="submit_report", arguments=_valid_report_args())]
            ),
        ]
    )

    res = run_react_loop(backend, _model_config(), chat_fn=lambda m, t, c: next(turns))

    assert res.termination_reason == "submitted"
    err = res.steps[0].tool_results[0]
    assert err.is_error is True
    for name in VALID_TOOL_NAMES:
        assert name in err.output


def test_duplicate_tool_call_is_blocked() -> None:
    backend = FakeTelemetryBackend()
    turns = iter(
        [
            _resp(
                tool_calls=[
                    ToolCall(id="1", name="query_logs", arguments={"service": "frontend", "limit": 10}),
                    ToolCall(id="2", name="query_logs", arguments={"limit": 10, "service": "frontend"}),
                ]
            ),
            _resp(
                tool_calls=[ToolCall(id="3", name="submit_report", arguments=_valid_report_args())]
            ),
        ]
    )

    res = run_react_loop(backend, _model_config(), chat_fn=lambda m, t, c: next(turns))

    assert res.termination_reason == "submitted"
    assert backend.log_calls == 1
    assert res.steps[0].tool_results[0].is_error is False
    assert res.steps[0].tool_results[1].is_error is True
    assert "Duplicate call" in res.steps[0].tool_results[1].output


def test_duplicate_tool_call_normalizes_defaults_and_none() -> None:
    backend = FakeTelemetryBackend()
    turns = iter(
        [
            _resp(
                tool_calls=[
                    ToolCall(id="1", name="query_logs", arguments={"service": "frontend"}),
                    ToolCall(
                        id="2",
                        name="query_logs",
                        arguments={
                            "service": "frontend",
                            "query": None,
                            "window_minutes": 30,
                            "limit": 100,
                        },
                    ),
                ]
            ),
            _resp(
                tool_calls=[ToolCall(id="3", name="submit_report", arguments=_valid_report_args())]
            ),
        ]
    )

    res = run_react_loop(backend, _model_config(), chat_fn=lambda m, t, c: next(turns))

    assert res.termination_reason == "submitted"
    assert backend.log_calls == 1
    assert res.steps[0].tool_results[1].is_error is True
    assert "Duplicate call" in res.steps[0].tool_results[1].output


def test_plain_text_stall_nudges_and_aborts() -> None:
    backend = FakeTelemetryBackend()
    turns = iter(
        [
            _resp(text="Hmm, let me think about this..."),
            _resp(text="Still thinking without calling any tool."),
        ]
    )

    res = run_react_loop(
        backend,
        _model_config(),
        max_no_tool_turns=2,
        chat_fn=lambda m, t, c: next(turns),
    )

    assert res.termination_reason == "stalled"
    assert res.total_steps == 2
    assert res.report is None


def test_max_steps_and_max_tokens_caps() -> None:
    backend = FakeTelemetryBackend()
    res_steps = run_react_loop(
        backend,
        _model_config(),
        max_steps=2,
        chat_fn=lambda m, t, c: _resp(
            tool_calls=[ToolCall(id="1", name="query_logs", arguments={"limit": len(m)})],
            tokens=50,
        ),
    )
    assert res_steps.termination_reason == "max_steps"
    assert res_steps.total_steps == 2

    res_tokens = run_react_loop(
        backend,
        _model_config(),
        max_steps=10,
        max_tokens=150,
        chat_fn=lambda m, t, c: _resp(
            tool_calls=[ToolCall(id="1", name="query_logs", arguments={"limit": len(m)})],
            tokens=80,
        ),
    )
    assert res_tokens.termination_reason == "max_tokens"
    assert res_tokens.total_steps == 2
    assert res_tokens.total_tokens == 160


def test_truncation_records_raw_and_returned_counts() -> None:
    huge_logs = [{"line": "E" * 200} for _ in range(10)]
    backend = FakeTelemetryBackend(logs=huge_logs)
    turns = iter(
        [
            _resp(tool_calls=[ToolCall(id="1", name="query_logs", arguments={})]),
            _resp(
                tool_calls=[ToolCall(id="2", name="submit_report", arguments=_valid_report_args())]
            ),
        ]
    )

    res = run_react_loop(
        backend,
        _model_config(),
        max_output_chars=100,
        chat_fn=lambda m, t, c: next(turns),
    )

    assert res.termination_reason == "submitted"
    assert res.truncation_count == 1
    tr = res.steps[0].tool_results[0]
    assert tr.truncated is True
    assert tr.raw_char_count > 100
    assert tr.returned_char_count < tr.raw_char_count


def test_llm_error_terminates_cleanly() -> None:
    backend = FakeTelemetryBackend()

    def failing_chat(m: Any, t: Any, c: Any) -> LLMResponse:
        raise RuntimeError("All providers failed")

    res = run_react_loop(backend, _model_config(), chat_fn=failing_chat)

    assert res.termination_reason == "llm_error"
    assert res.error_message == "All providers failed"
    assert res.total_steps == 0


def test_verbose_streams_steps_to_stdout(capsys: Any) -> None:
    backend = FakeTelemetryBackend()
    turns = iter(
        [
            _resp(
                text="Checking logs.",
                tool_calls=[ToolCall(id="1", name="query_logs", arguments={"service": "frontend"})],
            ),
            _resp(
                text="Done.",
                tool_calls=[ToolCall(id="2", name="submit_report", arguments=_valid_report_args())],
            ),
        ]
    )

    res = run_react_loop(
        backend,
        _model_config(),
        verbose=True,
        chat_fn=lambda m, t, c: next(turns),
    )
    out = capsys.readouterr().out
    assert res.termination_reason == "submitted"
    assert "--- Step 1" in out
    assert "THOUGHT: Checking logs." in out
    assert "CALL: query_logs" in out
    assert "OUT (" in out
