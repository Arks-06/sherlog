from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field


class ProviderEndpoint(BaseModel):
    """Single OpenAI-compatible provider entry in a fallback chain."""

    name: str  # e.g. "groq", "gemini", "cerebras", "mistral"
    base_url: str
    api_key_env: str  # env var name only (never store raw keys in config/traces)
    model: str


class ModelConfig(BaseModel):
    """Ordered fallback chain + generation settings."""

    providers: list[ProviderEndpoint] = Field(..., min_length=1)
    temperature: float = 0.0
    max_tokens: int = 2048
    timeout_seconds: float = 60.0
    max_retries: int = 3
    base_backoff_seconds: float = 1.5


class ToolCall(BaseModel):
    """Normalized tool call; captures malformed JSON cleanly so the loop can feed errors back."""

    id: str
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    raw_arguments: str = ""
    parse_error: str | None = None


class TokenUsage(BaseModel):
    """Provider-reported token counts (never locally estimated)."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


class LLMResponse(BaseModel):
    """Normalized response returned by chat()."""

    text: str | None = None
    tool_calls: list[ToolCall] = Field(default_factory=list)
    usage: TokenUsage = Field(default_factory=TokenUsage)
    latency_ms: float
    provider: str
    model: str
    finish_reason: str | None = None
    timestamp_utc: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())