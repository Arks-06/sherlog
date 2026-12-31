from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, Field

from sherlog.tools.engineered import VALID_SERVICES

DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_DB_URL = "postgresql://sherlog:sherlog@127.0.0.1:5544/sherlog"
EMBEDDING_DIM = 384

_KNOWN_ALERTS = (
    "HighHttp500ErrorRate",
    "ServiceLatencySpike",
    "CpuSaturationWarning",
    "MemoryGrowthAnomaly",
)

_SECTION_SPLIT_RE = re.compile(r"^##\s+", re.MULTILINE)


class RunbookChunk(BaseModel):
    """Single semantic markdown section extracted from a runbook."""

    chunk_id: str
    runbook_name: str
    section: str
    content: str
    services: list[str] = Field(default_factory=list)
    alerts: list[str] = Field(default_factory=list)


@runtime_checkable
class RunbookRetriever(Protocol):
    """Backend-agnostic retrieval interface for Agentic RAG over runbooks."""

    def search(
        self,
        query: str,
        *,
        top_k: int = 3,
        min_score: float = 0.01,
    ) -> list[dict[str, Any]]:
        """Return ranked runbook chunks matching query."""
        ...


def _extract_tags(text: str) -> tuple[list[str], list[str]]:
    lower = text.lower()
    services = [s for s in VALID_SERVICES if s in lower]
    alerts = [a for a in _KNOWN_ALERTS if a.lower() in lower]
    return services, alerts


def chunk_markdown_runbooks(runbooks_dir: Path | str) -> list[RunbookChunk]:
    """Chunk markdown runbooks along semantic `##` headings with service/alert metadata."""
    root = Path(runbooks_dir)
    chunks: list[RunbookChunk] = []

    for md_path in sorted(root.glob("*.md")):
        runbook_name = md_path.stem
        raw = md_path.read_text(encoding="utf-8").strip()
        if not raw:
            continue

        parts = _SECTION_SPLIT_RE.split(raw)
        # Keep the H1 title as context prefix if present.
        title_line = parts[0].strip().splitlines()[0] if parts[0].strip() else f"# {runbook_name}"
        intro = parts[0].strip()
        if len(intro.splitlines()) > 1:
            services, alerts = _extract_tags(f"{runbook_name} {intro}")
            chunks.append(
                RunbookChunk(
                    chunk_id=f"{runbook_name}::overview",
                    runbook_name=runbook_name,
                    section="Overview",
                    content=intro,
                    services=services,
                    alerts=alerts,
                )
            )

        for idx, section_body in enumerate(parts[1:], start=1):
            lines = section_body.strip().splitlines()
            if not lines:
                continue
            section_title = lines[0].strip()
            body = "\n".join(lines[1:]).strip()
            full_text = f"{title_line}\n## {section_title}\n{body}".strip()
            services, alerts = _extract_tags(f"{runbook_name} {full_text}")
            slug = re.sub(r"[^a-z0-9]+", "_", section_title.lower()).strip("_") or f"sec_{idx}"
            chunks.append(
                RunbookChunk(
                    chunk_id=f"{runbook_name}::{slug}",
                    runbook_name=runbook_name,
                    section=section_title,
                    content=full_text,
                    services=services,
                    alerts=alerts,
                )
            )

    return chunks


def reciprocal_rank_fusion(
    dense_ids: list[str],
    keyword_ids: list[str],
    *,
    k: int = 60,
) -> dict[str, float]:
    """Combine dense and keyword rankings using Reciprocal Rank Fusion (RRF)."""
    scores: dict[str, float] = {}
    for rank, cid in enumerate(dense_ids, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    for rank, cid in enumerate(keyword_ids, start=1):
        scores[cid] = scores.get(cid, 0.0) + 1.0 / (k + rank)
    return scores


class FastEmbedder:
    """Lazy-loaded local ONNX dense embedder (BAAI/bge-small-en-v1.5, 384-dim)."""

    def __init__(self, model_name: str = DEFAULT_EMBEDDING_MODEL) -> None:
        self._model_name = model_name
        self._model: Any = None

    def _ensure_model(self) -> Any:
        if self._model is None:
            from fastembed import TextEmbedding

            self._model = TextEmbedding(model_name=self._model_name)
        return self._model

    def embed(self, texts: list[str]) -> list[list[float]]:
        model = self._ensure_model()
        return [vec.tolist() for vec in model.embed(texts)]


def _vector_literal(vec: list[float]) -> str:
    return "[" + ",".join(f"{x:.6f}" for x in vec) + "]"


class PgVectorRunbookStore:
    """Postgres + pgvector hybrid runbook store (HNSW cosine + tsvector GIN + RRF)."""

    def __init__(
        self,
        db_url: str = DEFAULT_DB_URL,
        *,
        embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
        rrf_k: int = 60,
    ) -> None:
        self._db_url = db_url
        self._embedder = FastEmbedder() if embed_fn is None else None
        self._embed_fn = embed_fn or self._embedder.embed
        self._rrf_k = rrf_k

    def upsert_chunks(self, chunks: list[RunbookChunk]) -> int:
        """Embed and upsert runbook chunks into Postgres runbook_chunks table."""
        if not chunks:
            return 0
        import psycopg

        vectors = self._embed_fn([c.content for c in chunks])
        sql = """
            INSERT INTO runbook_chunks (
                chunk_id, runbook_name, section, content, services, alerts, embedding, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s::vector, NOW())
            ON CONFLICT (chunk_id) DO UPDATE SET
                runbook_name = EXCLUDED.runbook_name,
                section      = EXCLUDED.section,
                content      = EXCLUDED.content,
                services     = EXCLUDED.services,
                alerts       = EXCLUDED.alerts,
                embedding    = EXCLUDED.embedding,
                updated_at   = NOW();
        """
        with psycopg.connect(self._db_url) as conn:
            with conn.cursor() as cur:
                for chunk, vec in zip(chunks, vectors, strict=True):
                    cur.execute(
                        sql,
                        (
                            chunk.chunk_id,
                            chunk.runbook_name,
                            chunk.section,
                            chunk.content,
                            chunk.services,
                            chunk.alerts,
                            _vector_literal(vec),
                        ),
                    )
            conn.commit()
        return len(chunks)

    def search(
        self,
        query: str,
        *,
        top_k: int = 3,
        min_score: float = 0.01,
    ) -> list[dict[str, Any]]:
        """Run hybrid dense (pgvector HNSW) + full-text (tsvector GIN) search fused with RRF."""
        import psycopg

        q_vec = _vector_literal(self._embed_fn([query])[0])
        pool = max(10, top_k * 4)

        sql = """
            WITH dense AS (
                SELECT chunk_id,
                       ROW_NUMBER() OVER (ORDER BY embedding <=> %s::vector) AS rnk
                FROM runbook_chunks
                ORDER BY embedding <=> %s::vector
                LIMIT %s
            ),
            keyword AS (
                SELECT chunk_id,
                       ROW_NUMBER() OVER (
                           ORDER BY ts_rank_cd(search_tsv, plainto_tsquery('english', %s)) DESC
                       ) AS rnk
                FROM runbook_chunks
                WHERE search_tsv @@ plainto_tsquery('english', %s)
                LIMIT %s
            ),
            fused AS (
                SELECT COALESCE(d.chunk_id, k.chunk_id) AS chunk_id,
                       COALESCE(1.0 / (%s + d.rnk), 0.0) +
                       COALESCE(1.0 / (%s + k.rnk), 0.0) AS score
                FROM dense d
                FULL OUTER JOIN keyword k ON d.chunk_id = k.chunk_id
            )
            SELECT rc.chunk_id, rc.runbook_name, rc.section, rc.content,
                   rc.services, rc.alerts, f.score
            FROM fused f
            JOIN runbook_chunks rc ON rc.chunk_id = f.chunk_id
            WHERE f.score >= %s
            ORDER BY f.score DESC
            LIMIT %s;
        """
        with psycopg.connect(self._db_url) as conn, conn.cursor() as cur:
            cur.execute(
                sql,
                (
                    q_vec,
                    q_vec,
                    pool,
                    query,
                    query,
                    pool,
                    self._rrf_k,
                    self._rrf_k,
                    min_score,
                    top_k,
                ),
            )
            rows = cur.fetchall()

        results: list[dict[str, Any]] = []
        for cid, rname, section, content, services, alerts, score in rows:
            results.append(
                {
                    "chunk_id": cid,
                    "runbook_name": rname,
                    "section": section,
                    "score": round(float(score), 4),
                    "services": list(services),
                    "alerts": list(alerts),
                    "content": content[:900],
                }
            )
        return results


class ServiceGraphMemory:
    """Structured Semantic Memory holding service topology, protocols, metrics, and quirks."""

    def __init__(self, services: dict[str, dict[str, Any]]) -> None:
        self._services = services

    @classmethod
    def from_json(cls, path: Path | str) -> ServiceGraphMemory:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(raw.get("services", raw))

    def sync_to_postgres(self, db_url: str = DEFAULT_DB_URL) -> int:
        """Persist the service graph into the Postgres service_graph table."""
        import psycopg

        sql = """
            INSERT INTO service_graph (
                service_name, protocol, runtime, callers, callees, key_metrics, quirks, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (service_name) DO UPDATE SET
                protocol    = EXCLUDED.protocol,
                runtime     = EXCLUDED.runtime,
                callers     = EXCLUDED.callers,
                callees     = EXCLUDED.callees,
                key_metrics = EXCLUDED.key_metrics,
                quirks      = EXCLUDED.quirks,
                updated_at  = NOW();
        """
        with psycopg.connect(db_url) as conn:
            with conn.cursor() as cur:
                for svc_name, meta in self._services.items():
                    cur.execute(
                        sql,
                        (
                            svc_name,
                            meta.get("protocol", "unknown"),
                            meta.get("runtime", "unknown"),
                            meta.get("callers", []),
                            meta.get("callees", []),
                            meta.get("key_metrics", []),
                            meta.get("quirks", []),
                        ),
                    )
            conn.commit()
        return len(self._services)

    def get(self, service: str | None = None) -> dict[str, Any]:
        """Look up one service's dependencies & quirks, or return a compact topology overview."""
        if service is None:
            overview: dict[str, Any] = {}
            for name, meta in self._services.items():
                entry: dict[str, Any] = {
                    "protocol": meta.get("protocol"),
                    "runtime": meta.get("runtime"),
                    "callees": meta.get("callees", []),
                }
                quirks = meta.get("quirks", [])
                if quirks:
                    entry["quirks"] = quirks
                overview[name] = entry
            return {"services": overview}
        if service not in self._services:
            raise ValueError(
                f"Unknown service '{service}'. Valid services: {', '.join(sorted(self._services))}."
            )
        return {"service": service, **self._services[service]}


def get_semantic_tool_schemas() -> list[dict[str, Any]]:
    """Return OpenAI-format tool schemas for Phase 4b Semantic Memory & Agentic RAG."""
    return [
        {
            "type": "function",
            "function": {
                "name": "search_runbooks",
                "description": (
                    "Hybrid semantic + keyword search (Postgres pgvector + full-text) over SRE "
                    "runbooks. Use to retrieve investigation steps, alert triage playbooks, and "
                    "remediation guidance for observed symptoms, error strings, or alert names."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "query": {
                            "type": "string",
                            "description": "Search query built from the alert name or live telemetry symptom.",
                        },
                        "top_k": {
                            "type": "integer",
                            "default": 3,
                            "description": "Maximum number of runbook sections to return (1-3).",
                        },
                    },
                    "required": ["query"],
                },
            },
        },
        {
            "type": "function",
            "function": {
                "name": "get_service_graph",
                "description": (
                    "Look up service dependency topology (callers, callees), protocol (HTTP vs gRPC), "
                    "runtime, key metrics, and known background-noise quirks. Omit 'service' for the "
                    "full cluster overview."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "service": {
                            "type": ["string", "null"],
                            "enum": [*VALID_SERVICES, None],
                            "description": "Optional microservice name to inspect in detail; omit or pass null for the full overview.",
                        }
                    },
                },
            },
        },
    ]
