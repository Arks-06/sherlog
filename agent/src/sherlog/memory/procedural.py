from __future__ import annotations

from pathlib import Path

DEFAULT_PROCEDURAL_RULES_PATH = Path(__file__).resolve().parents[4] / "data" / "memory" / "procedural_rules.md"


def load_procedural_rules(path: Path | None = None) -> str:
    """Load distilled procedural investigation heuristics from a version-controlled Markdown file."""
    target = path or DEFAULT_PROCEDURAL_RULES_PATH
    if not target.exists():
        return ""
    return target.read_text(encoding="utf-8").strip()
