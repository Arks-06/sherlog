from __future__ import annotations

from typing import Any

from sherlog.context.compaction import (
    _build_tool_digest,
    clear_stale_tool_results,
    compact_messages,
    prepare_context_messages,
)
from sherlog.llm.models import LLMResponse, ModelConfig, ProviderEndpoint, TokenUsage, ToolCall
from sherlog.loop import run_react_loop


def _sample_messages() -> list[dict[str, Any]]:
    msgs: list[dict[str, Any]] = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "ALERT"},
    ]
    for i in range(1, 6):
        msgs.append(
            {
                "role": "assistant",
                "content": f"Step {i}",
                "tool_calls": [
                    {
                        "id": f"tc_{i}",
                        "type": "function",
                        "function": {"name": "query_logs", "arguments": f'{{"step": {i}}}'},
                    }
                ],
            }
        )
        msgs.append(
            {
                "role": "tool",
                "tool_call_id": f"tc_{i}",
                "content": f"DATA_{i}_" + ("X" * 300),
            }
        )
    return msgs


def test_clear_stale_tool_results_keeps_recent_and_does_not_mutate() -> None:
    msgs = _sample_messages()
    orig_first_tool = msgs[3]["content"]

    cleared = clear_stale_tool_results(msgs, keep_recent_tools=2, min_clear_chars=200)

    assert msgs[3]["content"] == orig_first_tool
    assert cleared[0]["content"] == "SYS"
    assert cleared[1]["content"] == "ALERT"
    assert cleared[3]["content"].startswith("[Cleared earlier query_logs(")
    assert cleared[7]["content"].startswith("[Cleared earlier query_logs(")
    assert cleared[9]["content"].startswith("DATA_4_")
    assert cleared[11]["content"].startswith("DATA_5_")


def test_compact_messages_preserves_head_and_recent_turns() -> None:
    msgs = _sample_messages()
    compacted = compact_messages(msgs, keep_recent_turns=2)

    assert compacted[0]["content"] == "SYS"
    assert compacted[1]["content"] == "ALERT"
    assert "Compacted Earlier Investigation Summary" in compacted[2]["content"]
    assert "Turn 1: query_logs" in compacted[2]["content"]
    assert compacted[-1]["content"].startswith("DATA_5_")
    assert len(compacted) == 7  # head(2) + recap(1) + 2 turns * 2 msgs(4)


def test_prepare_context_messages_respects_threshold() -> None:
    msgs = _sample_messages()
    below = prepare_context_messages(
        msgs, context_mode="compact", last_prompt_tokens=1000, compact_prompt_tokens=3800
    )
    above = prepare_context_messages(
        msgs, context_mode="compact", last_prompt_tokens=4000, compact_prompt_tokens=3800
    )
    assert len(below) == len(msgs)
    assert len(above) < len(msgs)


def test_build_tool_digest_preserves_key_facts() -> None:
    deploys_raw = '{"deploys": [{"deploy_id": "dep_1", "service_name": "recommendationservice", "has_config_change": true}]}'
    assert "dep_1 recommendationservice*" in _build_tool_digest("get_deploys", deploys_raw)

    logs_raw = '{"total_lines_matched": 12, "log_clusters": [{"level": "ERROR", "service": "frontend", "count": 5, "sample_line": "boom"}]}'
    assert "[ERROR] frontend x5: boom" in _build_tool_digest("query_logs", logs_raw)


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
        return [{"service": "frontend", "message": "E" * 300}]

    def get_traces(self, service: str | None = None, error_only: bool = False, limit: int = 20):
        return []

    def get_deploys(self, service: str | None = None, window_minutes: int = 60):
        return []


def test_react_loop_with_context_compact_keeps_full_step_results() -> None:
    seen_views: list[list[dict[str, Any]]] = []
    turns = iter(
        [
            LLMResponse(
                tool_calls=[ToolCall(id="1", name="query_logs", arguments={"limit": 1})],
                usage=TokenUsage(prompt_tokens=4000, completion_tokens=20, total_tokens=4020),
                latency_ms=5.0,
                provider="mock",
                model="mock",
            ),
            LLMResponse(
                tool_calls=[ToolCall(id="2", name="query_logs", arguments={"limit": 2})],
                usage=TokenUsage(prompt_tokens=4000, completion_tokens=20, total_tokens=4020),
                latency_ms=5.0,
                provider="mock",
                model="mock",
            ),
            LLMResponse(
                tool_calls=[ToolCall(id="3", name="query_logs", arguments={"limit": 3})],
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
                            "root_cause_service": None,
                            "fault_category": "no_determinable_cause",
                            "summary": "Ambiguous.",
                            "evidence": ["checked logs"],
                            "ruled_out_hypotheses": [],
                            "remediation_action": "escalate",
                            "remediation_target": "on-call",
                            "remediation_details": "Escalate.",
                            "escalate": True,
                            "confidence": 0.4,
                        },
                    )
                ],
                usage=TokenUsage(prompt_tokens=2500, completion_tokens=30, total_tokens=2530),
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
        keep_recent_tools=1,
        compact_prompt_tokens=3800,
        chat_fn=fake_chat,
    )

    assert res.termination_reason == "submitted"
    assert "Compacted Earlier Investigation Summary" in seen_views[-1][2]["content"]
    assert "EEEEEEEE" in res.steps[0].tool_results[0].output
