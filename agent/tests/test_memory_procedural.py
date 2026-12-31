from __future__ import annotations

from pathlib import Path

from sherlog.context.prompts import build_system_prompt
from sherlog.memory.procedural import load_procedural_rules


def test_load_procedural_rules_default_exists() -> None:
    rules = load_procedural_rules()
    assert rules
    assert "background noise" in rules.lower()
    assert "cpython_memory_bytes_by_job" in rules


def test_load_procedural_rules_missing_returns_empty(tmp_path: Path) -> None:
    assert load_procedural_rules(tmp_path / "does_not_exist.md") == ""


def test_build_system_prompt_injects_procedural_rules() -> None:
    rules = "- Always discount background noise."
    prompt = build_system_prompt(
        ["cpython_memory_bytes_by_job"],
        ["get_traces", "search_past_incidents"],
        prompt_mode="framed",
        procedural_rules=rules,
    )
    assert "Learned Investigation Heuristics (Procedural Memory)" in prompt
    assert rules in prompt
    assert "search_past_incidents(symptom_summary)" in prompt
