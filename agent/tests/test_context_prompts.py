from __future__ import annotations

from typing import Any

from sherlog.context.prompts import build_system_prompt
from sherlog.llm.models import LLMResponse, ModelConfig, ProviderEndpoint, TokenUsage, ToolCall
from sherlog.loop import run_react_loop


class _DummyBackend:
    def get_alerts(self) -> list[dict[str, Any]]:
        return [{"labels": {"alertname": "HighHttp500ErrorRate"}, "state": "firing"}]

    def list_metrics(self) -> list[str]:
        return ["http_error_500_rate_by_job", "cpython_memory_bytes_by_job"]

    def query_metrics(self, metric_name: str, service: str | None = None, window_minutes: int = 30):
        return []

    def search_logs(
        self,
        service: str | None = None,
        query: str | None = None,
        window_minutes: int = 30,
        limit: int = 100,
    ):
        return []

    def get_traces(self, service: str | None = None, error_only: bool = False, limit: int = 20):
        return []

    def get_deploys(self, service: str | None = None, window_minutes: int = 60):
        return []


def test_minimal_and_framed_prompts_are_distinct_and_static() -> None:
    metrics = ["http_error_500_rate_by_job", "cpython_memory_bytes_by_job"]
    tools = ["get_traces", "query_metrics", "query_logs", "get_deploys"]

    minimal = build_system_prompt(metrics, tools, prompt_mode="minimal")
    framed_a = build_system_prompt(metrics, tools, prompt_mode="framed")
    framed_b = build_system_prompt(metrics, tools, prompt_mode="framed")

    assert framed_a == framed_b
    assert minimal != framed_a
    assert "Cluster-Wide Triage" in framed_a
    assert "Epistemic Rules of Evidence" in framed_a
    assert "Fault Category Guide" in framed_a
    assert "Escalation Threshold" in framed_a
    assert "no_determinable_cause" in framed_a
    assert "Save Findings to Working Memory" not in framed_a

    with_memory = build_system_prompt(
        metrics, [*tools, "update_scratchpad", "search_runbooks", "get_service_graph"], prompt_mode="framed"
    )
    assert "1. **Use Memory First:**" in with_memory
    assert "Save Findings to Working Memory (`update_scratchpad`)" in with_memory


def test_react_loop_passes_framed_system_prompt() -> None:
    captured_messages: list[list[dict[str, Any]]] = []

    def fake_chat(messages: list[dict[str, Any]], tools: Any, cfg: Any) -> LLMResponse:
        captured_messages.append(messages)
        return LLMResponse(
            text="Escalating due to no backend errors.",
            tool_calls=[
                ToolCall(
                    id="1",
                    name="submit_report",
                    arguments={
                        "root_cause_service": None,
                        "fault_category": "no_determinable_cause",
                        "summary": "No backend errors found.",
                        "evidence": ["No error spans or error logs observed"],
                        "ruled_out_hypotheses": [],
                        "remediation_action": "escalate",
                        "remediation_target": "on-call-engineer",
                        "remediation_details": "Escalate to human operator.",
                        "escalate": True,
                        "confidence": 0.4,
                    },
                )
            ],
            usage=TokenUsage(prompt_tokens=100, completion_tokens=20, total_tokens=120),
            latency_ms=5.0,
            provider="mock",
            model="mock",
        )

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
    res = run_react_loop(
        _DummyBackend(),
        cfg,
        tool_mode="engineered",
        prompt_mode="framed",
        chat_fn=fake_chat,
    )
    assert res.termination_reason == "submitted"
    assert res.report is not None and res.report.escalate is True
    assert "Avoid the Edge-Proxy Trap" in captured_messages[0][0]["content"]
