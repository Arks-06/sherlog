from __future__ import annotations

from typing import Literal

PromptMode = Literal["minimal", "framed"]


def _build_minimal_prompt(available_metrics: list[str], tool_names: list[str]) -> str:
    metrics_list = ", ".join(sorted(available_metrics)) if available_metrics else "(none)"
    tools_list = ", ".join(tool_names)
    return (
        "You are an autonomous SRE incident-investigation agent.\n"
        "Investigate the firing alerts using the available telemetry tools "
        f"({tools_list}) and submit your final diagnosis by calling submit_report.\n"
        "Rules:\n"
        "- Only cite evidence directly observed in tool outputs.\n"
        "- If telemetry is insufficient to determine a root cause safely, set "
        "escalate=true, root_cause_service=null, fault_category='no_determinable_cause', "
        "and remediation_action='escalate'.\n"
        f"- Available metrics: {metrics_list}\n"
    )


def _build_framed_prompt(
    available_metrics: list[str],
    tool_names: list[str],
    procedural_rules: str | None = None,
) -> str:
    metrics_list = ", ".join(sorted(available_metrics)) if available_metrics else "(none)"
    tools_list = ", ".join(tool_names)
    has_scratchpad = "update_scratchpad" in tool_names
    has_graph = "get_service_graph" in tool_names
    has_runbooks = "search_runbooks" in tool_names
    has_episodic = "search_past_incidents" in tool_names

    mem_steps: list[str] = []
    if has_graph or has_runbooks or has_episodic:
        sem_calls = " and ".join(
            c
            for c, flag in [
                ("`get_service_graph()`", has_graph),
                ("`search_runbooks(alert_or_symptom)`", has_runbooks),
                ("`search_past_incidents(symptom_summary)`", has_episodic),
            ]
            if flag
        )
        mem_steps.append(
            f"**Use Memory First:** Call {sem_calls} for topology, known noise quirks, and playbooks."
        )
    mem_steps.append(
        "**Cluster-Wide Triage:** Call `get_traces(error_only=True)` (`concise`) and `get_deploys()` with no `service` filter."
    )
    if has_scratchpad:
        mem_steps.append(
            "**Save Findings to Working Memory (`update_scratchpad`):** Track hypotheses, evidence, ruled-out services, and next checks; skip already-checked calls."
        )
    mem_steps.append(
        "**Avoid the Edge-Proxy Trap:** Never blame `frontend` or `frontend-proxy` before checking downstream gRPC logs/metrics (ignore background `/500` noise)."
    )
    mem_steps.append(
        "**Corroborate Across Signals:** Match metric family to runtime: `span_*` (gRPC), `jvm_*` (`adservice`), `cpython_*` (`recommendationservice`), `dotnet_*`/`redis_*` (`cartservice`)."
    )
    mem_steps.append(
        "**Verify Deploy Causality:** Ignore benign `has_config_change: false` bumps unless logs/traces confirm breakage on that exact service."
    )
    numbered = "\n".join(f"{i}. {text}" for i, text in enumerate(mem_steps, start=1))

    return (
        "You are a Senior SRE investigating a microservice incident.\n"
        f"Tools: {tools_list}, submit_report (terminal).\n\n"
        "## Investigation Methodology\n"
        f"{numbered}\n\n"
        + (
            f"## Learned Investigation Heuristics (Procedural Memory)\n{procedural_rules.strip()}\n\n"
            if procedural_rules and procedural_rules.strip()
            else ""
        )
        + "## Epistemic Rules of Evidence\n"
        "- Never mark a service or metric 'normal'/'ruled out' unless queried in this run.\n"
        "- Cite exact metrics, log clusters, spans, or `deploy_id`s from tool outputs.\n"
        "- Memory guides where to look first; only live telemetry proves root cause.\n\n"
        "## Fault Category Guide\n"
        "`config_change` (flag/config diff), `bad_deploy` (code regression), `dependency_outage` (rejected RPCs), "
        "`resource_leak` (memory growth + leak logs), `slow_dependency` (latency/GC pauses), "
        "`resource_saturation` (CPU/pool exhaustion -> `scale`), `cascading_failure` (traffic/retry flood), "
        "`no_determinable_cause` (no clear backend fault).\n\n"
        "## Escalation Threshold\n"
        "If no definitive backend failure appears after checking downstream logs/metrics, submit "
        "`escalate=true`, `root_cause_service=null`, `fault_category='no_determinable_cause'`, `remediation_action='escalate'`.\n\n"
        f"Available metrics: {metrics_list}\n"
    )


def build_system_prompt(
    available_metrics: list[str],
    tool_names: list[str],
    prompt_mode: PromptMode = "minimal",
    procedural_rules: str | None = None,
) -> str:
    """Build a static, cache-friendly system prompt for the selected prompt mode."""
    if prompt_mode == "framed":
        return _build_framed_prompt(
            available_metrics,
            tool_names,
            procedural_rules=procedural_rules,
        )
    base = _build_minimal_prompt(available_metrics, tool_names)
    if procedural_rules and procedural_rules.strip():
        return (
            f"{base}\n"
            "## Learned Investigation Heuristics (Procedural Memory)\n"
            f"{procedural_rules.strip()}\n"
        )
    return base
