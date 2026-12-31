from __future__ import annotations

from collections.abc import Callable
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel

from sherlog.memory.semantic import (
    DEFAULT_DB_URL,
    DEFAULT_EMBEDDING_MODEL,
    EMBEDDING_DIM,
    FastEmbedder,
)


class EpisodicIncident(BaseModel):
    """Structured summary of a past ground-truth solved dev incident."""

    scenario_id: str
    fault_type: str
    root_cause_service: str | None = None
    fault_category: str
    remediation_action: str
    symptom_summary: str
    discriminating_evidence: str
    red_herring_trap: str = ""


@runtime_checkable
class EpisodicRetriever(Protocol):
    """Backend-agnostic retrieval interface for Phase 4c Episodic Memory."""

    def search(
        self,
        query: str,
        *,
        top_k: int = 2,
        min_score: float = 0.55,
        exclude_scenario_id: str | None = None,
    ) -> list[dict[str, Any]]: ...


_ENSURE_SCHEMA_SQL = f"""
CREATE TABLE IF NOT EXISTS episodic_incidents (
    scenario_id              TEXT PRIMARY KEY,
    fault_type               TEXT NOT NULL,
    root_cause_service       TEXT,
    fault_category           TEXT NOT NULL,
    remediation_action       TEXT NOT NULL,
    symptom_summary          TEXT NOT NULL,
    discriminating_evidence  TEXT NOT NULL,
    red_herring_trap         TEXT NOT NULL DEFAULT '',
    embedding                vector({EMBEDDING_DIM}) NOT NULL,
    updated_at               TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_episodic_incidents_embedding_hnsw
    ON episodic_incidents USING hnsw (embedding vector_cosine_ops);
"""


def _vec_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


class PgVectorEpisodicStore:
    """Postgres + pgvector store for ground-truth episodic incident memories.

    Enforces:
    - Cosine similarity threshold (`min_score`) to prevent irrelevant retrieval pollution.
    - Hard `top_k` cap (recommended <= 2) to keep context slim.
    - Explicit `exclude_scenario_id` leakage guard.
    """

    def __init__(
        self,
        db_url: str = DEFAULT_DB_URL,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
    ) -> None:
        self._db_url = db_url
        self._embedder = FastEmbedder(model_name=model_name) if embed_fn is None else None
        self._embed_fn = embed_fn or self._embedder.embed

    def ensure_schema(self) -> None:
        import psycopg

        with psycopg.connect(self._db_url) as conn, conn.cursor() as cur:
            cur.execute(_ENSURE_SCHEMA_SQL)
            conn.commit()

    def upsert_incidents(self, incidents: list[EpisodicIncident]) -> int:
        import psycopg

        if not incidents:
            return 0
        self.ensure_schema()
        texts = [inc.symptom_summary for inc in incidents]
        embeddings = self._embed_fn(texts)

        sql = """
            INSERT INTO episodic_incidents (
                scenario_id, fault_type, root_cause_service, fault_category,
                remediation_action, symptom_summary, discriminating_evidence,
                red_herring_trap, embedding
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
            ON CONFLICT (scenario_id) DO UPDATE SET
                fault_type = EXCLUDED.fault_type,
                root_cause_service = EXCLUDED.root_cause_service,
                fault_category = EXCLUDED.fault_category,
                remediation_action = EXCLUDED.remediation_action,
                symptom_summary = EXCLUDED.symptom_summary,
                discriminating_evidence = EXCLUDED.discriminating_evidence,
                red_herring_trap = EXCLUDED.red_herring_trap,
                embedding = EXCLUDED.embedding,
                updated_at = NOW();
        """
        with psycopg.connect(self._db_url) as conn, conn.cursor() as cur:
            for inc, emb in zip(incidents, embeddings, strict=True):
                cur.execute(
                    sql,
                    (
                        inc.scenario_id,
                        inc.fault_type,
                        inc.root_cause_service,
                        inc.fault_category,
                        inc.remediation_action,
                        inc.symptom_summary,
                        inc.discriminating_evidence,
                        inc.red_herring_trap,
                        _vec_literal(emb),
                    ),
                )
            conn.commit()
        return len(incidents)

    def search(
        self,
        query: str,
        *,
        top_k: int = 2,
        min_score: float = 0.55,
        exclude_scenario_id: str | None = None,
    ) -> list[dict[str, Any]]:
        import psycopg

        clean_query = query.strip()
        if not clean_query:
            return []
        bounded_k = max(1, min(2, int(top_k)))
        q_vec = _vec_literal(self._embed_fn([clean_query])[0])

        sql = """
            SELECT
                scenario_id,
                fault_type,
                root_cause_service,
                fault_category,
                remediation_action,
                symptom_summary,
                discriminating_evidence,
                red_herring_trap,
                1 - (embedding <=> %s::vector) AS score
            FROM episodic_incidents
            WHERE (%s::text IS NULL OR scenario_id <> %s::text)
              AND (1 - (embedding <=> %s::vector)) >= %s
            ORDER BY embedding <=> %s::vector ASC
            LIMIT %s;
        """
        with psycopg.connect(self._db_url) as conn, conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    q_vec,
                    exclude_scenario_id,
                    exclude_scenario_id,
                    q_vec,
                    float(min_score),
                    q_vec,
                    bounded_k,
                ),
            )
            rows = cur.fetchall()

        return [
            {
                "scenario_id": r[0],
                "fault_type": r[1],
                "root_cause_service": r[2],
                "fault_category": r[3],
                "remediation_action": r[4],
                "symptom_summary": r[5],
                "discriminating_evidence": r[6],
                "red_herring_trap": r[7],
                "score": round(float(r[8]), 4),
            }
            for r in rows
        ]


def get_episodic_tool_schema() -> dict[str, Any]:
    """Return OpenAI-format tool schema for Phase 4c Episodic Memory lookup."""
    return {
        "type": "function",
        "function": {
            "name": "search_past_incidents",
            "description": (
                "Search past solved dev incidents by live symptom similarity (Postgres pgvector). "
                "Returns up to 2 close matches with root cause, discriminating evidence, and "
                "red-herring traps. Treat matches as hypotheses only—always confirm with live telemetry."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": (
                            "Symptom summary from alerts and live telemetry "
                            "(e.g. 'frontend HTTP 500 with no downstream error trace')."
                        ),
                    },
                    "top_k": {
                        "type": "integer",
                        "default": 2,
                        "description": "Maximum number of similar past incidents to return (1-2).",
                    },
                },
                "required": ["query"],
            },
        },
    }
