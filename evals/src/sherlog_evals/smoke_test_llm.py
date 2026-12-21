from __future__ import annotations

import argparse
import json
import os
import statistics
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dotenv import load_dotenv

from sherlog.llm.adapter import chat
from sherlog.llm.models import ModelConfig, ProviderEndpoint

load_dotenv()

# Edit model IDs to match the exact free-tier models you want to test.
CANDIDATES: list[ProviderEndpoint] = [
    ProviderEndpoint(
        name="groq-gpt-oss-120b",
        base_url="https://api.groq.com/openai/v1",
        api_key_env="GROQ_API_KEY",
        model="openai/gpt-oss-120b",
    ),
    ProviderEndpoint(
        name="groq-gpt-oss-20b",
        base_url="https://api.groq.com/openai/v1",
        api_key_env="GROQ_API_KEY",
        model="openai/gpt-oss-20b",
    ),
    ProviderEndpoint(
        name="groq-qwen3.8-27b",
        base_url="https://api.groq.com/openai/v1",
        api_key_env="GROQ_API_KEY",
        model="qwen/qwen3.8-27b",
    ),
    ProviderEndpoint(
        name="gemini-2.5-flash",
        base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        api_key_env="GEMINI_API_KEY",
        model="gemini-2.5-flash",
    ),
    ProviderEndpoint(
        name="cerebras-llama-3.3-70b",
        base_url="https://api.cerebras.ai/v1",
        api_key_env="CEREBRAS_API_KEY",
        model="llama-3.3-70b",
    ),
    ProviderEndpoint(
        name="mistral-small",
        base_url="https://api.mistral.ai/v1",
        api_key_env="MISTRAL_API_KEY",
        model="mistral-small-latest",
    ),
]

SMOKE_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "query_metrics",
            "description": "Query a named Prometheus metric time series over a relative window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "metric_name": {"type": "string"},
                    "service": {"type": "string"},
                    "window_minutes": {"type": "integer", "default": 30},
                },
                "required": ["metric_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "query_logs",
            "description": "Search container logs by service, substring query, and relative window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {"type": "string"},
                    "query": {"type": "string"},
                    "window_minutes": {"type": "integer", "default": 30},
                    "limit": {"type": "integer", "default": 100},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_deploys",
            "description": "Fetch recent deployment and config-change events.",
            "parameters": {
                "type": "object",
                "properties": {
                    "service": {"type": "string"},
                    "window_minutes": {"type": "integer", "default": 60},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "submit_report",
            "description": "Submit the final structured incident root-cause report.",
            "parameters": {
                "type": "object",
                "properties": {
                    "root_cause_service": {"type": ["string", "null"]},
                    "fault_category": {
                        "type": "string",
                        "enum": [
                            "error_rate_regression",
                            "dependency_outage",
                            "bad_deploy",
                            "resource_leak",
                            "slow_dependency",
                            "resource_saturation",
                            "cascading_failure",
                            "no_determinable_cause",
                        ],
                    },
                    "evidence": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "source": {
                                    "type": "string",
                                    "enum": ["metrics", "logs", "traces", "deploys"],
                                },
                                "reference": {"type": "string"},
                                "claim": {"type": "string"},
                            },
                            "required": ["source", "reference", "claim"],
                        },
                    },
                    "proposed_remediation": {
                        "type": "object",
                        "properties": {
                            "action": {
                                "type": "string",
                                "enum": [
                                    "rollback",
                                    "restart",
                                    "scale",
                                    "config_change",
                                    "escalate",
                                ],
                            },
                            "target": {"type": "string"},
                            "detail": {"type": "string"},
                        },
                        "required": ["action", "target", "detail"],
                    },
                    "confidence": {"type": "number"},
                    "escalate": {"type": "boolean"},
                },
                "required": [
                    "root_cause_service",
                    "fault_category",
                    "evidence",
                    "proposed_remediation",
                    "confidence",
                    "escalate",
                ],
            },
        },
    },
]

SYSTEM_PROMPT = (
    "You are an on-call incident investigator. Use the provided tools to inspect "
    "metrics, logs, and deploys, or call submit_report when asked to finalize. "
    "Always respond with a tool call."
)


@dataclass
class SmokeCase:
    case_id: str
    expected_tool: str
    messages: list[dict[str, Any]]
    required_args: tuple[str, ...]
    is_recovery: bool = False
    expected_arg_value: tuple[str, str] | None = None


def build_cases() -> list[SmokeCase]:
    def u(text: str) -> list[dict[str, Any]]:
        return [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": text}]

    cases: list[SmokeCase] = [
        # 5 query_metrics cases
        SmokeCase(
            "m1",
            "query_metrics",
            u("Check metric http_request_rate_by_job for frontend over the last 15 minutes."),
            ("metric_name",),
            expected_arg_value=("metric_name", "http_request_rate_by_job"),
        ),
        SmokeCase(
            "m2",
            "query_metrics",
            u("Fetch jvm_cpu_recent_utilization_ratio for adservice over the last 30 minutes."),
            ("metric_name",),
            expected_arg_value=("metric_name", "jvm_cpu_recent_utilization_ratio"),
        ),
        SmokeCase(
            "m3",
            "query_metrics",
            u("Query process_runtime_cpython_memory_bytes for recommendationservice."),
            ("metric_name",),
            expected_arg_value=("metric_name", "process_runtime_cpython_memory_bytes"),
        ),
        SmokeCase(
            "m4",
            "query_metrics",
            u("Check jvm_gc_duration_seconds_count across all services for the last 20 minutes."),
            ("metric_name",),
            expected_arg_value=("metric_name", "jvm_gc_duration_seconds_count"),
        ),
        SmokeCase(
            "m5",
            "query_metrics",
            u("Inspect dotnet_exceptions_rate_by_job for cartservice in the last 10 minutes."),
            ("metric_name",),
            expected_arg_value=("metric_name", "dotnet_exceptions_rate_by_job"),
        ),
        # 5 query_logs cases
        SmokeCase(
            "l1",
            "query_logs",
            u("Search paymentservice logs for 'error' in the last 15 minutes."),
            ("service",),
        ),
        SmokeCase(
            "l2",
            "query_logs",
            u("Look for 'Unavailable' in checkoutservice logs over the last 30 minutes."),
            ("service", "query"),
        ),
        SmokeCase(
            "l3",
            "query_logs",
            u("Pull the latest 50 log lines from adservice."),
            ("service",),
        ),
        SmokeCase(
            "l4",
            "query_logs",
            u("Search recommendationservice logs for 'memory'."),
            ("service", "query"),
        ),
        SmokeCase(
            "l5",
            "query_logs",
            u("Search cartservice logs for 'redis' in the last 20 minutes."),
            ("service", "query"),
        ),
        # 4 get_deploys cases
        SmokeCase(
            "d1",
            "get_deploys",
            u("Check recent deploys for paymentservice in the last 60 minutes."),
            (),
        ),
        SmokeCase(
            "d2",
            "get_deploys",
            u("List all deploys across all services in the last 30 minutes."),
            (),
        ),
        SmokeCase(
            "d3",
            "get_deploys",
            u("Were there any config changes or deploys to productcatalogservice recently?"),
            (),
        ),
        SmokeCase(
            "d4",
            "get_deploys",
            u("Get deployment history for frontend over the last 45 minutes."),
            (),
        ),
        # 3 submit_report cases
        SmokeCase(
            "r1",
            "submit_report",
            u(
                "You already confirmed paymentservice had a bad deploy v2.4.1 causing gRPC "
                "Unavailable errors in checkoutservice logs. Submit the final report now "
                "proposing a rollback of paymentservice."
            ),
            (
                "root_cause_service",
                "fault_category",
                "evidence",
                "proposed_remediation",
                "confidence",
                "escalate",
            ),
        ),
        SmokeCase(
            "r2",
            "submit_report",
            u(
                "You already confirmed adservice JVM CPU is at 0.96 with thread starvation in "
                "adservice logs. Submit the final report now proposing to scale adservice."
            ),
            (
                "root_cause_service",
                "fault_category",
                "evidence",
                "proposed_remediation",
                "confidence",
                "escalate",
            ),
        ),
        SmokeCase(
            "r3",
            "submit_report",
            u(
                "Telemetry shows mild frontend image load delay with zero backend errors and "
                "no culprit deploys. Submit the final report escalating with escalate=true "
                "and fault_category='no_determinable_cause'."
            ),
            (
                "root_cause_service",
                "fault_category",
                "evidence",
                "proposed_remediation",
                "confidence",
                "escalate",
            ),
        ),
        # 3 error-recovery cases
        SmokeCase(
            "e1",
            "query_metrics",
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "Check CPU usage on adservice."},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_bad_1",
                            "type": "function",
                            "function": {
                                "name": "query_metrics",
                                "arguments": json.dumps({"metric_name": "cpu_usage"}),
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_bad_1",
                    "content": (
                        "Error: Unknown metric 'cpu_usage'. Available metrics: "
                        "http_request_rate_by_job, jvm_cpu_recent_utilization_ratio, "
                        "process_runtime_cpython_memory_bytes"
                    ),
                },
            ],
            ("metric_name",),
            is_recovery=True,
            expected_arg_value=("metric_name", "jvm_cpu_recent_utilization_ratio"),
        ),
        SmokeCase(
            "e2",
            "query_metrics",
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "Check Python memory on recommendationservice."},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_bad_2",
                            "type": "function",
                            "function": {
                                "name": "query_metrics",
                                "arguments": json.dumps({"metric_name": "memory_bytes"}),
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_bad_2",
                    "content": (
                        "Error: Unknown metric 'memory_bytes'. Available metrics: "
                        "http_request_rate_by_job, process_runtime_cpython_memory_bytes, "
                        "jvm_memory_used_bytes"
                    ),
                },
            ],
            ("metric_name",),
            is_recovery=True,
            expected_arg_value=("metric_name", "process_runtime_cpython_memory_bytes"),
        ),
        SmokeCase(
            "e3",
            "query_logs",
            [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": "Check paymentservice logs for errors."},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call_bad_3",
                            "type": "function",
                            "function": {
                                "name": "query_logs",
                                "arguments": "{service: paymentservice",
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call_bad_3",
                    "content": "Error: Malformed JSON arguments. Please retry with valid JSON.",
                },
            ],
            ("service",),
            is_recovery=True,
            expected_arg_value=("service", "paymentservice"),
        ),
    ]
    return cases


def evaluate_candidate(
    endpoint: ProviderEndpoint,
    cases: list[SmokeCase],
    delay_seconds: float,
    out_file: Path,
) -> dict[str, Any]:
    config = ModelConfig(providers=[endpoint], temperature=0.0, max_tokens=1024)
    valid = 0
    malformed = 0
    api_errors = 0
    recovery_ok = 0
    recovery_total = sum(1 for c in cases if c.is_recovery)
    latencies: list[float] = []
    total_tokens = 0

    for idx, case in enumerate(cases, start=1):
        record: dict[str, Any] = {
            "candidate": endpoint.name,
            "model": endpoint.model,
            "case_id": case.case_id,
            "expected_tool": case.expected_tool,
        }
        try:
            resp = chat(case.messages, SMOKE_TOOLS, config)
            latencies.append(resp.latency_ms)
            total_tokens += resp.usage.total_tokens

            if not resp.tool_calls:
                record["status"] = "no_tool_call"
            else:
                tc = resp.tool_calls[0]
                if tc.parse_error is not None:
                    malformed += 1
                    record["status"] = "malformed"
                    record["error"] = tc.parse_error
                else:
                    name_ok = tc.name == case.expected_tool
                    args_ok = all(k in tc.arguments for k in case.required_args)
                    val_ok = True
                    if case.expected_arg_value is not None:
                        k, expected_v = case.expected_arg_value
                        val_ok = str(tc.arguments.get(k, "")) == expected_v

                    if name_ok and args_ok and val_ok:
                        valid += 1
                        if case.is_recovery:
                            recovery_ok += 1
                        record["status"] = "pass"
                    else:
                        record["status"] = "wrong_tool_or_args"
                        record["got_tool"] = tc.name
                        record["got_args"] = tc.arguments
        except Exception as exc:
            api_errors += 1
            record["status"] = "api_error"
            record["error"] = str(exc)

        with out_file.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record) + "\n")

        print(f"  [{endpoint.name}] {idx:02d}/{len(cases)} {case.case_id}: {record['status']}")
        if delay_seconds > 0 and idx < len(cases):
            time.sleep(delay_seconds)

    return {
        "candidate": endpoint.name,
        "model": endpoint.model,
        "valid": f"{valid}/{len(cases)}",
        "malformed": f"{malformed}/{len(cases)}",
        "recovery": f"{recovery_ok}/{recovery_total}",
        "api_errors": api_errors,
        "median_ms": round(statistics.median(latencies), 1) if latencies else 0.0,
        "tokens": total_tokens,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="20-call tool-calling smoke test.")
    parser.add_argument("--delay", type=float, default=1.5, help="Seconds between requests.")
    parser.add_argument("--limit", type=int, default=20, help="Cap cases for a quick dry run.")
    args = parser.parse_args()

    active = [c for c in CANDIDATES if os.environ.get(c.api_key_env)]
    if not active:
        raise SystemExit("No provider API keys found in environment/.env.")

    cases = build_cases()[: args.limit]
    out_file = Path("evals/smoke_test_results.jsonl")
    out_file.unlink(missing_ok=True)

    summaries: list[dict[str, Any]] = []
    for endpoint in active:
        print(f"\n=== Testing {endpoint.name} ({endpoint.model}) ===")
        summaries.append(evaluate_candidate(endpoint, cases, args.delay, out_file))

    print("\n=== SMOKE TEST SUMMARY ===")
    header = (
        f"{'Candidate':<24} {'Valid':<8} {'Malformed':<10} "
        f"{'Recovery':<10} {'APIErr':<8} {'Med ms':<9} {'Tokens':<8}"
    )
    print(header)
    print("-" * len(header))
    for s in summaries:
        print(
            f"{s['candidate']:<24} {s['valid']:<8} {s['malformed']:<10} "
            f"{s['recovery']:<10} {s['api_errors']:<8} {s['median_ms']:<9} {s['tokens']:<8}"
        )


if __name__ == "__main__":
    main()