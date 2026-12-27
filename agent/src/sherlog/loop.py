from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any, Literal

from sherlog.context.compaction import ContextMode, prepare_context_messages
from sherlog.context.prompts import PromptMode, build_system_prompt
from sherlog.llm.adapter import chat as default_chat
from sherlog.llm.models import LLMResponse, ModelConfig, ToolCall
from sherlog.models import (
    AgentRunResult,
    IncidentReport,
    StepRecord,
    TerminationReason,
    ToolExecutionResult,
)
from sherlog.tools.backend import TelemetryBackend
from sherlog.tools.crude import CrudeToolExecutor, get_tool_schemas
from sherlog.tools.engineered import EngineeredToolExecutor, get_engineered_tool_schemas

ChatFn = Callable[
    [list[dict[str, Any]], list[dict[str, Any]] | None, ModelConfig],
    LLMResponse,
]


def _extract_tool_defaults(tools: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    defaults: dict[str, dict[str, Any]] = {}
    for t in tools:
        fn = t.get("function", {})
        name = fn.get("name")
        props = fn.get("parameters", {}).get("properties", {})
        if name and isinstance(props, dict):
            defaults[name] = {
                k: v["default"] for k, v in props.items() if isinstance(v, dict) and "default" in v
            }
    return defaults


def _normalized_call_key(
    tool_name: str,
    arguments: dict[str, Any],
    tool_defaults: dict[str, dict[str, Any]],
) -> tuple[str, str]:
    merged = {**tool_defaults.get(tool_name, {}), **arguments}
    cleaned = {k: v for k, v in merged.items() if v is not None}
    return (tool_name, json.dumps(cleaned, sort_keys=True))


def _error_result(tool_name: str, msg: str) -> ToolExecutionResult:
    return ToolExecutionResult(
        tool_name=tool_name,
        output=msg,
        raw_char_count=len(msg),
        returned_char_count=len(msg),
        truncated=False,
        is_error=True,
    )


def _assistant_tool_call_message(text: str | None, calls: list[ToolCall]) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": text or "",
        "tool_calls": [
            {
                "id": tc.id,
                "type": "function",
                "function": {
                    "name": tc.name,
                    "arguments": tc.raw_arguments or json.dumps(tc.arguments),
                },
            }
            for tc in calls
        ],
    }


def run_react_loop(
    backend: TelemetryBackend,
    model_config: ModelConfig,
    *,
    tool_mode: Literal["crude", "engineered"] = "crude",
    prompt_mode: PromptMode = "minimal",
    context_mode: ContextMode = "none",
    keep_recent_tools: int = 3,
    compact_prompt_tokens: int = 3_800,
    max_steps: int = 12,
    max_tokens: int = 40_000,
    max_no_tool_turns: int = 2,
    max_output_chars: int = 12_000,
    verbose: bool = False,
    chat_fn: ChatFn = default_chat,
) -> AgentRunResult:
    """Execute the from-scratch ReAct loop against any TelemetryBackend."""
    available_metrics = backend.list_metrics()
    if tool_mode == "engineered":
        tools = get_engineered_tool_schemas(available_metrics)
        executor: CrudeToolExecutor | EngineeredToolExecutor = EngineeredToolExecutor(
            backend, max_output_chars=max_output_chars
        )
    else:
        tools = get_tool_schemas(available_metrics)
        executor = CrudeToolExecutor(backend, max_output_chars=max_output_chars)

    tool_defaults = _extract_tool_defaults(tools)
    tool_names = [t["function"]["name"] for t in tools if t["function"]["name"] != "submit_report"]
    messages: list[dict[str, Any]] = [
        {
            "role": "system",
            "content": build_system_prompt(available_metrics, tool_names, prompt_mode=prompt_mode),
        },
        {
            "role": "user",
            "content": (
                "An incident alert has fired. Investigate and call submit_report when ready.\n\n"
                f"Alerts:\n{json.dumps(backend.get_alerts(), indent=2)}"
            ),
        },
    ]

    steps: list[StepRecord] = []
    models_used: list[str] = []
    seen_calls: set[tuple[str, str]] = set()
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_tokens = 0
    total_llm_latency_ms = 0.0
    total_tool_latency_ms = 0.0
    truncation_count = 0
    no_tool_turns = 0
    last_prompt_tokens = 0

    report: IncidentReport | None = None
    termination_reason: TerminationReason = "max_steps"
    error_message: str | None = None

    for step_idx in range(1, max_steps + 1):
        context_view = prepare_context_messages(
            messages,
            context_mode=context_mode,
            last_prompt_tokens=last_prompt_tokens,
            keep_recent_tools=keep_recent_tools,
            compact_prompt_tokens=compact_prompt_tokens,
        )
        try:
            resp = chat_fn(context_view, tools, model_config)
        except RuntimeError as exc:
            termination_reason = "llm_error"
            error_message = str(exc)
            if verbose:
                print(f"\n[Step {step_idx}] LLM_ERROR: {error_message}", flush=True)
            break

        last_prompt_tokens = resp.usage.prompt_tokens
        total_prompt_tokens += resp.usage.prompt_tokens
        total_completion_tokens += resp.usage.completion_tokens
        total_tokens += resp.usage.total_tokens
        total_llm_latency_ms += resp.latency_ms

        if verbose:
            compacted_note = (
                f" | view_msgs={len(context_view)}/{len(messages)}"
                if len(context_view) != len(messages)
                else ""
            )
            print(
                f"\n--- Step {step_idx} | {resp.provider}:{resp.model} | "
                f"llm={resp.latency_ms:.0f}ms | tok={resp.usage.total_tokens} "
                f"(in={resp.usage.prompt_tokens}, out={resp.usage.completion_tokens})"
                f"{compacted_note} ---",
                flush=True,
            )
            if resp.text:
                print(f"  THOUGHT: {resp.text.strip()}", flush=True)

        model_tag = f"{resp.provider}:{resp.model}"
        if model_tag not in models_used:
            models_used.append(model_tag)

        step_results: list[ToolExecutionResult] = []
        step_tool_latency_ms = 0.0

        # Case 1: Model replied with plain text and no tool calls.
        if not resp.tool_calls:
            no_tool_turns += 1
            messages.append({"role": "assistant", "content": resp.text or ""})
            steps.append(
                StepRecord(
                    step=step_idx,
                    provider=resp.provider,
                    model=resp.model,
                    assistant_text=resp.text,
                    tool_calls=[],
                    tool_results=[],
                    usage=resp.usage,
                    llm_latency_ms=resp.latency_ms,
                    tool_latency_ms=0.0,
                    finish_reason=resp.finish_reason,
                )
            )
            if verbose:
                print(
                    f"  STALL ({no_tool_turns}/{max_no_tool_turns}): model gave no tool calls.",
                    flush=True,
                )
            if no_tool_turns >= max_no_tool_turns:
                termination_reason = "stalled"
                break
            messages.append(
                {
                    "role": "user",
                    "content": (
                        "Please call a telemetry tool to continue investigating, "
                        "or call submit_report to finalize your diagnosis."
                    ),
                }
            )
        else:
            no_tool_turns = 0
            provider_malformed = [tc for tc in resp.tool_calls if tc.name == "__malformed__"]
            wire_calls = [tc for tc in resp.tool_calls if tc.name != "__malformed__"]

            # Case 2: Provider rejected malformed tool syntax (no valid tool_call_id to reply to).
            if provider_malformed and not wire_calls:
                err_text = provider_malformed[0].parse_error or "invalid tool call syntax"
                if verbose:
                    print(f"  MALFORMED_TOOL_SYNTAX: {err_text[:200]}", flush=True)
                messages.append({"role": "assistant", "content": resp.text or ""})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your previous tool call had invalid syntax ({err_text}). "
                            "Please retry with valid JSON arguments."
                        ),
                    }
                )
            else:
                # Case 3: Normal tool calls (may include per-call parse_error or duplicates).
                messages.append(_assistant_tool_call_message(resp.text, wire_calls))
                for tc in wire_calls:
                    if tc.parse_error:
                        result = _error_result(
                            tc.name,
                            f"Error: Malformed JSON arguments ({tc.parse_error}). "
                            "Please fix the JSON and retry.",
                        )
                    else:
                        dedupe_key = _normalized_call_key(tc.name, tc.arguments, tool_defaults)
                        if tc.name != "submit_report" and dedupe_key in seen_calls:
                            result = _error_result(
                                tc.name,
                                f"Error: Duplicate call to '{tc.name}' with identical arguments "
                                "already executed. Use the previous observation or adjust your query.",
                            )
                        else:
                            if tc.name != "submit_report":
                                seen_calls.add(dedupe_key)
                            result = executor.execute(tc.name, tc.arguments)

                    step_results.append(result)
                    step_tool_latency_ms += result.tool_latency_ms
                    total_tool_latency_ms += result.tool_latency_ms
                    if result.truncated:
                        truncation_count += 1

                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": tc.id,
                            "content": result.output,
                        }
                    )

                    if result.submitted_report is not None:
                        report = result.submitted_report

                    if verbose:
                        preview = result.output.replace("\n", " ")[:400]
                        print(f"  CALL: {tc.name}({json.dumps(tc.arguments)})", flush=True)
                        print(
                            f"  OUT ({result.returned_char_count}/{result.raw_char_count} chars, "
                            f"trunc={result.truncated}, err={result.is_error}, "
                            f"tool={result.tool_latency_ms:.1f}ms): {preview}",
                            flush=True,
                        )

            steps.append(
                StepRecord(
                    step=step_idx,
                    provider=resp.provider,
                    model=resp.model,
                    assistant_text=resp.text,
                    tool_calls=resp.tool_calls,
                    tool_results=step_results,
                    usage=resp.usage,
                    llm_latency_ms=resp.latency_ms,
                    tool_latency_ms=step_tool_latency_ms,
                    finish_reason=resp.finish_reason,
                )
            )

            if report is not None:
                termination_reason = "submitted"
                break

        if total_tokens >= max_tokens:
            termination_reason = "max_tokens"
            break

    return AgentRunResult(
        report=report,
        termination_reason=termination_reason,
        error_message=error_message,
        steps=steps,
        models_used=models_used,
        total_steps=len(steps),
        total_prompt_tokens=total_prompt_tokens,
        total_completion_tokens=total_completion_tokens,
        total_tokens=total_tokens,
        total_llm_latency_ms=total_llm_latency_ms,
        total_tool_latency_ms=total_tool_latency_ms,
        truncation_count=truncation_count,
    )
