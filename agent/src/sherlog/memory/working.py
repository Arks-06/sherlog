from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel, Field

HypothesisStatus = Literal["open", "supported", "refuted"]


class Hypothesis(BaseModel):
    """Single tracked hypothesis inside the agent's in-episode working memory."""

    service: str = Field(..., min_length=1)
    claim: str = Field(..., min_length=1)
    status: HypothesisStatus = "open"
    evidence: str = ""


class WorkingMemory(BaseModel):
    """Structured in-episode scratchpad pinned into context so compaction never causes amnesia."""

    hypotheses: list[Hypothesis] = Field(default_factory=list)
    confirmed_evidence: list[str] = Field(default_factory=list)
    ruled_out_services: list[str] = Field(default_factory=list)
    next_checks: list[str] = Field(default_factory=list)
    already_checked: list[str] = Field(default_factory=list)

    def record_checked_call(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        *,
        is_error: bool = False,
        outcome_hint: str = "",
    ) -> None:
        """Deterministically record an executed tool call so compaction never causes repeats."""
        args_short = json.dumps(arguments, sort_keys=True)
        if len(args_short) > 100:
            args_short = args_short[:97] + "..."
        tag = f"{tool_name}({args_short})"
        if is_error:
            tag += " [ERR]"
        elif outcome_hint:
            tag += f" -> {outcome_hint[:60]}"
        if tag not in self.already_checked:
            self.already_checked.append(tag)

    def update(
        self,
        *,
        hypotheses: list[dict[str, Any]] | None = None,
        add_evidence: list[str] | None = None,
        rule_out_services: list[str] | None = None,
        next_checks: list[str] | None = None,
    ) -> dict[str, Any]:
        """Merge incremental updates into the scratchpad and return a compact confirmation."""
        for h in hypotheses or []:
            parsed = Hypothesis.model_validate(h)
            replaced = False
            for idx, existing in enumerate(self.hypotheses):
                if existing.service == parsed.service and existing.claim.lower() == parsed.claim.lower():
                    self.hypotheses[idx] = parsed
                    replaced = True
                    break
            if not replaced:
                self.hypotheses.append(parsed)

        for ev in add_evidence or []:
            item = str(ev).strip()
            if item and item not in self.confirmed_evidence:
                self.confirmed_evidence.append(item)

        for svc in rule_out_services or []:
            item = str(svc).strip()
            if item and item not in self.ruled_out_services:
                self.ruled_out_services.append(item)

        if next_checks is not None:
            self.next_checks = [str(c).strip() for c in next_checks if str(c).strip()]

        return {
            "status": "scratchpad_updated",
            "hypotheses": len(self.hypotheses),
            "confirmed_evidence": len(self.confirmed_evidence),
            "ruled_out_services": len(self.ruled_out_services),
            "next_checks": len(self.next_checks),
        }

    def is_empty(self) -> bool:
        return not (
            self.hypotheses
            or self.confirmed_evidence
            or self.ruled_out_services
            or self.next_checks
            or self.already_checked
        )

    def to_compact_block(self) -> str:
        """Render a concise pinned working-memory block that survives context compaction."""
        if self.is_empty():
            return ""

        lines = ["## Pinned Working Memory (Do Not Re-Query Confirmed Facts)"]
        if self.hypotheses:
            lines.append("Hypotheses:")
            for h in self.hypotheses[-8:]:
                ev = f" — {h.evidence}" if h.evidence else ""
                lines.append(f"- [{h.status.upper()}] {h.service}: {h.claim}{ev}")
        if self.confirmed_evidence:
            lines.append("Confirmed Evidence:")
            for ev in self.confirmed_evidence[-10:]:
                lines.append(f"- {ev}")
        if self.ruled_out_services:
            lines.append(f"Ruled Out Services: {', '.join(self.ruled_out_services)}")
        if self.next_checks:
            lines.append(f"Next Checks: {', '.join(self.next_checks[:6])}")
        if self.already_checked:
            lines.append("Already Checked (Do NOT Repeat):")
            for item in self.already_checked[-12:]:
                lines.append(f"- {item}")
        return "\n".join(lines)


def get_scratchpad_tool_schema() -> dict[str, Any]:
    """Return the OpenAI-format schema for the update_scratchpad working-memory tool."""
    return {
        "type": "function",
        "function": {
            "name": "update_scratchpad",
            "description": (
                "Persist key findings, hypotheses, ruled-out services, and next checks into "
                "your pinned Working Memory scratchpad. Use right after observing important "
                "evidence from traces, deploys, logs, or metrics so facts survive context compaction "
                "and you never waste steps re-querying."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "hypotheses": {
                        "type": "array",
                        "description": "Hypotheses to add or update.",
                        "items": {
                            "type": "object",
                            "properties": {
                                "service": {"type": "string"},
                                "claim": {"type": "string"},
                                "status": {
                                    "type": "string",
                                    "enum": ["open", "supported", "refuted"],
                                    "default": "open",
                                },
                                "evidence": {"type": "string", "default": ""},
                            },
                            "required": ["service", "claim"],
                        },
                    },
                    "add_evidence": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Short verified facts (metric trend, error log, deploy_id).",
                    },
                    "rule_out_services": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Services confirmed healthy / unrelated.",
                    },
                    "next_checks": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Ordered list of remaining checks before calling submit_report.",
                    },
                },
            },
        },
    }
