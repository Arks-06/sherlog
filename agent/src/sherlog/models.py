from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from sherlog.llm.models import TokenUsage, ToolCall

FaultCategory = Literal[
    "config_change",
    "dependency_outage",
    "bad_deploy",
    "resource_leak",
    "slow_dependency",
    "resource_saturation",
    "cascading_failure",
    "no_determinable_cause",
]

RemediationAction = Literal[
    "rollback",
    "restart",
    "scale",
    "config_change",
    "escalate",
]

TerminationReason = Literal[
    "submitted",
    "max_steps",
    "max_tokens",
    "stalled",
    "llm_error",
]


class IncidentReport(BaseModel):
    """Structured terminal output contract submitted by the agent."""

    root_cause_service: str | None = Field(
        default=None,
        description="Root-cause microservice name, or null if escalating with insufficient evidence.",
    )
    fault_category: FaultCategory
    summary: str = Field(..., min_length=1, description="Concise explanation of the root cause.")
    evidence: list[str] = Field(
        ...,
        min_length=1,
        description="Observed log lines, metric anomalies, or deploy IDs supporting the diagnosis.",
    )
    ruled_out_hypotheses: list[str] = Field(
        default_factory=list,
        description="Alternative services or hypotheses checked and ruled out.",
    )
    remediation_action: RemediationAction
    remediation_target: str = Field(..., min_length=1)
    remediation_details: str = Field(..., min_length=1)
    escalate: bool = Field(
        default=False,
        description="True when evidence is insufficient and human escalation is required.",
    )
    confidence: float = Field(..., ge=0.0, le=1.0)


class ToolExecutionResult(BaseModel):
    """Result of a single tool invocation, including truncation and latency telemetry."""

    tool_name: str
    output: str
    raw_char_count: int
    returned_char_count: int
    truncated: bool
    tool_latency_ms: float = 0.0
    is_error: bool = False
    submitted_report: IncidentReport | None = None


class StepRecord(BaseModel):
    """Per-step trajectory log capturing reasoning, tool calls, outputs, tokens, and latency."""

    step: int
    provider: str
    model: str
    assistant_text: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    tool_results: list[ToolExecutionResult] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    llm_latency_ms: float = 0.0
    tool_latency_ms: float = 0.0
    finish_reason: str | None = None


class AgentRunResult(BaseModel):
    """Final output and full trajectory from a single agent investigation run."""

    report: IncidentReport | None = None
    termination_reason: TerminationReason
    error_message: str | None = None
    steps: list[StepRecord] = Field(default_factory=list)
    models_used: list[str] = Field(default_factory=list)
    total_steps: int = 0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    total_llm_latency_ms: float = 0.0
    total_tool_latency_ms: float = 0.0
    truncation_count: int = 0

    @property
    def total_latency_ms(self) -> float:
        return self.total_llm_latency_ms + self.total_tool_latency_ms
