from __future__ import annotations

import json
import os
import random
import time
from typing import Any

import openai
from dotenv import load_dotenv

from sherlog.llm.models import LLMResponse, ModelConfig, ProviderEndpoint, TokenUsage, ToolCall

load_dotenv()

_RETRYABLE_ERRORS = (
    openai.RateLimitError,
    openai.InternalServerError,
    openai.APITimeoutError,
    openai.APIConnectionError,
)


def _parse_tool_calls(raw_tool_calls: list[Any] | None) -> list[ToolCall]:
    """Normalize OpenAI SDK tool calls; capture malformed JSON instead of crashing."""
    if not raw_tool_calls:
        return []

    parsed: list[ToolCall] = []
    for tc in raw_tool_calls:
        raw_args = tc.function.arguments or ""
        try:
            args = json.loads(raw_args) if raw_args.strip() else {}
            if not isinstance(args, dict):
                raise TypeError(f"Expected JSON object for arguments, got {type(args).__name__}")
            parsed.append(
                ToolCall(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=args,
                    raw_arguments=raw_args,
                )
            )
        except (json.JSONDecodeError, TypeError) as exc:
            parsed.append(
                ToolCall(
                    id=tc.id,
                    name=tc.function.name,
                    arguments={},
                    raw_arguments=raw_args,
                    parse_error=str(exc),
                )
            )
    return parsed


def _call_single_provider(
    endpoint: ProviderEndpoint,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    model_config: ModelConfig,
) -> LLMResponse:
    api_key = os.environ.get(endpoint.api_key_env)
    if not api_key:
        raise RuntimeError(f"Missing API key environment variable: {endpoint.api_key_env}")

    client = openai.OpenAI(
        api_key=api_key,
        base_url=endpoint.base_url,
        timeout=model_config.timeout_seconds,
    )

    kwargs: dict[str, Any] = {
        "model": endpoint.model,
        "messages": messages,
        "temperature": model_config.temperature,
        "max_tokens": model_config.max_tokens,
    }
    if tools:
        kwargs["tools"] = tools

    last_exc: Exception | None = None
    for attempt in range(model_config.max_retries):
        t0 = time.perf_counter()
        try:
            response = client.chat.completions.create(**kwargs)
            latency_ms = (time.perf_counter() - t0) * 1000.0

            choice = response.choices[0]
            msg = choice.message
            usage = TokenUsage(
                prompt_tokens=response.usage.prompt_tokens if response.usage else 0,
                completion_tokens=response.usage.completion_tokens if response.usage else 0,
                total_tokens=response.usage.total_tokens if response.usage else 0,
            )
            return LLMResponse(
                text=msg.content,
                tool_calls=_parse_tool_calls(msg.tool_calls),
                usage=usage,
                latency_ms=latency_ms,
                provider=endpoint.name,
                model=endpoint.model,
                finish_reason=choice.finish_reason,
            )
        except openai.BadRequestError as exc:
            latency_ms = (time.perf_counter() - t0) * 1000.0
            err_lower = str(exc).lower()
            if any(
                k in err_lower
                for k in ("tool_use_failed", "tool call validation failed", "parsing failed")
            ):
                return LLMResponse(
                    text=None,
                    tool_calls=[
                        ToolCall(
                            id="malformed_0",
                            name="__malformed__",
                            arguments={},
                            raw_arguments="",
                            parse_error=str(exc),
                        )
                    ],
                    usage=TokenUsage(),
                    latency_ms=latency_ms,
                    provider=endpoint.name,
                    model=endpoint.model,
                    finish_reason="malformed_tool_call",
                )
            raise
        except _RETRYABLE_ERRORS as exc:
            last_exc = exc
            if attempt < model_config.max_retries - 1:
                sleep_s = model_config.base_backoff_seconds * (2**attempt) + random.uniform(0, 0.5)
                time.sleep(sleep_s)

    raise RuntimeError(
        f"Provider {endpoint.name} ({endpoint.model}) failed after "
        f"{model_config.max_retries} attempts: {last_exc}"
    )


def chat(
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    model_config: ModelConfig,
) -> LLMResponse:
    """Call configured providers in order, falling through if retries exhaust."""
    errors: list[str] = []
    for endpoint in model_config.providers:
        try:
            return _call_single_provider(endpoint, messages, tools, model_config)
        except (openai.OpenAIError, RuntimeError) as exc:
            errors.append(f"{endpoint.name}: {exc}")

    raise RuntimeError("All configured LLM providers failed: " + " | ".join(errors))