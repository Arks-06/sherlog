from __future__ import annotations

from typing import Any

from sherlog.llm.models import LLMResponse, ModelConfig, ProviderEndpoint, TokenUsage, ToolCall
from sherlog.loop import run_react_loop
from sherlog.memory.working import WorkingMemory, get_scratchpad_tool_schema


class _DummyBackend:
    def get_alerts(self) -> list[dict[str, Any]]:
        return [{"labels": {"alertname": "HighHttp500ErrorRate"}, "state": "firing"}]

    def list_metrics(self) -> list[str]:
        return ["http_error_500_rate_by_job"]

    def query_metrics(self, metric_name: str, service: str | None = None, window_minutes: int = 30):
        return []

    def search_logs(
        self,
        service: str | None = None,
        query: str | None = None,
        window_minutes: int = 30,
        limit: int = 100,
    ):
        return [{"service": "frontend", "message": "X" * 300}]

    def get_traces(self, service: str | None = None, error_only: bool = False, limit: int = 20):
        return []

    def get_deploys(self, service: str | None = None, window_minutes: int = 60):
        return []


def test_working_memory_update_dedup_and_render() -> None:
    wm = WorkingMemory()
    assert wm.is_empty()
    assert wm.to_compact_block() == ""

    wm.update(
        hypotheses=[{"service": "adservice", "claim": "high cpu", "status": "open"}],
        add_evidence=["jvm_cpu 0.91", "jvm_cpu 0.91"],
        rule_out_services=["frontend", "frontend"],
        next_checks=["query_logs(adservice)"],
    )
    wm.update(
        hypotheses=[
            {
                "service": "adservice",
                "claim": "high cpu",
                "status": "supported",
                "evidence": "jvm_cpu 0.91",
            }
        ]
    )

    assert len(wm.hypotheses) == 1
    assert wm.hypotheses[0].status == "supported"
    assert wm.confirmed_evidence == ["jvm_cpu 0.91"]
    assert wm.ruled_out_services == ["frontend"]

    block = wm.to_compact_block()
    assert "Pinned Working Memory" in block
    assert "[SUPPORTED] adservice: high cpu" in block
    assert "Ruled Out Services: frontend" in block

    wm.record_checked_call("get_traces", {"error_only": True}, outcome_hint="2415 chars")
    wm.record_checked_call("get_traces", {"error_only": True}, outcome_hint="2415 chars")
    assert len(wm.already_checked) == 1
    assert "Already Checked (Do NOT Repeat):" in wm.to_compact_block()


def test_scratchpad_tool_schema() -> None:
    schema = get_scratchpad_tool_schema()
    assert schema["function"]["name"] == "update_scratchpad"


def test_working_memory_survives_compaction_in_loop() -> None:
    seen_views: list[list[dict[str, Any]]] = []
    turns = iter(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="1",
                        name="update_scratchpad",
                        arguments={
                            "hypotheses": [
                                {
                                    "service": "paymentservice",
                                    "claim": "flag enabled",
                                    "status": "supported",
                                    "evidence": "dep_123 paymentServiceFailure=on",
                                }
                            ],
                            "add_evidence": ["dep_123 paymentServiceFailure=on"],
                            "rule_out_services": ["frontend"],
                        },
                    )
                ],
                usage=TokenUsage(prompt_tokens=4000, completion_tokens=30, total_tokens=4030),
                latency_ms=5.0,
                provider="mock",
                model="mock",
            ),
            LLMResponse(
                tool_calls=[ToolCall(id="2", name="query_logs", arguments={"limit": 1})],
                usage=TokenUsage(prompt_tokens=4000, completion_tokens=20, total_tokens=4020),
                latency_ms=5.0,
                provider="mock",
                model="mock",
            ),
            LLMResponse(
                tool_calls=[ToolCall(id="3", name="query_logs", arguments={"limit": 2})],
                usage=TokenUsage(prompt_tokens=4000, completion_tokens=20, total_tokens=4020),
                latency_ms=5.0,
                provider="mock",
                model="mock",
            ),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="4",
                        name="submit_report",
                        arguments={
                            "root_cause_service": "paymentservice",
                            "fault_category": "config_change",
                            "summary": "paymentServiceFailure enabled.",
                            "evidence": ["dep_123"],
                            "ruled_out_services": ["frontend"],
                            "remediation_action": "rollback",
                            "remediation_target": "paymentservice",
                            "remediation_details": "Disable paymentServiceFailure.",
                            "escalate": False,
                            "confidence": 0.9,
                        },
                    )
                ],
                usage=TokenUsage(prompt_tokens=3000, completion_tokens=30, total_tokens=3030),
                latency_ms=5.0,
                provider="mock",
                model="mock",
            ),
        ]
    )

    def fake_chat(msgs: list[dict[str, Any]], tools: Any, cfg: Any) -> LLMResponse:
        seen_views.append(msgs)
        return next(turns)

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
        context_mode="compact",
        enable_working_memory=True,
        keep_recent_tools=1,
        compact_prompt_tokens=3800,
        chat_fn=fake_chat,
    )

    assert res.termination_reason == "submitted"
    last_view = seen_views[-1]
    assert "Pinned Working Memory" in last_view[2]["content"]
    assert "dep_123 paymentServiceFailure=on" in last_view[2]["content"]
    assert "Already Checked (Do NOT Repeat):" in last_view[2]["content"]
    assert "Compacted Earlier Investigation Summary" in last_view[3]["content"]
