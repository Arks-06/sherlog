from __future__ import annotations

from typing import Any

from sherlog.llm.models import LLMResponse, ModelConfig, ProviderEndpoint, TokenUsage, ToolCall
from sherlog.loop import run_react_loop
from sherlog.memory.episodic import EpisodicIncident, get_episodic_tool_schema


class _FakeEpisodicRetriever:
    def __init__(self, items: list[dict[str, Any]]) -> None:
        self._items = items
        self.last_exclude: str | None = None
        self.last_min_score: float | None = None

    def search(
        self,
        query: str,
        *,
        top_k: int = 2,
        min_score: float = 0.55,
        exclude_scenario_id: str | None = None,
    ) -> list[dict[str, Any]]:
        self.last_exclude = exclude_scenario_id
        self.last_min_score = min_score
        filtered = [
            it
            for it in self._items
            if it["scenario_id"] != exclude_scenario_id and it["score"] >= min_score
        ]
        return filtered[:top_k]


class _MinimalBackend:
    def list_metrics(self) -> list[str]:
        return ["cpython_memory_bytes_by_job"]

    def get_alerts(self) -> list[dict[str, Any]]:
        return [{"labels": {"alertname": "HighHttp500ErrorRate"}}]

    def query_prometheus(self, metric_name: str, service: str | None = None, window_minutes: int = 60) -> list[dict[str, Any]]:
        return []

    def search_logs(self, service: str | None = None, query: str | None = None, window_minutes: int = 60, limit: int = 50) -> list[dict[str, Any]]:
        return []

    def get_traces(self, service: str | None = None, error_only: bool = True, limit: int = 10) -> list[dict[str, Any]]:
        return []

    def get_deploys(self, service: str | None = None, window_minutes: int = 120) -> list[dict[str, Any]]:
        return []


def test_episodic_incident_model_and_schema() -> None:
    inc = EpisodicIncident(
        scenario_id="scenario_010_dev",
        fault_type="Resource leak",
        root_cause_service="recommendationservice",
        fault_category="resource_leak",
        remediation_action="restart",
        symptom_summary="Memory leak with silent traces",
        discriminating_evidence="cpython_memory_bytes_by_job rising",
    )
    assert inc.scenario_id == "scenario_010_dev"
    schema = get_episodic_tool_schema()
    assert schema["function"]["name"] == "search_past_incidents"
    assert schema["function"]["parameters"]["required"] == ["query"]


def test_loop_auto_retrieves_episodic_with_exclude_and_min_score() -> None:
    retriever = _FakeEpisodicRetriever(
        [
            {
                "scenario_id": "scenario_001_dev",
                "score": 0.99,
                "fault_type": "Resource leak",
                "root_cause_service": "recommendationservice",
            },
            {
                "scenario_id": "scenario_010_dev",
                "score": 0.80,
                "fault_type": "Resource leak",
                "root_cause_service": "recommendationservice",
            },
            {
                "scenario_id": "scenario_099_dev",
                "score": 0.40,
                "fault_type": "Bad deploy",
                "root_cause_service": "paymentservice",
            },
        ]
    )
    cfg = ModelConfig(
        providers=[
            ProviderEndpoint(
                name="fake",
                base_url="http://localhost",
                api_key_env="DUMMY",
                model="fake-model",
            )
        ]
    )
    captured_messages: list[dict[str, Any]] = []
    captured_tool_names: list[str] = []

    def fake_chat(messages: Any, tools: Any, model_cfg: Any) -> LLMResponse:
        captured_messages.extend(messages)
        captured_tool_names.extend(t["function"]["name"] for t in tools)
        return LLMResponse(
            text=None,
            tool_calls=[
                ToolCall(
                    id="c1",
                    name="submit_report",
                    arguments={
                        "root_cause_service": "recommendationservice",
                        "fault_category": "resource_leak",
                        "confidence": 0.9,
                        "evidence": ["cpython_memory_bytes_by_job growing"],
                        "remediation_action": "restart",
                        "remediation_target": "recommendationservice",
                        "remediation_details": "Restart pod and disable leaking cache flag.",
                        "escalate": False,
                        "summary": "Memory leak confirmed.",
                    },
                )
            ],
            provider="fake",
            model="fake-model",
            usage=TokenUsage(prompt_tokens=120, completion_tokens=20, total_tokens=140),
            latency_ms=10.0,
        )

    res = run_react_loop(
        _MinimalBackend(),
        cfg,
        tool_mode="engineered",
        prompt_mode="framed",
        episodic_retriever=retriever,
        episodic_min_score=0.55,
        exclude_scenario_id="scenario_001_dev",
        chat_fn=fake_chat,
    )
    assert res.termination_reason == "submitted"
    assert retriever.last_exclude == "scenario_001_dev"
    assert retriever.last_min_score == 0.55
    assert "search_past_incidents" not in captured_tool_names
    user_msg = captured_messages[1]["content"]
    assert "Similar Past Incidents" in user_msg
    assert "scenario_010_dev" in user_msg
    assert "scenario_001_dev" not in user_msg
    assert "scenario_099_dev" not in user_msg
