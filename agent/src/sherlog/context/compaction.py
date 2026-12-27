from __future__ import annotations

from typing import Any, Literal

ContextMode = Literal["none", "clear", "compact"]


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
                copied["content"] = (
                    f"[Cleared earlier {name}({preview}) output ({len(content)} chars) "
                    "— already processed]"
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
                raw = str(tm.get("content", "")).replace("\n", " ").strip()
                snippet = raw[:180] + ("..." if len(raw) > 180 else "")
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
    compact_prompt_tokens: int = 3_800,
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
