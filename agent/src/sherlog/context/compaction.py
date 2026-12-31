from __future__ import annotations

import json
from typing import Any, Literal

ContextMode = Literal["none", "clear", "compact"]


def _build_tool_digest(tool_name: str, raw_content: str) -> str:
    """Build a compact 1-line digest preserving key diagnostic facts from a tool output."""
    text = raw_content.replace("\n", " ").strip()
    try:
        data = json.loads(raw_content)
    except (TypeError, ValueError):
        return text[:180] + ("..." if len(text) > 180 else "")

    if not isinstance(data, dict):
        return text[:180] + ("..." if len(text) > 180 else "")
    if "message" in data:
        return str(data["message"])[:180]

    if tool_name == "get_deploys" and isinstance(data.get("deploys"), list):
        deploys = data["deploys"]
        items = [
            f"{d.get('deploy_id')} {d.get('service_name')}"
            + ("*" if d.get("has_config_change") else "")
            for d in deploys
            if isinstance(d, dict)
        ]
        return f"{len(deploys)} deploys: {', '.join(items)}"

    if tool_name == "get_traces":
        if isinstance(data.get("trace_patterns"), list):
            pats = data["trace_patterns"]
            top = [
                f"{p.get('call_path', '')[:60]} (x{p.get('count', 1)}"
                + (", noise" if p.get("known_noise") else "")
                + ")"
                for p in pats[:3]
                if isinstance(p, dict)
            ]
            return f"{len(pats)} patterns: {'; '.join(top)}"
        if isinstance(data.get("traces"), list):
            trs = data["traces"]
            top = [
                str(t.get("call_path", ""))[:60]
                + (" [noise]" if t.get("known_noise") else "")
                for t in trs[:3]
                if isinstance(t, dict)
            ]
            return f"{len(trs)} traces: {'; '.join(top)}"

    if tool_name == "query_metrics" and isinstance(data.get("series"), list):
        series = data["series"]
        non_flat = [s for s in series if isinstance(s, dict) and s.get("trend") != "flat"]
        selected = (non_flat if non_flat else [s for s in series if isinstance(s, dict)])[:6]
        items = [f"{s.get('service')}={s.get('latest')} ({s.get('trend')})" for s in selected]
        extra = len(series) - len(selected)
        extra_note = f" (+{extra} more)" if extra > 0 else ""
        omitted = int(data.get("omitted_zero_series", 0) or 0)
        omit_note = f", {omitted} flat-0 omitted" if omitted else ""
        return f"{len(series)} series: {', '.join(items)}{extra_note}{omit_note}"

    if tool_name == "query_logs" and isinstance(data.get("log_clusters"), list):
        clusters = data["log_clusters"]
        err_clusters = [
            c for c in clusters if isinstance(c, dict) and c.get("level") in {"FATAL", "ERROR"}
        ]
        selected = (err_clusters if err_clusters else [c for c in clusters if isinstance(c, dict)])[:5]
        items = [
            f"[{c.get('level')}] {c.get('service')} x{c.get('count')}: "
            f"{str(c.get('sample_line', ''))[:60]}"
            for c in selected
        ]
        return f"{data.get('total_lines_matched', 0)} lines: {'; '.join(items)}"

    if tool_name == "get_service_graph" and isinstance(data.get("services"), dict):
        svcs = ", ".join(sorted(data["services"].keys()))
        return f"topology loaded ({len(data['services'])} services): {svcs}"

    if tool_name == "search_runbooks" and isinstance(data.get("results"), list):
        names = [
            f"{r.get('runbook_name')}#{r.get('section')}"
            for r in data["results"][:3]
            if isinstance(r, dict)
        ]
        return f"{len(data['results'])} runbook hits: {', '.join(names)}"

    return text[:180] + ("..." if len(text) > 180 else "")


def _tool_call_lookup(messages: list[dict[str, Any]]) -> dict[str, tuple[str, str]]:
    """Map tool_call_id -> (tool_name, compact_args_preview) from assistant messages."""
    lookup: dict[str, tuple[str, str]] = {}
    for msg in messages:
        if msg.get("role") != "assistant":
            continue
        for tc in msg.get("tool_calls", []) or []:
            tc_id = tc.get("id")
            fn = tc.get("function", {})
            name = str(fn.get("name", "tool"))
            raw_args = str(fn.get("arguments", ""))
            preview = raw_args[:120] + ("..." if len(raw_args) > 120 else "")
            if tc_id:
                lookup[str(tc_id)] = (name, preview)
    return lookup


def clear_stale_tool_results(
    messages: list[dict[str, Any]],
    *,
    keep_recent_tools: int = 3,
    min_clear_chars: int = 200,
) -> list[dict[str, Any]]:
    """Replace older tool outputs with 1-line stubs while keeping recent tool outputs intact."""
    tool_indices = [i for i, m in enumerate(messages) if m.get("role") == "tool"]
    if len(tool_indices) <= keep_recent_tools:
        return [dict(m) for m in messages]

    to_clear = set(tool_indices[: len(tool_indices) - keep_recent_tools])
    lookup = _tool_call_lookup(messages)
    out: list[dict[str, Any]] = []

    for idx, msg in enumerate(messages):
        copied = dict(msg)
        if idx in to_clear:
            content = str(msg.get("content", ""))
            if len(content) > min_clear_chars and not content.startswith("[Cleared earlier "):
                tc_id = str(msg.get("tool_call_id", ""))
                name, preview = lookup.get(tc_id, ("tool", ""))
                digest = _build_tool_digest(name, content)
                copied["content"] = (
                    f"[Cleared earlier {name}({preview}) ({len(content)} chars) | digest: {digest}]"
                )
        out.append(copied)
    return out


def _split_assistant_turns(body: list[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Group conversation body after initial [system, user] into assistant-led turns."""
    turns: list[list[dict[str, Any]]] = []
    current: list[dict[str, Any]] = []
    for msg in body:
        if msg.get("role") == "assistant" and current:
            turns.append(current)
            current = [msg]
        else:
            current.append(msg)
    if current:
        turns.append(current)
    return turns


def _summarize_turns(turns: list[list[dict[str, Any]]]) -> str:
    """Build a compact deterministic recap of earlier investigation turns."""
    lines = ["## Compacted Earlier Investigation Summary"]
    for turn_idx, turn in enumerate(turns, start=1):
        lookup = _tool_call_lookup(turn)
        tool_msgs = [m for m in turn if m.get("role") == "tool"]
        if tool_msgs:
            for tm in tool_msgs:
                tc_id = str(tm.get("tool_call_id", ""))
                name, preview = lookup.get(tc_id, ("tool", ""))
                raw = str(tm.get("content", "")).strip()
                snippet = _build_tool_digest(name, raw)
                lines.append(f"- Turn {turn_idx}: {name}({preview}) -> {snippet}")
        else:
            texts = [str(m.get("content", "")).strip() for m in turn if m.get("content")]
            if texts:
                joined = " | ".join(t[:120] for t in texts)
                lines.append(f"- Turn {turn_idx}: {joined}")
    return "\n".join(lines)


def compact_messages(
    messages: list[dict[str, Any]],
    *,
    keep_recent_turns: int = 2,
) -> list[dict[str, Any]]:
    """Keep [system, initial_user] + recent turns, compacting middle turns into one recap."""
    if len(messages) <= 2:
        return [dict(m) for m in messages]

    head = [dict(messages[0]), dict(messages[1])]
    turns = _split_assistant_turns(messages[2:])
    if len(turns) <= keep_recent_turns:
        return [dict(m) for m in messages]

    middle = turns[: len(turns) - keep_recent_turns]
    tail = [dict(m) for turn in turns[len(turns) - keep_recent_turns :] for m in turn]
    recap = {"role": "user", "content": _summarize_turns(middle)}
    return head + [recap] + tail


def prepare_context_messages(
    messages: list[dict[str, Any]],
    *,
    context_mode: ContextMode = "none",
    last_prompt_tokens: int = 0,
    keep_recent_tools: int = 3,
    compact_prompt_tokens: int = 5_500,
    keep_recent_turns: int = 2,
) -> list[dict[str, Any]]:
    """Return a context-managed view of messages without mutating the caller's list."""
    if context_mode == "none":
        return messages

    cleared = clear_stale_tool_results(messages, keep_recent_tools=keep_recent_tools)
    if context_mode == "clear":
        return cleared

    if last_prompt_tokens >= compact_prompt_tokens:
        return compact_messages(cleared, keep_recent_turns=keep_recent_turns)
    return cleared
