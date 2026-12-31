from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from sherlog.llm.models import LLMResponse, ModelConfig, ProviderEndpoint, TokenUsage, ToolCall
from sherlog.loop import run_react_loop
from sherlog.memory.semantic import (
    ServiceGraphMemory,
    chunk_markdown_runbooks,
    get_semantic_tool_schemas,
    reciprocal_rank_fusion,
)


class _StubRetriever:
    def __init__(self, results: list[dict[str, Any]]) -> None:
        self._results = results
        self.queries: list[str] = []

    def search(
        self,
        query: str,
        *,
        top_k: int = 3,
        min_score: float = 0.01,
    ) -> list[dict[str, Any]]:
        self.queries.append(query)
        return self._results[:top_k]


class _DummyBackend:
    def get_alerts(self) -> list[dict[str, Any]]:
        return [{"labels": {"alertname": "MemoryGrowthAnomaly"}, "state": "firing"}]

    def list_metrics(self) -> list[str]:
        return ["cpython_memory_bytes_by_job"]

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


def test_chunk_markdown_runbooks_splits_sections_and_tags_metadata(tmp_path: Path) -> None:
    rb = tmp_path / "RecommendationMemoryLeak.md"
    rb.write_text(
        "# Runbook: RecommendationMemoryLeak\n\n"
        "## Description\n"
        "MemoryGrowthAnomaly fires when recommendationservice memory climbs.\n\n"
        "## Remediation\n"
        "Restart recommendationservice.\n",
        encoding="utf-8",
    )

    chunks = chunk_markdown_runbooks(tmp_path)
    assert len(chunks) == 2
    assert chunks[0].section == "Description"
    assert "recommendationservice" in chunks[0].services
    assert "MemoryGrowthAnomaly" in chunks[0].alerts
    assert chunks[1].section == "Remediation"


def test_reciprocal_rank_fusion_boosts_overlap() -> None:
    scores = reciprocal_rank_fusion(["c1", "c2"], ["c2", "c3"], k=60)
    assert scores["c2"] > scores["c1"]
    assert scores["c1"] > scores["c3"]


def test_service_graph_lookup_and_unknown_error() -> None:
    graph = ServiceGraphMemory(
        {
            "frontend": {
                "protocol": "HTTP",
                "runtime": "Node.js",
                "callers": ["frontend-proxy"],
                "callees": ["adservice"],
                "key_metrics": ["http_error_500_rate_by_job"],
                "quirks": ["background /500 noise"],
            }
        }
    )
    overview = graph.get(None)
    assert "frontend" in overview["services"]
    detail = graph.get("frontend")
    assert detail["callees"] == ["adservice"]
    with pytest.raises(ValueError, match="Unknown service"):
        graph.get("nonexistent")


def test_semantic_tool_schemas() -> None:
    names = {s["function"]["name"] for s in get_semantic_tool_schemas()}
    assert names == {"search_runbooks", "get_service_graph"}


def test_react_loop_agentic_rag_and_service_graph() -> None:
    retriever = _StubRetriever(
        [
            {
                "chunk_id": "MemoryGrowthAnomaly::description",
                "runbook_name": "MemoryGrowthAnomaly",
                "section": "Description",
                "score": 0.032,
                "content": "Check cpython_memory_bytes_by_job on recommendationservice.",
            }
        ]
    )
    graph = ServiceGraphMemory(
        {
            "recommendationservice": {
                "protocol": "gRPC",
                "runtime": "Python",
                "callers": ["frontend"],
                "callees": ["productcatalogservice"],
                "key_metrics": ["cpython_memory_bytes_by_job"],
                "quirks": ["Not always in Jaeger error traces"],
            }
        }
    )
    turns = iter(
        [
            LLMResponse(
                tool_calls=[
                    ToolCall(id="1", name="search_runbooks", arguments={"query": "memory leak"}),
                    ToolCall(
                        id="2",
                        name="get_service_graph",
                        arguments={"service": "recommendationservice"},
                    ),
                ],
                usage=TokenUsage(prompt_tokens=100, completion_tokens=30, total_tokens=130),
                latency_ms=5.0,
                provider="mock",
                model="mock",
            ),
            LLMResponse(
                tool_calls=[
                    ToolCall(
                        id="3",
                        name="submit_report",
                        arguments={
                            "root_cause_service": "recommendationservice",
                            "fault_category": "resource_leak",
                            "summary": "Unbounded cache growth.",
                            "evidence": ["MemoryGrowthAnomaly runbook match"],
                            "ruled_out_hypotheses": [],
                            "remediation_action": "restart",
                            "remediation_target": "recommendationservice",
                            "remediation_details": "Restart container.",
                            "escalate": False,
                            "confidence": 0.9,
                        },
                    )
                ],
                usage=TokenUsage(prompt_tokens=150, completion_tokens=30, total_tokens=180),
                latency_ms=5.0,
                provider="mock",
                model="mock",
            ),
        ]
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
        runbook_retriever=retriever,
        service_graph=graph,
        chat_fn=lambda m, t, c: next(turns),
    )
    assert res.termination_reason == "submitted"
    assert retriever.queries == ["memory leak"]
    assert "cpython_memory_bytes_by_job" in res.steps[0].tool_results[0].output
    assert "Not always in Jaeger" in res.steps[0].tool_results[1].output


def test_react_loop_passive_rag_injects_upfront() -> None:
    retriever = _StubRetriever(
        [
            {
                "chunk_id": "rb::sec",
                "runbook_name": "MemoryGrowthAnomaly",
                "section": "Description",
                "score": 0.03,
                "content": "Passive RAG injected content.",
            }
        ]
    )
    seen_user: list[str] = []

    def fake_chat(msgs: list[dict[str, Any]], tools: Any, cfg: Any) -> LLMResponse:
        seen_user.append(msgs[1]["content"])
        tool_names = {t["function"]["name"] for t in tools}
        assert "search_runbooks" not in tool_names
        return LLMResponse(
            tool_calls=[
                ToolCall(
                    id="1",
                    name="submit_report",
                    arguments={
                        "root_cause_service": "recommendationservice",
                        "fault_category": "resource_leak",
                        "summary": "Leak.",
                        "evidence": ["alert"],
                        "ruled_out_hypotheses": [],
                        "remediation_action": "restart",
                        "remediation_target": "recommendationservice",
                        "remediation_details": "Restart.",
                        "escalate": False,
                        "confidence": 0.8,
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
        runbook_retriever=retriever,
        passive_rag=True,
        chat_fn=fake_chat,
    )
    assert res.termination_reason == "submitted"
    assert "Retrieved Runbooks (Passive RAG)" in seen_user[0]
    assert "Passive RAG injected content." in seen_user[0]
